"""Runs a Python kernel for pycore.py, inside whichever interpreter was chosen (3.9 or later), so it uses nothing but the standard library.

    python -I pyharness.py list  kernel.py                          the bytecode, as JSON. Compiles the file and runs none of it.
    python -I pyharness.py time|dump|trace  kernel.py job.json      job: {n, function, samples, min_us, params, out}

`time` prints the same S lines as harness.h: calls, wall ns, on-core ns, cycles, instructions, performance-core cycles.
"""
import array
import ctypes
import dis
import gc
import json
import os
import resource
import sys
import time
import types

FILE = "kernel.py"


def codes(code):
    """Every function's code, outermost first; the module's own is left out."""
    for c in code.co_consts:
        if isinstance(c, types.CodeType):
            yield c
            yield from codes(c)


def name(code):
    return getattr(code, "co_qualname", code.co_name)


def instructions(code, **more):
    line = None
    for i in dis.get_instructions(code, **more):
        if sys.version_info >= (3, 13):
            line = i.line_number
        elif sys.version_info >= (3, 11):
            line = i.positions.lineno if i.positions and i.positions.lineno else line
        elif i.starts_line:
            line = i.starts_line
        yield i, line


def listing(source):
    out = []
    for code in codes(compile(source, FILE, "exec", dont_inherit=True)):
        rows = []
        for i, line in instructions(code):
            jump = i.argval if i.opcode in dis.hasjrel or i.opcode in dis.hasjabs else None
            rows.append({"at": i.offset, "op": i.opname, "arg": "" if jump is not None or i.arg is None else i.argrepr or str(i.arg),
                         "line": line, "jump": jump, "target": bool(i.is_jump_target)})
        out.append({"name": name(code), "rows": rows})
    return out


def fill(kind, count, seed):
    """harness.h's numbers, bit for bit, so a Python kernel can be compared with a C one."""
    s, out = (seed * 2654435761 + 1) & 0xffffffff, array.array(kind)
    for _ in range(count):
        s ^= s << 13 & 0xffffffff
        s ^= s >> 17
        s ^= s << 5 & 0xffffffff
        out.append(0.5 + (s >> 9) / 8388608.0 if kind in "fd" else s & 63)
    return out


libc = ctypes.CDLL(None, use_errno=True)
USAGE, PID = (ctypes.c_uint64 * 58)(), os.getpid()              # struct rusage_info_v6, 464 bytes
TRANSLATED = os.uname().machine == "x86_64"


def on_core():
    if not TRANSLATED:
        return time.clock_gettime_ns(time.CLOCK_THREAD_CPUTIME_ID)
    r = resource.getrusage(resource.RUSAGE_SELF)                # harness.h says why
    return int((r.ru_utime + r.ru_stime) * 1e9)


def tick():
    if libc.proc_pid_rusage(PID, 6, ctypes.byref(USAGE)):
        raise OSError("proc_pid_rusage failed")
    return time.perf_counter_ns(), on_core(), USAGE[32], USAGE[31], USAGE[41]


def arguments(job):
    args, buffers = [], []
    for p in job["params"]:
        if p["role"] == "n":
            args.append(job["n"])
        elif p["role"] == "scalar":
            args.append(p["value"])
        else:
            data = fill(p["code"], p["length"], len(buffers) + 1)
            buffers.append((p, data, data[:] if p["out"] else None))
            args.append(data)
    return args, buffers


def whole(call, args, buffers):
    """One call, then every buffer must still have its size: Python's arrays can grow and shrink, C's can't."""
    was = [len(data) for _, data, _ in buffers]
    call(*args)
    for (p, data, _), n in zip(buffers, was):
        if len(data) != n:
            raise ValueError(f"{p['name']} has {len(data)} numbers after the call. It had {n}: a kernel must not resize its buffers.")


def restore(buffers):
    for _, data, was in buffers:
        if was is not None:
            data[:] = was


def measure(call, args, buffers, job):
    libc.pthread_set_qos_class_self_np(0x21, 0)                 # asks for a performance core
    gc.collect()
    gc.disable()                                                # as timeit does
    calls, least = 1, job["min_us"] * 1000
    while True:
        restore(buffers)
        whole(call, args, buffers)
        t = on_core()
        for _ in range(calls):
            call(*args)
        t = on_core() - t
        if t >= least or calls >= 1 << 30:
            break
        calls *= 8 if t < least / 16 else 2
    end = time.monotonic() + job.get("seconds", 5)
    for s in range(job["samples"]):
        restore(buffers)
        call(*args)
        a = tick()
        for _ in range(calls):
            call(*args)
        b = tick()
        print("S", calls, *(y - x for x, y in zip(a, b)), flush=True)
        if time.monotonic() > end and s >= 2:
            break


def specialized(call):
    """What each instruction turned into while the function ran. Python 3.11 and later rewrite their own bytecode."""
    if sys.version_info < (3, 11):
        return None
    out = {}
    for code in (call.__code__, *codes(call.__code__)):
        was = {i.offset: i.opname for i, _ in instructions(code)}
        got = {str(i.offset): i.opname for i, _ in instructions(code, adaptive=True) if was.get(i.offset, i.opname) != i.opname}
        out[name(code)] = got
    return out


def trace(call, args):
    """How often each bytecode instruction ran in one call. Slow, and never part of a timing."""
    seen, ours = {}, {}
    if sys.version_info >= (3, 12):                             # settrace no longer reports every instruction here
        watch, mine = sys.monitoring, sys.monitoring.PROFILER_ID

        def step(code, at):
            if code.co_filename != FILE:
                return watch.DISABLE
            out = seen.setdefault(name(code), {})
            out[str(at)] = out.get(str(at), 0) + 1

        watch.use_tool_id(mine, "explorer")
        watch.register_callback(mine, watch.events.INSTRUCTION, step)
        watch.set_events(mine, watch.events.INSTRUCTION)
        try:
            call(*args)
        finally:
            watch.set_events(mine, 0)
            watch.free_tool_id(mine)
        return seen

    def local(frame, event, _):
        if event == "opcode":
            key = (ours[frame.f_code], frame.f_lasti)
            seen[key] = seen.get(key, 0) + 1
        return local

    def enter(frame, event, _):
        code = frame.f_code
        if code.co_filename != FILE:
            return None
        ours[code] = name(code)
        frame.f_trace_opcodes = True
        frame.f_trace_lines = False
        return local

    sys.settrace(enter)
    try:
        call(*args)
    finally:
        sys.settrace(None)
    out = {}
    for (fn, at), times in seen.items():
        out.setdefault(fn, {})[str(at)] = times
    return out


def main():
    verb, path = sys.argv[1:3]
    with open(path, encoding="utf-8") as f:
        source = f.read()
    if verb == "list":
        try:
            got = {"functions": listing(source)}
        except SyntaxError as err:
            got = {"problem": {"line": err.lineno or 1, "col": err.offset or 1, "level": "error", "text": err.msg}}
        json.dump(got, sys.stdout)
        return
    with open(sys.argv[3], encoding="utf-8") as f:
        job = json.load(f)
    space = {"__name__": "kernel", "__file__": FILE}
    try:
        exec(compile(source, FILE, "exec", dont_inherit=True), space)
        call = space[job["function"]]
        args, buffers = arguments(job)
        if verb == "time":
            measure(call, args, buffers, job)
            print("J", json.dumps(specialized(call)))
        elif verb == "trace":
            print("J", json.dumps(trace(call, args)))
        else:
            whole(call, args, buffers)
            with open(job["out"], "wb") as f:
                for _, data, was in buffers:
                    if was is not None:
                        f.write(data.tobytes())
    except Exception as err:                                    # the user's kernel failed: say where, in their file
        at, tb = 0, err.__traceback__
        while tb:
            if tb.tb_frame.f_code.co_filename == FILE:
                at = tb.tb_lineno
            tb = tb.tb_next
        first = (str(err).strip().splitlines() or [""])[0]
        sys.exit(f"{f'Line {at}: ' if at else ''}{type(err).__name__}: {first}"[:300])


main()
