"""Python kernels for the CPU explorer: the same questions as core.py, asked of an interpreter instead of a compiler.

The listing is the interpreter's own bytecode. ARM and x86 run the same source: natively here, and in the x86 half of a
universal interpreter through Rosetta 2. The //@ lines become #@ lines, which also give the buffers their types:

    #@ n = 4096
    #@ a = 2.5
    #@ x: f32[n]
    #@ out y: f32[n]
    def kernel(n, a, x, y): ...
"""
from __future__ import annotations

import ast
import concurrent.futures
import json
import re
import subprocess
import tempfile
import threading
from pathlib import Path

import core
from core import Refused

TARGETS = {"py-arm": {"arch": "arm64", "label": "on this Mac", "runs": True}, "py-x86": {"arch": "x86_64", "label": "in Rosetta 2", "runs": True}}
TYPES = {"f32": "float", "f64": "double", "i8": "int8_t", "u8": "uint8_t", "i16": "int16_t", "u16": "uint16_t", "i32": "int32_t",
         "u32": "uint32_t", "i64": "int64_t", "u64": "uint64_t"}
PLACES = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]
LOOKING = threading.Lock()
_found = None


def _probe(path):
    """(version, what is known of it), or None."""
    code = ("import sys,json\ntry:\n import numpy; v=numpy.__version__\nexcept Exception: v=None\n"
            "print(json.dumps([sys.executable, '.'.join(map(str,sys.version_info[:3])), v]))")
    archs, numpy, where, version = [], {}, None, None
    for arch in ("arm64", "x86_64"):
        try:
            r = subprocess.run(["/usr/bin/arch", f"-{arch}", str(path), "-I", "-c", code], capture_output=True, text=True, timeout=60)
            exe, ver, np = json.loads(r.stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
        archs.append(arch)
        numpy[arch] = np
        where, version = where or exe, version or ver
    if not archs or where.startswith("/Users/"):
        return None
    return version, {"path": where, "label": "Python", "version": version, "archs": archs, "numpy": numpy}


def interpreters():
    """Pythons here that a sandboxed run may read (so none under /Users), newest first, with what each architecture can import."""
    global _found
    with LOOKING:
        if _found is None:
            paths = [Path(d, f"python3.{m}") for d in PLACES for m in range(19, 8, -1)] + [Path("/usr/bin/python3")]
            got = {}
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                for hit in pool.map(_probe, [x for x in paths if x.exists()]):
                    if hit:
                        got.setdefault("py" + hit[0], hit[1])
            _found = dict(sorted(got.items(), key=lambda x: [-int(n) for n in re.findall(r"\d+", x[1]["version"])]))
        return _found


def plan(source):
    """core.plan's shape, from kernel's own signature and the #@ lines."""
    if len(source) > core.MAX_SOURCE:
        raise Refused("The source is over 200 KB.")
    said, buffers = {}, {}
    for line in re.findall(r"^\s*#@\s*(.+?)\s*$", source, re.M):
        if m := re.fullmatch(r"(\w+)\s*=\s*(.+)", line):
            said[m[1]] = m[2]
        elif m := re.fullmatch(r"(out\s+)?(\w+)\s*:\s*(\w+)\s*\[(.+)\]", line):
            if m[3] not in TYPES:
                raise Refused(f"The type “{m[3]}” isn't known. Use {', '.join(TYPES)}.")
            buffers[m[2]] = {"name": m[2], "type": TYPES[m[3]], "role": "buffer", "out": bool(m[1]), "count": m[4]}
        else:
            raise Refused(f"“#@ {line}” isn't a setting. Write #@ n = 4096, #@ x: f32[n] or #@ out y: f32[n].")
    n = said.pop("n", "4096")
    if not re.fullmatch(r"\d{1,9}", n) or int(n) < 1:
        raise Refused("n must be a whole number from 1 to 999999999.")
    n = int(n)
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):                  # the chosen interpreter says what is wrong, in its own words
        tree = None
    params, names = [], set()
    if tree:
        fns = {f.name: f for f in tree.body if isinstance(f, ast.FunctionDef)}
        names = set(fns)
        if "kernel" not in fns:
            raise Refused("Write a function called kernel, such as def kernel(n, x, y):")
        a = fns["kernel"].args
        if a.vararg or a.kwarg or a.kwonlyargs:
            raise Refused("kernel must take plain arguments, such as def kernel(n, x, y):")
        for arg in (*a.posonlyargs, *a.args):
            if arg.arg == "n":
                params.append({"name": "n", "type": "int64_t", "role": "n"})
            elif arg.arg in buffers:
                params.append(buffers.pop(arg.arg))
            elif arg.arg in said:
                params.append({"name": arg.arg, "type": "double", "role": "scalar", "value": said.pop(arg.arg)})
            else:
                raise Refused(f"Say what {arg.arg} is: #@ {arg.arg}: f32[n] for a buffer, #@ {arg.arg} = 2.5 for a number.")
        if not any(p["role"] == "n" for p in params):
            raise Refused("The kernel needs a size argument called n.")
    out = {"params": params, "n": n, "flops": said.pop("flops", None), "tolerance": said.pop("tolerance", None),
           "reference": "reference" in names, "unknown": sorted([*said, *buffers]) if tree else []}
    for p in params:
        if p["role"] == "scalar":
            core.evaluate(p["value"], n)
    if out["flops"]:
        core.evaluate(out["flops"], n)
    if out["tolerance"] is not None:
        try:
            out["tolerance"] = float(out["tolerance"])
        except ValueError as err:
            raise Refused("tolerance must be a number, such as 1e-5.") from err
    core.counts(out, n)
    return out


def _pick(compiler, target):
    goal, tool = TARGETS.get(target), interpreters().get(compiler)
    if not goal:
        raise Refused("Unknown target.")
    if not tool:
        raise Refused("That Python isn't on this computer any more.")
    if goal["arch"] not in tool["archs"]:
        raise Refused(f"Python {tool['version']} here has no {'x86' if goal['arch'] == 'x86_64' else 'ARM'} half. Choose a universal one.")
    return goal, tool


def _python(tmp, tool, arch, args, timeout):
    real = str(Path(tmp).resolve())
    cmd = ["/usr/bin/sandbox-exec", "-p", core.SANDBOX.format(tmp=real), "/usr/bin/arch", f"-{arch}", tool["path"], "-I", "-B", "harness.py", *args]
    code, out, err = core._call(cmd, real, timeout, 16_000_000)
    if code is None:
        raise Refused(f"Python took over {timeout} seconds, so it was stopped. " + ("The Mac may be busy: try again." if args[0] == "list" else "Try a smaller n."))
    if code != 0:
        said = (err.strip().splitlines() or [f"Python ended with code {code}."])[-1][:300]
        if "numpy" in err.lower() and not tool["numpy"][arch] and re.search(r"(ImportError|ModuleNotFoundError):", err):
            said = (f"The NumPy installed for Python {tool['version']} is for ARM only, so this kernel can't run as x86." if tool["numpy"].get("arm64")
                    else f"Python {tool['version']} has no NumPy here. Choose a Python that has it.")
        raise Refused(said)
    return out


def _put(tmp, source):
    Path(tmp, "kernel.py").write_text(source)
    Path(tmp, "harness.py").write_text((core.HERE / "pyharness.py").read_text())


def compile_kernel(source, compiler, target):
    p = plan(source)
    goal, tool = _pick(compiler, target)
    with tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
        _put(tmp, source)
        got = json.loads(_python(tmp, tool, goal["arch"], ["list", "kernel.py"], 40))
    out = {"ok": "problem" not in got, "command": f"python{tool['version']}", "arch": goal["arch"], "target": target, "compiler": compiler,
           "plan": p, "problems": [got["problem"]] if "problem" in got else [], "remarks": []}
    if not out["ok"]:
        return out
    rows, functions, loops = [], [], []
    for f in sorted(got["functions"], key=lambda f: f["name"] != "kernel"):
        start, label = len(rows), {}
        for r in f["rows"]:
            if r["target"]:
                label[r["at"]] = f"L{len(label) + 1}"
        for r in f["rows"]:
            if r["at"] in label:
                rows.append({"label": label[r["at"]], "at": r["at"]})
            arg = f"to {label.get(r['jump'], r['jump'])}" if r["jump"] is not None else r["arg"]
            rows.append({"text": r["op"] + ("\t" + arg if arg else ""), "op": r["op"], "line": r["line"], "vec": None, "at": r["at"], "in": f["name"]})
            if r["jump"] is not None and r["jump"] <= r["at"]:
                first = next(i for i in range(start, len(rows)) if rows[i]["at"] == r["jump"])
                loops.append({"start": first, "end": len(rows) - 1, "label": label.get(r["jump"], ""), "function": f["name"]})
        functions.append({"name": f["name"], "start": start, "end": len(rows)})
    merged = {}
    for x in loops:                                    # two ways back to one place (a continue) are one loop
        if x["start"] not in merged or merged[x["start"]]["end"] < x["end"]:
            merged[x["start"]] = x
    loops = list(merged.values())
    for a in loops:
        body = [r for r in rows[a["start"]:a["end"] + 1] if "text" in r]
        a.update(inner=not any(b is not a and a["start"] <= b["start"] and b["end"] <= a["end"] for b in loops), instructions=len(body), vector=0,
                 lines=sorted({r["line"] for r in body if r["line"]}))
    loops.sort(key=lambda x: (x["function"] != "kernel", not x["inner"], -x["instructions"]))
    out.update(rows=rows, functions=functions, loops=loops)
    return out


def _job(tmp, p, n, function, **more):
    lengths = iter(core.counts(p, n)[0])
    params = []
    for x in p["params"]:
        if x["role"] == "buffer":
            params.append({"role": "buffer", "name": x["name"], "code": core.TYPES[x["type"]][0], "length": next(lengths), "out": x["out"]})
        elif x["role"] == "scalar":
            params.append({"role": "scalar", "value": core.evaluate(x["value"], n)})
        else:
            params.append({"role": "n"})
    Path(tmp, "job.json").write_text(json.dumps({"n": n, "function": function, "params": params, **more}))


def _tail(out):
    return json.loads(next(x[2:] for x in reversed(out.splitlines()) if x.startswith("J ")))


def run(source, compiler, target, n=None, sweep=False):
    p = plan(source)
    goal, tool = _pick(compiler, target)
    if not p["params"]:
        raise Refused("Fix the source first.")
    n = int(n or p["n"])
    if not 1 <= n <= 999_999_999:
        raise Refused("n must be from 1 to 999999999.")
    core.counts(p, n)
    arch, kind = goal["arch"], "translated" if goal["arch"] == "x86_64" else "measured"

    def go(verb, function, size, timeout, **more):
        _job(tmp, p, size, function, **more)
        return _python(tmp, tool, arch, [verb, "kernel.py", "job.json"], timeout)

    with core.MEASURE, tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
        _put(tmp, source)
        if sweep:
            return {"kind": kind, "target": target, "points": _sweep(go, p, kind), "machine": core.machine()}
        said = go("time", "kernel", n, 60, samples=15, min_us=2000)
        got = core._with_rates(core._summary(said, n, kind), p, n)
        small = min(n, 256)
        got["python"] = {"version": tool["version"], "special": _tail(said), "traced": small, "counts": _tail(go("trace", "kernel", small, 30))}
        got["python"]["per_element"] = sum(sum(x.values()) for x in got["python"]["counts"].values()) / small
        go("dump", "kernel", small, 30, out="kernel.bin")
        result = Path(tmp, "kernel.bin").read_bytes()
        got["output"] = {"n": small, "bytes": result}
        if p["reference"]:
            go("dump", "reference", small, 30, out="reference.bin")
            check = core._compare(result, Path(tmp, "reference.bin").read_bytes(), p, small)
            limit = p["tolerance"] if p["tolerance"] is not None else 1e-5
            check.update(n=small, tolerance=limit, ok=check["same"] or (check["max"] is not None and check["max"] <= limit))
            got["reference"] = check
    got["target"] = target
    return got


def _texts(code, arch, tool):
    """The text of each instruction, from its bytes: assembled again as data and read by objdump, each in a slot of its own."""
    slot = 4 if arch == "arm64" else 32                 # x86: 15 bytes were read, and what follows the instruction in them ends inside the slot
    data = "".join(".byte " + ",".join(f"0x{b}" for b in re.findall("..", c[1] + "90" * (slot - len(c[1]) // 2))) + "\n" for c in code)
    with tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
        Path(tmp, "words.s").write_text(".text\n_words:\n" + data)
        for cmd in ([tool, "-arch", arch, "-c", "words.s", "-o", "words.o"],
                    ["/usr/bin/objdump", "-d", "--no-show-raw-insn", *(["--mattr=+all"] if arch == "arm64" else ["--x86-asm-syntax=intel"]), "words.o"]):
            rc, out, err = core._call(cmd, tmp, 40, 16_000_000)
            if rc != 0:
                raise Refused("The instructions were recorded but couldn't be turned into text. " + (err.strip().splitlines() or [""])[-1][:200])
    said = {int(m[1], 16): m[2].strip() for m in re.finditer(r"^\s*([0-9a-f]+):\s+(.*)$", out, re.M)}
    return [said.get(i * slot, "?") for i in range(len(code))]


def steps(source, compiler, target, n=None):
    """The processor instructions one call of the kernel really ran, under the bytecode instruction each belongs to.

    Recorded one at a time at a small size (pystep.c), so nothing here is a speed. Python has no machine code made from the
    source: these are the interpreter's own instructions, and those of the C functions it calls."""
    p = plan(source)
    goal, tool = _pick(compiler, target)
    if not p["params"]:
        raise Refused("Fix the source first.")
    arch, size = goal["arch"], min(int(n or p["n"]), 32)
    clang = next((t["path"] for t in core.tools()["compilers"].values() if t["kind"] == "clang"), None)
    if not clang:
        raise Refused("Recording instructions needs clang: xcode-select --install.")
    with core.MEASURE, tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
        _put(tmp, source)
        rc, _, err = core._call([clang, "-arch", arch, "-O1", "-dynamiclib", "-isysroot", core.tools()["sdk"], str(core.HERE / "pystep.c"), "-o", "pystep.dylib"], tmp, 40)
        if rc != 0:
            raise Refused("The recorder didn't build. " + (err.strip().splitlines() or [""])[-1][:200])
        _job(tmp, p, size, "kernel", library="pystep.dylib", limit=400_000, warm=200, longest=600)
        try:
            got = _tail(_python(tmp, tool, arch, ["steps", "kernel.py", "job.json"], 60))
        except Refused as err:
            if re.search(r"code (-9|137)\b", str(err)):
                raise Refused(f"macOS doesn't let Apple's own Python {tool['version']} record its instructions on ARM. Choose another Python.") from err
            raise
    names = got["symbols"]

    def spot(at):
        return f"{names[at[0]][0] or names[at[0]][1]}{f'+{at[1]:#x}' if at[1] else ''}" if at else ""
    code = []
    for (pc, _, at, to, to_at), said in zip(got["code"], _texts(got["code"], arch, clang)):
        op, _, args = said.replace("\t", " ").partition(" ")
        if to and op == "adrp":
            args = args.split(",")[0] + f", {to}"       # a page of data: the nearest name would be a wrong one
        elif to:                                        # it was read in another place, so its target is written afresh
            here = at and to_at and at[0] == to_at[0]
            args = re.sub(r"(0x[0-9a-f]+|#-?\w+|-?\d+)?\s*(<[^>]*>)?$", "", args.strip()) + (f"+{to_at[1]:#x}" if here else spot(to_at) or to)
        else:
            args = re.sub(r"\s*(<[^>]*>|;.*|#(\s.*)?)$", "", args.strip())
        code.append({"at": pc, "text": op + ("\t" + args if args else ""), "in": at[0] if at else None, "offset": at[1] if at else None})
    got.update(code=code, symbols=[{"name": a, "image": b} for a, b in names], target=target, per_element=got["instructions"] / size,
               kind="translated" if arch == "x86_64" else "recorded", python=tool["version"])
    return got


def _sweep(go, p, kind):
    """core._sweep's sizes, up to 16 MB or until one call takes a tenth of a second."""
    points, last, goal = [], 0, 4096
    while goal <= 16 << 20:
        low, high = 1, 1 << 26
        while low < high:
            mid = (low + high + 1) // 2
            try:
                fits = core.counts(p, mid)[1] <= goal
            except Refused:
                fits = False
            low, high = (mid, high) if fits else (low, mid - 1)
        if low > last:
            s = core._with_rates(core._summary(go("time", "kernel", low, 40, samples=7, min_us=500, seconds=1), low, kind), p, low)
            points.append({k: s[k] for k in ("n", "bytes", "cycles", "ns", "ipc", "pcore", "spread", "share") if k in s}
                          | {"bytes_per_cycle": s["bytes"] / s["cycles"] if s["cycles"] else 0})
            last = low
            if s["ns"] > 1e8:
                break
        goal *= 2
    return points
