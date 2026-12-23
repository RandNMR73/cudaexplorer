"""Runs a Python kernel for pycore.py, inside whichever interpreter was chosen (3.9 or later), so it uses nothing but the standard library.

    python -I pyharness.py list  kernel.py                          the bytecode, as JSON. Compiles the file and runs none of it.
    python -I pyharness.py tree  kernel.py                          the syntax tree, as [text, line] rows of JSON. Runs none of it either.
    python -I pyharness.py time|dump|trace  kernel.py job.json      job: {n, function, samples, min_us, params, out}
    python -I pyharness.py steps kernel.py job.json                 every processor instruction of one call, by bytecode instruction;
                                                                    job also has {library, limit}: pystep.c built, and the most to record

`time` prints the same S lines as harness.h: calls, wall ns, on-core ns, cycles, instructions, performance-core cycles.
"""
import array
import ast
import ctypes
import dis
import gc
import json
import os
import re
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


def tree(node, depth=0, field=""):
    """The syntax tree, one node a line with its plain values beside it, and the source line of each."""
    plain, below = [], []
    for name, value in ast.iter_fields(node):
        if isinstance(value, ast.expr_context) or value is None or value == []:
            continue
        if isinstance(value, ast.AST) and value._fields:
            below.append((name, value))
        elif isinstance(value, list) and isinstance(value[0], ast.AST):
            below += [(name, v) for v in value if v is not None]
        else:
            plain.append(f"{name}={type(value).__name__ if isinstance(value, ast.AST) else repr(value)}")
    out = [["  " * depth + (field + ": " if field else "") + " ".join([type(node).__name__, *plain]), getattr(node, "lineno", None)]]
    for name, value in below:
        out += tree(value, depth + 1, name)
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


class Where(ctypes.Structure):
    _fields_ = [("file", ctypes.c_char_p), ("base", ctypes.c_void_p), ("name", ctypes.c_char_p), ("start", ctypes.c_void_p)]


def signed(v, bits):
    return v - (1 << bits) if v >> bits - 1 else v


def goes_to(pc, raw):
    """Where a direct branch, call or adr goes, or None. The rest of an instruction's text doesn't depend on where it is."""
    if TRANSLATED:
        at = 1 if raw[0] in (0x2e, 0x3e, 0xf2) else 0           # a branch hint or a bnd
        if raw[at] in (0xe8, 0xe9):
            return pc + at + 5 + int.from_bytes(raw[at + 1:at + 5], "little", signed=True)
        if raw[at] == 0xeb or raw[at] >> 4 == 7:
            return pc + at + 2 + signed(raw[at + 1], 8)
        if raw[at] == 0x0f and raw[at + 1] >> 4 == 8:
            return pc + at + 6 + int.from_bytes(raw[at + 2:at + 6], "little", signed=True)
        return None
    w = int.from_bytes(raw, "little")
    if w & 0x7c000000 == 0x14000000:                            # b, bl
        return pc + signed(w & 0x3ffffff, 26) * 4
    if w & 0xff000000 == 0x54000000 or w & 0x7e000000 == 0x34000000:        # b.cond, cbz
        return pc + signed(w >> 5 & 0x7ffff, 19) * 4
    if w & 0x7e000000 == 0x36000000:                            # tbz
        return pc + signed(w >> 5 & 0x3fff, 14) * 4
    if w & 0x1f000000 == 0x10000000:                            # adr, adrp
        by = signed((w >> 5 & 0x7ffff) << 2 | w >> 29 & 3, 21)
        return (pc & ~0xfff) + by * 4096 if w >> 31 else pc + by
    return None


def jumps(raw):
    """An indirect jump: how an interpreter goes from one bytecode instruction to the next."""
    if TRANSLATED:
        at = 1 if raw[0] >> 4 == 4 or raw[0] == 0x3e else 0
        return raw[at] == 0xff and raw[at + 1] >> 3 & 7 == 4
    w = int.from_bytes(raw, "little")
    return w & 0xfffffc1f == 0xd61f0000 or w & 0xfffff800 in (0xd61f0800, 0xd71f0800)


def start_of(code):
    """The address of the bytecode that runs, which from 3.11 on is inside the code object and rewritten in place."""
    return id(code) + types.CodeType.__basicsize__ if sys.version_info >= (3, 11) else id(code.co_code) + bytes.__basicsize__ - 1


def steps(call, args, buffers, module, job):
    """What the processor ran for each bytecode instruction in one call.

    No table of Python's internals: an indirect branch into the interpreter's loop starts a bytecode instruction, and the
    register that then points at the bytecode is the one whose opcode always goes with the same address. trace() counts the
    same call in Python's own way, and `differs` lists every count that isn't equal, so an empty one is the proof.
    """
    lib = ctypes.PyDLL(os.path.abspath(job["library"]))
    lib.step_on.argtypes, lib.step_count.restype, lib.step_rows.restype = [ctypes.c_uint64], ctypes.c_uint64, ctypes.c_void_p
    ours = [(name(c), c, start_of(c), len(c.co_code)) for c in codes(module)]
    gc.collect()
    gc.disable()
    for _ in range(job["warm"]):                                # until Python has rewritten its bytecode, as in a long run
        restore(buffers)
        call(*args)
    restore(buffers)
    failed = lib.step_on(job["limit"])
    if failed:
        raise OSError(f"This Python didn't let its instructions be recorded (step {failed}).")
    try:
        call(*args)
    finally:
        lib.step_off()
    total = lib.step_count()
    raw = memoryview((ctypes.c_uint64 * (32 * total)).from_address(lib.step_rows())).cast("B").cast("Q")
    pcs = raw[::32].tolist()
    dl = ctypes.CDLL(None).dladdr
    dl.argtypes = [ctypes.c_void_p, ctypes.POINTER(Where)]
    words, names, symbols, known = {}, {}, [], {}

    def symbol(pc):
        if pc not in names:
            at = Where()
            if dl(pc, ctypes.byref(at)):
                said = (at.name.decode("utf-8", "replace") if at.name else "", os.path.basename(at.file.decode("utf-8", "replace")))
                if said not in known:
                    known[said] = len(symbols)
                    symbols.append(said)
                names[pc] = (known[said], pc - (at.start or at.base or 0))
            else:
                names[pc] = None
        return names[pc]
    for pc in set(pcs):
        words[pc] = ctypes.string_at(pc, 15 if TRANSLATED else 4)
        symbol(pc)
    loop = {pc for pc in words if names[pc] and symbols[names[pc][0]][0].startswith(("_PyEval_EvalFrameDefault", "_TAIL_CALL_"))}
    after = [i for i in range(1, total) if pcs[i] in loop and pcs[i - 1] in loop and jumps(words[pcs[i - 1]])]

    def place(at):
        for k, (_, _, start, size) in enumerate(ours):
            if start <= at < start + size:
                return k, at - start
        return None
    best = (0, 0, 0)
    for r in range(31):
        for by in (0, -2):
            votes = {}
            for i in after:
                at = raw[32 * i + 1 + r] + by
                if place(at):
                    seen = votes.setdefault(ctypes.string_at(at, 1), {})
                    seen[pcs[i]] = seen.get(pcs[i], 0) + 1
            fits = {max(v, key=v.get): max(v.values()) for v in votes.values()}      # by address: two opcodes at one is no fit
            best = max(best, (sum(fits.values()), r, by))
    _, r, by = best
    parts, inside = [], None                                    # (function, offset, first step, last step)
    for i in after + [total]:
        if inside:
            parts.append((*inside[0], inside[1], i))
        now = place(raw[32 * i + 1 + r] + by) if i < total else None
        if now and parts and inside and parts[-1][:2] == now:   # the fast form gave up and the general one took over
            inside = (now, parts.pop()[2])
        else:
            inside = (now, i) if now else None
    over = bool(lib.step_over())
    if over and parts:
        parts.pop()                                             # cut off
    index, code, ops = {}, [], {}
    for k, at, a, b in parts:
        op = ops.setdefault(ours[k][0], {}).setdefault(str(at), {"times": 0, "instructions": 0, "paths": {}})
        op["times"] += 1
        op["instructions"] += b - a
        path = tuple(pcs[a:b])
        op["paths"][path] = op["paths"].get(path, 0) + 1
    for places in ops.values():
        for op in places.values():
            op["ways"] = len(op["paths"])
            path, times = max(op["paths"].items(), key=lambda x: x[1])
            op["length"], op["same"] = len(path), times
            for pc in path[:job["longest"]]:
                if pc not in index:
                    index[pc] = len(code)
                    to = goes_to(pc, words[pc])
                    code.append([hex(pc), words[pc].hex(), names[pc], hex(to) if to is not None else None, symbol(to) if to is not None else None])
            op["path"] = [index[pc] for pc in path[:job["longest"]]]
            del op["paths"]
    became = {ours[k][0]: {str(i.offset): i.opname for i, _ in instructions(c, **({"adaptive": True} if sys.version_info >= (3, 11) else {}))}
              for k, (_, c, _, _) in enumerate(ours)}
    restore(buffers)
    differs, fused = [], {}
    seen = trace(call, args)
    for f, c, _, _ in ours:
        got, said = {int(k): v["times"] for k, v in ops.get(f, {}).items()}, {int(k): v for k, v in seen.get(f, {}).items()}
        order = [i.offset for i, _ in instructions(c)]
        for at, then in zip(order, order[1:]):                  # Python 3.11 and 3.12 run some pairs as one
            if re.search(r"\w__\w|^PRECALL_|_JUMP$", became[f].get(str(at), "")) and got.get(at) and got.get(then, 0) != said.get(then, 0):
                got[then] = got.get(then, 0) + got[at]
                fused.setdefault(f, {})[str(then)] = str(at)
        made = next((at for at in order if became[f].get(str(at)) == "RETURN_GENERATOR"), -1)      # a generator starts after it is made
        starts = next((at for at in order if at > made and became[f].get(str(at), "").startswith("RESUME")), -1)
        for at in sorted({*got, *said}):
            op = became[f].get(str(at), "")
            if op.startswith("RESUME") or at < starts and at not in said:       # trace never sees RESUME, or what comes before the first
                continue
            if op == "NOT_TAKEN" and at not in got:                             # a mark that the jump above it steps over
                continue
            if got.get(at) != said.get(at):
                differs.append([f, at, got.get(at, 0), said.get(at, 0)])
    return {"n": job["n"], "instructions": sum(b - a for _, _, a, b in parts), "over": over, "differs": differs, "fused": fused,
            "ops": ops, "code": code, "symbols": symbols, "became": became}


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
    if verb == "tree":
        json.dump(tree(ast.parse(source)), sys.stdout)
        return
    with open(sys.argv[3], encoding="utf-8") as f:
        job = json.load(f)
    space = {"__name__": "kernel", "__file__": FILE}
    try:
        module = compile(source, FILE, "exec", dont_inherit=True)
        exec(module, space)
        call = space[job["function"]]
        args, buffers = arguments(job)
        if verb == "time":
            measure(call, args, buffers, job)
            print("J", json.dumps(specialized(call)))
        elif verb == "trace":
            print("J", json.dumps(trace(call, args)))
        elif verb == "steps":
            print("J", json.dumps(steps(call, args, buffers, module, job)))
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
