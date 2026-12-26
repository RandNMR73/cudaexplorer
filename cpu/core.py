"""The CPU explorer's engine: compile a kernel for ARM, x86 and RISC-V, map its assembly to the source, model its loops, run it.

Every number says where it came from (`kind`):
  measured    counted by this Mac's own core while the kernel ran natively
  translated  counted while Rosetta 2 ran the x86 build: ARM cycles of the translated code, never an x86 chip's speed
  simulated   an emulator ran the build (emulate.py): its results and what ran, never a time
  modelled    llvm-mca's static estimate for a named CPU's scheduling table; nothing ran
Standard library only. The compilers and llvm-mca are the ones installed on the computer.
"""
from __future__ import annotations

import array
import ast
import contextlib
import json
import math
import operator
import os
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import catalog

HERE = Path(__file__).resolve().parent
LLVM = Path("/opt/homebrew/opt/llvm/bin")
MEASURE = threading.Lock()                      # one run at a time: two would measure each other
MAX_SOURCE = 200_000
MOST = 16                       # buffers, and numbers, one kernel may take: harness.h has room for these
TYPES = {"float": ("f", 4), "double": ("d", 8), "int8_t": ("b", 1), "uint8_t": ("B", 1), "int16_t": ("h", 2),
         "uint16_t": ("H", 2), "int32_t": ("i", 4), "uint32_t": ("I", 4), "int": ("i", 4), "int64_t": ("q", 8),
         "uint64_t": ("Q", 8)}

# What a build can target. `runs` is what this Mac can execute; the rest compile and are modelled.
# `runs_in` names places in processors/runners.json: then emulate.py runs it. The chips by name come from the files in processors/.
TARGETS = {
    "arm-native": {"arch": "arm64", "label": "This Mac", "flags": ["-mcpu=native"], "runs": True},
    "arm-v8": {"arch": "arm64", "label": "ARMv8.2, NEON", "flags": ["-march=armv8.2-a"], "runs": True},
    "arm-v2": {"arch": "arm64", "label": "Neoverse V2, SVE2", "flags": ["-mcpu=neoverse-v2"], "runs": False, "runs_in": ["qemu-arm-max-128"], "bits": 128,
               "why": "Apple's cores have no SVE outside streaming mode. With QEMU this build can be simulated: brew install qemu."},
    "x86-v1": {"arch": "x86_64", "label": "x86-64, SSE2", "flags": ["-march=x86-64"], "runs": True},
    "x86-v2": {"arch": "x86_64", "label": "x86-64-v2, SSE4.2", "flags": ["-march=x86-64-v2"], "runs": True},
    "x86-v3": {"arch": "x86_64", "label": "x86-64-v3, AVX2 + FMA", "flags": ["-march=x86-64-v3"], "runs": True},
    "x86-v4": {"arch": "x86_64", "label": "x86-64-v4, AVX-512", "flags": ["-march=x86-64-v4"], "runs": False, "runs_in": ["bochs-sapphire-rapids"],
               "why": "Rosetta 2 doesn't run AVX-512. With Bochs this build can be simulated: brew install bochs."},
}
for _t in TARGETS.values():
    if "runs_in" in _t:
        _t["runs_in"] = [r for r in _t["runs_in"] if catalog.runner_path(r) is not None]
        _t["runs"], _t["places"] = bool(_t["runs_in"]), [catalog.RUNNERS[r]["label"] for r in _t["runs_in"]]
TARGETS.update(catalog.targets())


def on_this_mac(target):
    """Whether this Mac's own processor runs the build itself, not an emulator or Rosetta 2: only then can it be measured or recorded."""
    return TARGETS[target]["runs"] and TARGETS[target]["arch"] == "arm64" and not TARGETS[target].get("runs_in")
# llvm-mca's CPUs. `table` is the scheduling table LLVM really uses for it (llvmorg-23.1.8, AArch64Processors.td, X86.td).
MODELS = {
    "arm64": [
        {"id": "neoverse-v2", "label": "Neoverse V2", "table": "Neoverse V2"},
        {"id": "neoverse-n2", "label": "Neoverse N2", "table": "Neoverse N2"},
        {"id": "neoverse-v1", "label": "Neoverse V1", "table": "Neoverse V1"},
        {"id": "neoverse-n1", "label": "Neoverse N1", "table": "Neoverse N1"},
        {"id": "apple-m3", "label": "Apple M3", "table": "Cyclone (Apple A7, 2013)",
         "warn": "LLVM has no table for Apple's M chips. It uses the 2013 Cyclone one, so trust the measured cycles instead."},
    ],
    "x86_64": [
        {"id": "sapphirerapids", "label": "Intel Sapphire Rapids", "table": "Sapphire Rapids"},
        {"id": "icelake-server", "label": "Intel Ice Lake", "table": "Ice Lake"},
        {"id": "alderlake", "label": "Intel Alder Lake P", "table": "Alder Lake P"},
        {"id": "skylake-avx512", "label": "Intel Skylake-X", "table": "Skylake server"},
        {"id": "skylake", "label": "Intel Skylake", "table": "Skylake client"},
        {"id": "haswell", "label": "Intel Haswell", "table": "Haswell"},
        {"id": "znver4", "label": "AMD Zen 4", "table": "Zen 4"},
        {"id": "znver3", "label": "AMD Zen 3", "table": "Zen 3"},
        {"id": "znver5", "label": "AMD Zen 5", "table": "Zen 4", "warn": "LLVM 23 models Zen 5 with its Zen 4 table."},
    ],
}
catalog.models(MODELS)
NAMES = {"arm64": "ARM", "x86_64": "x86", "riscv64": "RISC-V"}
TRIPLES = {"arm64": "arm64-apple-macos13", "x86_64": "x86_64-apple-macos13", "riscv64": "riscv64-unknown-elf"}


class Refused(Exception):
    """A request that can't be done, in words for the person who made it."""


# ---------------------------------------------------------------- tools

def _version(path, *args):
    try:
        out = subprocess.run([str(path), *(args or ["--version"])], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    return next((line.strip() for line in out.splitlines() if line.strip()), "")


_tools = None


def tools():
    """The compilers and the model on this computer, looked up once."""
    global _tools
    if _tools:
        return _tools
    found = {}
    brew = LLVM / "clang"
    if brew.exists():
        found["clang"] = {"path": str(brew), "label": "Clang", "archs": ["arm64", "x86_64", "riscv64"], "kind": "clang"}
    apple = shutil.which("clang", path="/usr/bin")
    if apple:
        found["apple-clang"] = {"path": apple, "label": "Apple Clang", "archs": ["arm64", "x86_64"], "kind": "clang"}
    for major in range(19, 11, -1):
        gcc = shutil.which(f"gcc-{major}", path="/opt/homebrew/bin")
        if gcc:
            found["gcc"] = {"path": gcc, "label": "GCC", "archs": ["arm64"], "kind": "gcc"}
            break
    for t in found.values():
        line = _version(t["path"])
        number = re.search(r"\d+\.\d+(\.\d+)?", line)
        t["version"] = number.group(0) if number else ""
    mca = LLVM / "llvm-mca"
    sdk = subprocess.run(["xcrun", "--show-sdk-path"], capture_output=True, text=True).stdout.strip()
    _tools = {"compilers": found, "mca": str(mca) if mca.exists() else None, "sdk": sdk,
              "rosetta": Path("/Library/Apple/usr/libexec/oah/libRosettaRuntime").exists()}
    return _tools


def machine():
    def ctl(name):
        got = subprocess.run(["sysctl", "-n", name], capture_output=True, text=True).stdout.strip()
        return int(got) if got.isdigit() else got
    return {"cpu": ctl("machdep.cpu.brand_string"), "line": ctl("hw.cachelinesize"), "memory": ctl("hw.memsize"),
            "pcores": ctl("hw.perflevel0.physicalcpu"), "ecores": ctl("hw.perflevel1.physicalcpu"),
            "l1d": ctl("hw.perflevel0.l1dcachesize"), "l2": ctl("hw.perflevel0.l2cachesize")}


# ---------------------------------------------------------------- the plan: how to call the kernel

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Pow: operator.pow, ast.USub: operator.neg}


def evaluate(text, n):
    """A small arithmetic expression over n."""
    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.Name) and node.id == "n":
            return n
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            a, b = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Pow) and (abs(b) > 4 or abs(a) > 1e12):
                raise Refused(f"The power in “{text}” is too large.")
            return _OPS[type(node.op)](a, b)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](walk(node.operand))
        raise Refused(f"“{text}” isn't arithmetic over n.")
    try:
        return walk(ast.parse(str(text).strip(), mode="eval"))
    except (SyntaxError, ZeroDivisionError, OverflowError) as err:
        raise Refused(f"“{text}” isn't arithmetic over n.") from err


def blank_comments(source):
    """The source with comments and strings as spaces, the same length and lines."""
    keep = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)
    return keep.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), source)


def plan(source, lang="c", function=None, target="arm-native"):
    """The call. A function called `kernel` that takes n, numbers and pointers to numbers is read from its own signature and the //@ lines. Any other
    goes through anyfn.py, which gives the same shape with `call` in it."""
    import anyfn
    if function in (None, "kernel"):
        try:
            return kernel_plan(source)
        except Refused as err:
            plain = err
        if not re.search(r"\)[^;{}()]*\{", blank_comments(source)):           # nothing that looks like a function: say what one is
            raise plain
    return anyfn.plan(source, target, lang, function)


def kernel_plan(source):
    """The call of a `kernel`: its parameters from its own signature, and what the //@ lines say about them."""
    if len(source) > MAX_SOURCE:
        raise Refused("The source is over 200 KB.")
    said = {}
    for m in re.finditer(r"^\s*//@\s*(\w+)\s*=\s*(.+?)\s*$", source, re.M):
        said[m.group(1)] = m.group(2)
    code = blank_comments(source)
    m = re.search(r"\bvoid\s+kernel\s*\(([^)]*)\)\s*\{", code)
    if not m:
        raise Refused("There is no function here to call. Write one, such as void kernel(size_t n, const float *x, float *y) { … }. Any name and arguments will do.")
    params = []
    for piece in filter(None, (p.strip() for p in m.group(1).split(","))):
        words = re.sub(r"\b(restrict|__restrict__|__restrict|volatile|struct)\b", " ", piece)
        got = re.fullmatch(r"\s*(const\s+)?(?:std::)?(\w+)\s*(const\s+)?(\*?)\s*(?:const\s+)?(\w+)\s*(\[\s*\])?\s*", words)
        if not got:
            raise Refused(f"The parameter “{piece}” isn't one the harness can fill. Use n, a number or a pointer to numbers.")
        const, kind, const2, star, name, square = got.groups()
        pointer = bool(star or square)
        if name == "n" and not pointer:
            params.append({"name": "n", "type": kind, "role": "n"})
            continue
        if kind == "size_t" and not pointer:
            kind = "uint64_t"
        if kind not in TYPES:
            raise Refused(f"The harness doesn't know the type “{kind}”. It knows {', '.join(TYPES)}.")
        if pointer:
            params.append({"name": name, "type": kind, "role": "buffer", "out": not (const or const2),
                           "count": said.pop(name, "n")})
        else:
            params.append({"name": name, "type": kind, "role": "scalar", "value": said.pop(name, "1.5" if kind in ("float", "double") else "3")})
    if not any(p["role"] == "n" for p in params):
        raise Refused("The kernel needs a size parameter called n.")
    if max(sum(p["role"] == role for p in params) for role in ("buffer", "scalar")) > MOST:
        raise Refused(f"The harness takes up to {MOST} buffers and {MOST} numbers.")
    n = said.pop("n", "4096")
    if not re.fullmatch(r"\d{1,9}", n) or int(n) < 1:
        raise Refused("n must be a whole number from 1 to 999999999.")
    out = {"params": params, "n": int(n), "flops": said.pop("flops", None), "tolerance": said.pop("tolerance", None),
           "reference": bool(re.search(r"\bvoid\s+reference\s*\([^)]*\)\s*\{", code)), "unknown": sorted(said)}
    for p in params:
        if p["role"] == "scalar":
            float(evaluate(p["value"], out["n"]))
    if out["flops"]:
        evaluate(out["flops"], out["n"])
    if out["tolerance"] is not None:
        try:
            out["tolerance"] = float(out["tolerance"])
        except ValueError as err:
            raise Refused("tolerance must be a number, such as 1e-5.") from err
    counts(out, out["n"])
    return out


def _given(p, n):
    """What the harness is told about one size: the buffers' lengths, then the numbers, which may depend on n too."""
    if p.get("call"):
        import anyfn
        return anyfn.words(p, n)
    return [*counts(p, n)[0], *(repr(float(evaluate(x["value"], n))) for x in p["params"] if x["role"] == "scalar")]


def counts(p, n):
    """Each buffer's length for one n, and their bytes."""
    if p.get("call"):
        import anyfn
        now = anyfn.sized(p, n)
        return now["counts"], now["bytes"]
    got, total = [], 0
    for b in (x for x in p["params"] if x["role"] == "buffer"):
        c = int(evaluate(b["count"], n))
        if c < 1:
            raise Refused(f"{b['name']} would hold {c} numbers.")
        got.append(c)
        total += c * TYPES[b["type"]][1]
    if total > 512 << 20:
        raise Refused(f"The buffers would take {total >> 20} MB. The limit is 512 MB.")
    return got, total


# ---------------------------------------------------------------- compile

_FLAG = re.compile(r"-(O[0-3sz]|Ofast|D\w+(=[\w.+-]*)?|U\w+|std=[\w+]+|W[\w-]+(=\w+)?|f(?!plugin|pass-plugin|profile|use-ld|module|"
                   r"crash|sanitize|uto|lto|dump|save|diagnostics-|working|debug-prefix|test-)[\w-]+(=[\w.,-]+)?|m[\w.-]+(=[\w.+,-]+)?)")


def check_flags(text):
    """The person's flags. Only ones that change the code: nothing that names a file, a plugin or a linker."""
    flags = text.split()
    for f in flags:
        if not _FLAG.fullmatch(f):
            raise Refused(f"“{f}” isn't allowed here. Use optimization, -f, -m, -D, -std or -W flags.")
    return flags


class Stopped(Refused):
    pass


MINE, RUNS = threading.local(), {}              # the run this thread works for, and by a run's name its process and whether it was told to stop


@contextlib.contextmanager
def stoppable(name):
    """What _call() starts inside this can be ended by stop(name)."""
    MINE.run = RUNS[name] = run = {"proc": None, "stop": False}
    try:
        yield
        if run["stop"]:
            raise Stopped("Stopped.")
    except Refused as err:
        raise err if not run["stop"] or isinstance(err, Stopped) else Stopped("Stopped.") from None
    finally:
        MINE.run = None
        if RUNS.get(name) is run:
            del RUNS[name]


def stop(name):
    run = RUNS.get(name)
    if run:
        run["stop"] = True
        _end(run["proc"])
    return bool(run)


def _end(proc):
    if proc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _call(cmd, cwd, timeout, limit=4_000_000):
    """Run a command in its own process group, and end the whole group at the time limit."""
    run = getattr(MINE, "run", None)
    if run and run["stop"]:
        raise Stopped("Stopped.")
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(cwd), "TMPDIR": str(cwd), "LC_ALL": "C"}
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True)
    if run:
        run["proc"] = proc
        if run["stop"]:                         # it came while this was starting
            _end(proc)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _end(proc)
        proc.communicate()
        return None, "", ""
    finally:
        if run:
            run["proc"] = None
    if run and run["stop"]:
        raise Stopped("Stopped.")
    return proc.returncode, out[:limit].decode("utf-8", "replace"), err[:limit].decode("utf-8", "replace")


EXTRA: list = []                    # what a file on this computer needs to be built, see near(). Empty for what a page sends


def near(file):
    """The text of a file on this computer. Builds then find the headers beside it, and what its project says of it in compile_commands.json (perf/backends/cpu/flags.py)."""
    text, path = Path(file).read_text(encoding="utf-8"), Path(file).resolve()
    EXTRA[:] = ["-iquote", str(path.parent)]
    more = str(HERE.parent / "perf/backends/cpu")
    if more not in sys.path:
        sys.path.append(more)
    import flags as building
    found = building.database(path)
    entry = found and next((e for e in found[1] if building.same(e["file"], path)), None)
    if entry:
        EXTRA.extend(f for f in building.flags_of(entry)[0] if not f.startswith(("-O", "-m")))       # those two are the view's own choice
    return text


def _base(compiler, target, lang):
    t = tools()
    tool = t["compilers"].get(compiler)
    if not tool:
        raise Refused("That compiler isn't installed on this Mac.")
    goal = TARGETS.get(target)
    if not goal:
        raise Refused("Unknown target.")
    if goal["arch"] not in tool["archs"]:
        raise Refused(f"{tool['label']} on this Mac doesn't build for {NAMES[goal['arch']]}. Choose Clang.")
    flags = list(goal["flags"])
    cmd = [tool["path"]]
    if tool["kind"] == "clang":
        cmd += ["--target=" + TRIPLES[goal["arch"]]]
    if goal["arch"] == "riscv64":           # no operating system there, so only the few headers in bare/include
        cmd += [*(["-isystem", str(HERE / "bare/cxx")] if lang == "c++" else []), "-idirafter", str(HERE / "bare/include"), "-mabi=lp64d", "-mcmodel=medany", "-fno-math-errno"]
    elif t["sdk"] and tool["kind"] == "clang":            # GCC's fixed headers only fit the SDK it was built with
        cmd += ["-isysroot", t["sdk"]]
    if lang == "c++":
        cmd += ["-x", "c++", "-std=gnu++20", "-Drestrict=__restrict"]       # C's word, which C++ lacks: the C examples build as C++ too
    cmd += [f for f in EXTRA if not f.startswith("-std=") or ("++" in f) == (lang == "c++")]
    return cmd, flags, tool, goal


def _problems(text):
    got = []
    for m in re.finditer(r"^kernel\.\w+:(\d+):(\d+): (fatal error|error|warning): (.*)$", text, re.M):
        got.append({"line": int(m.group(1)), "col": int(m.group(2)), "level": "warning" if m.group(3) == "warning" else "error",
                    "text": re.sub(r" \[-W[^\]]*\]$", "", m.group(4))})
    return got[:50]


def _remarks(text, kind):
    """What the compiler says about vectorizing, unrolling and inlining, by source line."""
    got, seen = [], set()
    if kind == "clang":
        rx = r"^kernel\.\w+:(\d+):(\d+): remark: (.*?) \[-R(pass|pass-missed|pass-analysis)=([\w-]+)\]$"
        for m in re.finditer(rx, text, re.M):
            state = {"pass": "done", "pass-missed": "missed", "pass-analysis": "why"}[m.group(4)]
            got.append((int(m.group(1)), int(m.group(2)), state, m.group(5), m.group(3)))
    else:
        for m in re.finditer(r"^kernel\.\w+:(\d+):(\d+): (optimized|missed|note): +(.*)$", text, re.M):
            if m.group(3) != "note":
                got.append((int(m.group(1)), int(m.group(2)), "done" if m.group(3) == "optimized" else "missed", "vectorize", m.group(4)))
    out = []
    for line, col, state, by, said in got:
        if (line, state, said) not in seen:
            seen.add((line, state, said))
            out.append({"line": line, "col": col, "state": state, "pass": by, "text": said})
    return out[:80]


def compile_kernel(source, compiler="clang", target="arm-native", flags="-O3", lang="c", syntax="intel", function=None):
    """One build: its assembly mapped to the source, the compiler's own remarks and what went wrong."""
    cmd, tflags, tool, goal = _base(compiler, target, lang)
    try:
        p = plan(source, lang, function, target)
    except Refused as err:
        if not getattr(err, "problems", None):
            raise
        return {"ok": False, "command": " ".join([Path(tool["path"]).name, *tflags, *check_flags(flags)]), "arch": goal["arch"], "target": target, "compiler": compiler, "plan": None, "problems": err.problems, "remarks": []}
    source = p.get("source", source)
    mine = check_flags(flags)
    remarks = (["-Rpass=loop-vectorize|slp-vectorizer|loop-unroll", "-Rpass-missed=loop-vectorize|slp-vectorizer",
                "-Rpass-analysis=loop-vectorize"] if tool["kind"] == "clang" else ["-fopt-info-vec-optimized-missed"])
    x86 = goal["arch"] == "x86_64"
    style = ["-masm=intel"] if x86 and syntax == "intel" else []
    with tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
        file = "kernel.cpp" if lang == "c++" else "kernel.c"
        Path(tmp, file).write_text(source)
        full = [*cmd, *tflags, *mine, *style, *remarks, "-g1", "-fno-exceptions", "-S", file, "-o", "kernel.s"]
        code, _, err = _call(full, tmp, 30)
        if code is None:
            raise Refused("The compiler took over 30 seconds, so it was stopped.")
        asm = Path(tmp, "kernel.s").read_text() if code == 0 else ""
    shown = " ".join([Path(tool["path"]).name, *tflags, *mine, *style])
    out = {"ok": code == 0, "command": shown, "arch": goal["arch"], "target": target, "compiler": compiler, "plan": {k: v for k, v in p.items() if k not in ("call", "unit", "source")},
           "problems": _problems(err), "remarks": _remarks(err, tool["kind"]) if code == 0 else []}
    if code != 0 and not out["problems"]:
        out["problems"] = [{"line": 1, "col": 1, "level": "error", "text": (err.strip().splitlines() or ["The build failed."])[-1][:300]}]
    if code == 0:
        out.update(parse_asm(asm, goal["arch"], p.get("symbol")))
        if p.get("call") and not any(f["name"] == symbol_name(p["symbol"]) for f in out["functions"]):
            raise Refused(f"The build has no function {p['function']}: an #if may leave it out for this target.")
    return out


# ---------------------------------------------------------------- the listing

_BRANCH = {"arm64": re.compile(r"^(b|b\.\w+|b(?:eq|ne|cs|hs|cc|lo|mi|pl|vs|vc|hi|ls|ge|lt|gt|le|any|none|first|nfrst|last|nlast|pmore|plast)|cbz|cbnz|tbz|tbnz)$"), "x86_64": re.compile(r"^j\w+$"), "riscv64": re.compile(r"^(j|b(eq|ne|lt|ge|gt|le)u?z?)$")}


def vector_kind(arch, text):
    """Whether an instruction works on vectors, and how wide: 'v512', 'v256', 'v128', 'sve', 'rvv', or None."""
    op, _, rest = text.partition("\t")
    if arch == "x86_64":
        if re.search(r"\bzmm\d+", text):
            return "v512"
        if re.search(r"\bymm\d+", text):
            return "v256"
        if re.search(r"\bxmm\d+", text):
            # the last letters say it: ss and sd work on one number, ps, pd and p… on the whole register
            return None if re.search(r"(ss|sd)$", op) or re.match(r"v?(mov[dq]|cvts|ucomis|comis)", op) else "v128"
        return None
    if arch == "riscv64":
        return "rvv" if op.startswith("v") and not op.startswith("vset") else None
    if re.search(r"\bz\d+(\.[bhsd])?\b", rest):
        return "sve"
    if re.search(r"\.(\d*[bhsd]|\d+[bhsd])$", op) and re.search(r"\bv\d+", rest) or re.search(r"\bv\d+\.\d+[bhsd]\b", rest) \
            or re.search(r"\bq\d+\b", rest):
        return "v128"
    return None


def parse_asm(text, arch, symbol=None):
    """Rows of the listing, by function, with each instruction's source line, and the loops the branches make."""
    rows, functions, line, fn, files = [], [], None, None, {}
    for raw in text.splitlines():
        cut = raw.split("\t;", 1)[0] if arch == "arm64" else raw.split("##", 1)[0]
        s = re.split(r"\s+;\s|\s+//\s", cut, maxsplit=1)[0].rstrip() if arch == "arm64" else cut.split("#", 1)[0].rstrip() if arch == "riscv64" else cut.rstrip()
        bare = s.strip()
        if not bare or bare.startswith((";", "##", "//", "#")):
            continue
        m = re.match(r'\.file\s+(\d+)\s+(?:"[^"]*"\s+)?"([^"]*)"', bare)
        if m:
            files[m.group(1)] = m.group(2)
            continue
        m = re.match(r"\.loc\s+(\d+)\s+(\d+)", bare)
        if m:
            mine = re.search(r"(^|/)kernel\.\w+$", files.get(m.group(1), "kernel.c"))
            line = int(m.group(2)) if mine and m.group(2) != "0" else None
            continue
        if re.match(r"\.section|\.subsections|\.data|\.const|\.literal", bare) and "__text" not in bare and not re.match(r"\.section\s+\.text", bare):
            fn = None
            continue
        m = re.match(r'^"?([\w.$]+)"?:', s)
        if m:
            name = m.group(1)
            if re.match(r"(Lfunc|Ltmp|LBE|LFB|LFE|LVL|LCFI|LBI|LBB\d+_\d+E|Lloh|LM\d|LEH|LCOLD|LHOT|LFSB)", name):
                continue
            if arch == "riscv64":           # an ELF file: names have no underscore, and a compiler's own labels start with .L
                if re.match(r"\.L(func|tmp|pcrel)", name):
                    continue
                name = name if name.startswith(".L") else "_" + name
            if name.startswith("_") and not name.startswith("__cfi"):
                fn = re.sub(r"^_", "", name)
                nice = re.match(r"_Z\d+(\w+?)(?:[mjiyxhstlabdfPKR]\w*)?$", fn)
                short = symbol_name(symbol) if symbol and fn == symbol else "kernel" if re.match(r"_Z6kernel", fn) else "reference" if re.match(r"_Z9reference", fn) else fn
                functions.append({"name": short if nice or short != fn else fn, "start": len(rows)})
                line = None
                continue
            if fn is not None:
                rows.append({"label": name})
            continue
        if bare.startswith(".") or fn is None:
            continue
        op, _, args = bare.partition("\t") if "\t" in bare else bare.partition(" ")
        body = op + ("\t" + args.strip() if args.strip() else "")
        rows.append({"text": body, "op": op, "line": line, "vec": vector_kind(arch, body)})
    for i, f in enumerate(functions):
        f["end"] = functions[i + 1]["start"] if i + 1 < len(functions) else len(rows)
    functions = [f for f in functions if f["end"] > f["start"]]
    first = symbol_name(symbol) if symbol else "kernel"
    functions.sort(key=lambda f: f["name"] != first)
    return {"rows": rows, "functions": functions, "loops": find_loops(rows, functions, arch, first)}


def symbol_name(symbol):
    """A function's own name, from the one a C++ compiler gives it: _ZN4math3rmsEPKfm is rms."""
    m, last = re.match(r"_ZN?K?(?=\d)", symbol), symbol
    at = m.end() if m else 0
    while m:
        d = re.match(r"\d+", symbol[at:])
        if not d:
            break
        at += len(d[0])
        last, at = symbol[at:at + int(d[0])], at + int(d[0])
        if not symbol.startswith("_ZN"):
            break
    return last


def find_loops(rows, functions, arch, first="kernel"):
    """Loops: a branch back to a label above it. An inner loop holds no other. The first one is the busiest guess."""
    loops = []
    for f in functions:
        at, spans = {}, {}
        for i in range(f["start"], f["end"]):
            r = rows[i]
            if "label" in r:
                at[r["label"]] = i
            elif _BRANCH[arch].match(r["op"]):
                goal = r["text"].split("\t")[-1].split(",")[-1].strip()
                if goal in at:
                    spans[at[goal]] = i
        got = [{"start": s, "end": e, "label": rows[s]["label"], "function": f["name"]} for s, e in spans.items()]
        for a in got:
            a["inner"] = not any(b is not a and a["start"] <= b["start"] and b["end"] <= a["end"] for b in got)
            body = [r for r in rows[a["start"]:a["end"] + 1] if "text" in r]
            a["instructions"] = len(body)
            a["vector"] = sum(1 for r in body if r["vec"])
            a["lines"] = sorted({r["line"] for r in body if r["line"]})
        loops += got
    # the main loop: inner, in the kernel, with the most vector work, then the longest
    loops.sort(key=lambda x: (x["function"] != first, not x["inner"], -x["vector"], -x["instructions"]))
    return loops


# ---------------------------------------------------------------- the model

def _split_writeback(text):
    """A load or store that also moves its pointer, as the access and an add. llvm-mca gives the moved pointer the load's
    latency, so a plain copy loop looks like a chain of loads; the cores compute the address in one cycle."""
    m = re.fullmatch(r"((?:ld|st)\w*(?:\.\w+)?\t.*)\[(\w+)\], #(-?\d+)", text)
    if m:
        how = "add" if int(m.group(3)) >= 0 else "sub"
        return [f"{m.group(1)}[{m.group(2)}]", f"{how}\t{m.group(2)}, {m.group(2)}, #{abs(int(m.group(3)))}"]
    m = re.fullmatch(r"((?:ld|st)\w*(?:\.\w+)?\t.*)\[(\w+), #(-?\d+)\]!", text)
    if m:
        how = "add" if int(m.group(3)) >= 0 else "sub"
        return [f"{how}\t{m.group(2)}, {m.group(2)}, #{abs(int(m.group(3)))}", f"{m.group(1)}[{m.group(2)}]"]
    return [text]


def _grouping(rows, start, end):
    """How RISC-V vector registers are grouped and how wide an element is when a loop starts, as the comments llvm-mca wants: it can't see
    a vsetvli that ran before the loop."""
    for r in reversed(rows[:start]):
        m = re.match(r"vseti?vli?\t.*\be(\d+), *(mf?\d)", r.get("text", ""))
        if m:
            return [f"# LLVM-MCA-RISCV-LMUL {m.group(2).upper()}", f"# LLVM-MCA-RISCV-SEW E{m.group(1)}"]
    return []


def model(rows, start, end, arch, cpu, syntax="intel", iterations=100):
    """llvm-mca on one loop: cycles an iteration, what limits it, pressure by port and a timeline."""
    mca = tools()["mca"]
    if not mca:
        raise Refused("llvm-mca isn't installed. Homebrew's llvm has it: brew install llvm.")
    known = next((m for m in MODELS[arch] if m["id"] == cpu), None)
    if not known:
        raise Refused("Unknown CPU model.")
    if not known["table"]:
        raise Refused(known["warn"])
    if not 0 <= start <= end < len(rows):
        raise Refused("Choose a loop in the listing.")
    part = rows[start:end + 1]
    index = [start + i for i, r in enumerate(part) if "text" in r]
    if not index or len(index) > 600:
        raise Refused("The model takes a loop of 1 to 600 instructions.")
    if any(re.match(r"(bl|blr|call\w*)$", r["op"]) for r in part if "text" in r):
        raise Refused("This loop calls a function, and the model can't see inside a call.")
    inside = {r["label"] for r in part if "label" in r}
    needed = {r["text"].split("\t")[-1].split(",")[-1].strip() for r in part if "text" in r and _BRANCH[arch].match(r["op"])}
    lines = [".intel_syntax noprefix"] if arch == "x86_64" and syntax == "intel" else _grouping(rows, start, end) if arch == "riscv64" else []
    index, split = [], 0
    for i, r in enumerate(part):
        if "label" in r:
            lines.append(f"{r['label']}:")
            continue
        for text in _split_writeback(r["text"]) if arch == "arm64" else [r["text"]]:
            lines.append("\t" + text)
            index.append(start + i)
        split += index[-2:] == [start + i] * 2
    lines += [f"{name}:" for name in sorted(needed - inside)]
    triple = {"arm64": "arm64-apple-macos", "x86_64": "x86_64-apple-macos"}.get(arch, TRIPLES[arch])
    with tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
        Path(tmp, "loop.s").write_text("\n".join(lines) + "\n")
        code, out, err = _call([mca, f"-mtriple={triple}", f"-mcpu={cpu}", f"-iterations={iterations}", "-timeline",
                                "-timeline-max-iterations=3", "-timeline-max-cycles=120", "-bottleneck-analysis", "-json", "loop.s"], tmp, 20)
    if code is None:
        raise Refused("The model took over 20 seconds, so it was stopped.")
    if code != 0:
        why = next((x.split("error:", 1)[1].strip() for x in err.splitlines() if "error:" in x), "it failed")
        raise Refused(f"The {known['label']} model can't read this loop: {why}.")
    data = json.loads(out.replace("\x00", "").replace("\\u0000", "") if "\x00" in out or "\\u0000" in out else out, strict=False)
    region = data["CodeRegions"][0]
    s = region["SummaryView"]
    names = data["TargetInfo"]["Resources"]
    count = len(index)
    use, per = [0.0] * len(names), {}
    for x in region["ResourcePressureView"]["ResourcePressureInfo"]:
        if x["InstructionIndex"] < count:
            use[x["ResourceIndex"]] += x["ResourceUsage"]
            per.setdefault(x["InstructionIndex"], {})[x["ResourceIndex"]] = round(x["ResourceUsage"], 2)
    info = {x["Instruction"]: x for x in region["InstructionInfoView"]["InstructionList"]}
    cycles = s["TotalCycles"] / s["Iterations"]
    names = [re.sub(r"[\x00.]+", ".", name).rstrip(".") for name in names]
    ports = [{"name": f"{name} {names[:i].count(name) + 1}" if names.count(name) > 1 else name, "use": round(u, 2)}
             for i, (name, u) in enumerate(zip(names, use))]
    for i, port in enumerate(ports):
        port["index"] = i
    steps = [{"iteration": i // count, "row": index[i % count], "ready": t["CycleReady"], "dispatched": t["CycleDispatched"],
              "issued": t["CycleIssued"], "executed": t["CycleExecuted"], "retired": t["CycleRetired"]}
             for i, t in enumerate(region.get("TimelineView", {}).get("TimelineInfo", []))]
    return {"kind": "modelled", "cpu": known, "cycles": round(cycles, 2), "ipc": round(s["IPC"], 2),
            "uops": round(s["TotaluOps"] / s["Iterations"], 1), "width": s["DispatchWidth"],
            "throughput": round(s["BlockRThroughput"], 2), "ports": [p for p in ports if p["use"] > 0.004],
            "limit": bottleneck(cycles, s, ports, region.get("BottleneckAnalysis") or {}),
            "rows": _by_row(index, info, per), "timeline": steps, "start": start, "end": end,
            "note": f"{split} post-increment accesses are modelled as an access and an add, because llvm-mca charges the "
                    "pointer update the load's whole latency." if split else ""}


def _by_row(index, info, per):
    """The model's facts for each listing row; a split access adds up its two parts."""
    got = {}
    for i, row in enumerate(index):
        x, r = info[i], got.setdefault(row, {"row": row, "latency": 0, "rthroughput": 0, "uops": 0, "load": False, "store": False, "ports": {}})
        r["latency"] = max(r["latency"], x["Latency"])
        r["rthroughput"] = max(r["rthroughput"], round(x["RThroughput"], 2))
        r["uops"] += x["NumMicroOpcodes"]
        r["load"] |= x["mayLoad"]
        r["store"] |= x["mayStore"]
        for port, use in per.get(i, {}).items():
            r["ports"][port] = round(r["ports"].get(port, 0) + use, 2)
    return list(got.values())


def bottleneck(cycles, s, ports, found):
    """In words, what holds the loop back in the model: the front end, a port, or waiting for results."""
    front = s["TotaluOps"] / s["Iterations"] / s["DispatchWidth"]
    bound = s["BlockRThroughput"]
    if cycles > bound * 1.25 + 0.5:
        return {"kind": "dependency", "text": f"Waiting for results. The ports could do {bound:.2f} cycles, but a chain of dependent instructions takes {cycles:.2f}."}
    if front >= bound * 0.98:
        return {"kind": "front end", "text": f"Issue width. {s['TotaluOps'] / s['Iterations']:.0f} micro-ops fill {s['DispatchWidth']} slots a cycle."}
    top = max(ports, key=lambda p: p["use"], default=None)
    return {"kind": "ports", "text": f"Port pressure, highest on {top['name']}." if top else "Port pressure."}


# ---------------------------------------------------------------- run

SANDBOX = ('(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (subpath "{tmp}"))'
           '(allow file-write-data (literal "/dev/null"))(deny file-read-data (subpath "/Users"))')
SIGNALS = {4: "It stopped on an instruction this processor doesn't have (SIGILL). Rosetta 2 doesn't run AVX-512.",
           11: "It read or wrote outside its buffers (SIGSEGV). Check n and the buffer lengths in the //@ lines.",
           10: "It read or wrote a bad address (SIGBUS). Check n and the buffer lengths in the //@ lines.",
           8: "It divided a whole number by zero (SIGFPE).", 6: "It aborted (SIGABRT).", 5: "It hit a trap (SIGTRAP)."}


def _main(p, function):
    if p.get("call"):
        import anyfn
        return anyfn.main(function)
    decl, args, table, k, scalars = [], [], [], 0, 0
    for x in p["params"]:
        if x["role"] == "n":
            decl.append(x["type"]); args.append(f"({x['type']})n")
        elif x["role"] == "scalar":
            decl.append(x["type"]); args.append(f"({x['type']})scalar_[{scalars}]")
            scalars += 1
        else:
            decl.append(("" if x["out"] else "const ") + x["type"] + " *")
            args.append(f"({x['type']} *)buf[{k}]")
            table.append(f'{{"{x["name"]}", "{x["type"]}", sizeof({x["type"]}), {int(x["out"])}}}')
            k += 1
    return (f'#include "harness.h"\nvoid {function}({", ".join(decl)});\n'
            f"static void call(size_t n) {{ {function}({', '.join(args)}); }}\n"
            f"static const Param params[] = {{ {', '.join(table) or '{0}'} }};\n"
            f"int main(int argc, char **argv) {{ run(params, {k}, {scalars}, call, argc, argv); return 0; }}\n")


def _build(tmp, source, p, compiler, target, flags, lang, function="kernel"):
    cmd, tflags, _, _ = _base(compiler, target, lang)
    ext = "cpp" if lang == "c++" else "c"
    Path(tmp, f"kernel.{ext}").write_text(p.get("unit", source))
    own = "c" if p.get("call") else lang
    main = f"main_{function}.{'cpp' if own == 'c++' else 'c'}"
    Path(tmp, main).write_text(_main(p, function))
    shutil.copy(HERE / "harness.h", tmp)
    if p.get("call"):
        shutil.copy(HERE.parent / "calls/shared.h", tmp)
    # the kernel is its own file, so the harness's call can't be inlined into it or folded away. Clang builds the
    # harness and links for every compiler, so only the kernel differs.
    clang = next((k for k in (compiler, "clang", "apple-clang") if tools()["compilers"].get(k, {}).get("kind") == "clang"), None)
    if not clang:
        raise Refused("Running needs Clang. Install Apple's command line tools: xcode-select --install.")
    host = _base(clang, target, own)[0]
    libs = []
    if lang == "c++":                                   # each compiler's own library, as its own driver would link it
        libs = [_call([cmd[0], "-print-file-name=libstdc++.dylib"], tmp, 10)[1].strip()] if tools()["compilers"][compiler]["kind"] != "clang" else ["-lc++"]
    for args in ([*cmd, *tflags, *check_flags(flags), "-fno-exceptions", "-c", f"kernel.{ext}", "-o", "kernel.o"],
                 [*host, "-O2", "-w", "-c", main, "-o", f"main_{function}.o"],
                 [*[c for c in host if c not in ("-x", "c++")], "kernel.o", f"main_{function}.o", *libs, "-o", f"bench_{function}"]):
        code, _, err = _call(args, tmp, 30)
        if code != 0:
            found = [x["text"] for x in _problems(err) if x["level"] == "error"]
            raise Refused(found[0] if found else (err.strip().splitlines() or ["The build failed."])[-1][:300])


def _execute(tmp, function, args, timeout):
    real = os.path.realpath(tmp)
    cmd = ["/usr/bin/sandbox-exec", "-p", SANDBOX.format(tmp=real), f"{real}/bench_{function}", *map(str, args)]
    code, out, err = _call(cmd, real, timeout)
    if code is None:
        raise Refused(f"The run took over {timeout} seconds, so it was stopped.")
    if code != 0:
        number = -code if code < 0 else code - 128 if code > 128 else 0
        raise Refused(SIGNALS.get(number) or (err.strip().splitlines() or [f"The run ended with code {code}."])[-1][:300])
    return out


def _summary(out, n, kind):
    """The samples as numbers for one call. Cycles come first: on a busy Mac they hold still when the clock doesn't."""
    rows = [tuple(map(int, x.split()[1:])) for x in out.splitlines() if x.startswith("S ")]
    if not rows:
        raise Refused("The run printed no samples.")
    pick = [r for r in rows if r[3] and r[5] / r[3] >= 0.95]
    enough = len(pick) >= 3
    use = pick if enough else rows
    cyc = [r[3] / r[0] for r in use]
    med = statistics.median(cyc)
    mad = statistics.median(abs(c - med) for c in cyc)
    cpu, wall, ins = (statistics.median(r[k] / r[0] for r in use) for k in (2, 1, 4))
    share = sum(r[2] for r in rows) / max(1, sum(r[1] for r in rows))
    notes = []
    if not enough:
        notes.append("Most samples ran on an efficiency core, so the cycles mix two kinds of core. Run it again when the Mac is quieter.")
    if share < 0.8:
        notes.append(f"The Mac was busy: the kernel had a core {share * 100:.0f}% of the time. Cycles leave the waiting out; wall time doesn't.")
    if med and mad / med > 0.03:
        notes.append(f"The samples differ by {mad / med * 100:.0f}% around the middle one.")
    return {"kind": kind, "n": n, "calls": rows[0][0], "samples": len(rows), "used": len(use), "pcore": enough,
            "cycles": med, "cycles_min": min(cyc), "spread": mad / med if med else 0, "instructions": ins,
            "ipc": ins / med if med else 0, "ns": cpu, "wall_ns": wall, "ghz": med / cpu if cpu else 0, "share": share,
            "all": [round(c, 2) for c in cyc], "notes": notes}


def _with_rates(got, p, n):
    _, total = counts(p, n)
    got["per_element"] = got["cycles"] / n
    got["bytes"] = total
    if p["flops"]:
        ops = float(evaluate(p["flops"], n))
        got["flops_per_cycle"] = ops / got["cycles"] if got["cycles"] else 0
        got["gflops"] = ops / got["ns"] if got["ns"] else 0
    return got


def _compare(a, b, p, n):
    """Two results, number by number: the same bits, or the largest relative difference and where it is."""
    if p.get("call"):
        import anyfn
        return anyfn.compare(p, a, b)
    lengths = counts(p, n)[0]
    size = sum(c * TYPES[x["type"]][1] for x, c in zip([x for x in p["params"] if x["role"] == "buffer"], lengths) if x["out"])
    if len(a) != size or len(b) != size:
        raise Refused(f"The outputs should hold {size:,} bytes, but they hold {len(a):,} and {len(b):,}.")
    if a == b:
        return {"same": True, "max": 0.0}
    worst, where, at, off = 0.0, None, 0, 0
    for x, count in zip([x for x in p["params"] if x["role"] == "buffer"], lengths):
        if not x["out"]:
            continue
        code, size = TYPES[x["type"]]
        u, v = array.array(code), array.array(code)
        u.frombytes(a[off:off + count * size])
        v.frombytes(b[off:off + count * size])
        off += count * size
        for i, (g, h) in enumerate(zip(u, v)):
            if g == h or (g != g and h != h):
                continue
            d = abs(g - h) / max(abs(g), abs(h), 1e-300) if math.isfinite(g) and math.isfinite(h) else math.inf
            if d > worst:
                worst, where, at = d, x["name"], i
    return {"same": False, "max": worst if math.isfinite(worst) else None, "buffer": where, "index": at}


def run(source, target, compiler="clang", flags="-O3", lang="c", n=None, sweep=False, function=None):
    """Run one build here. Native ARM is measured; x86 goes through Rosetta 2 and is labelled so."""
    goal = TARGETS.get(target)
    if not goal:
        raise Refused("Unknown target.")
    p = plan(source, lang, function, target)
    if not goal["runs"]:
        raise Refused(goal["why"])
    if "runs_in" in goal:                   # a chip by name: an emulator, unless Rosetta 2 has everything the build uses
        import emulate
        place = emulate.choose(source, p, compiler, target, flags, lang)
        if place != "rosetta":
            if sweep:
                raise Refused("A sweep measures time, and an emulator has none to give.")
            return emulate.run(source, target, compiler, flags, lang, n, place, function)
    x86 = goal["arch"] == "x86_64"
    if x86 and not tools()["rosetta"]:
        raise Refused("Rosetta 2 isn't installed, so x86 builds can't run on this Mac.")
    n = int(n or p["n"]) if p.get("scaled", True) else 1
    if not 1 <= n <= 999_999_999:
        raise Refused("n must be from 1 to 999999999.")
    if sweep and not p.get("scaled", True):
        raise Refused(f"{p['function']} has no size to sweep: nothing it is given says how much data there is.")
    kind = "translated" if x86 else "measured"
    sizes, total = _given(p, n), counts(p, n)[1]
    with MEASURE, tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
        _build(tmp, source, p, compiler, target, flags, lang)
        if sweep:
            return {"kind": kind, "target": target, "points": _sweep(tmp, p, kind), "machine": machine()}
        got = _with_rates(_summary(_execute(tmp, "kernel", ["time", n, 21, 300, "-", *sizes], 25), n, kind), p, n)
        small = n if total <= 4 << 20 else min(n, 256)
        lengths = _given(p, small)
        _execute(tmp, "kernel", ["dump", small, 1, 1, "kernel.bin", *lengths], 15)
        result = Path(tmp, "kernel.bin").read_bytes()
        got["output"] = {"n": small, "bytes": result}
        if p["reference"]:
            _build(tmp, source, p, compiler, target, flags, lang, "reference")
            _execute(tmp, "reference", ["dump", small, 1, 1, "reference.bin", *lengths], 15)
            check = _compare(result, Path(tmp, "reference.bin").read_bytes(), p, small)
            limit = p["tolerance"] if p["tolerance"] is not None else 1e-5
            check.update(n=small, tolerance=limit, ok=check["same"] or (check["max"] is not None and check["max"] <= limit))
            got["reference"] = check
            got["reference_run"] = _summary(_execute(tmp, "reference", ["time", n, 9, 300, "-", *sizes], 25), n, kind)
    got["target"] = target
    if p.get("call"):
        got.update(function=p["function"], says=p["says"] if n == p["n"] else _sized(p, n)["says"], scaled=p["scaled"])
        got["notes"].append("Each sample starts from the same data, and the calls inside one go on from what the last call left.")
        if p["scaled"] and _several(p) > 1:
            got["notes"].append(f"{_several(p)} of its numbers were given n, so the work grows faster than n, and the numbers an element are for one n.")
        if not p["scaled"]:
            got["notes"].append("Nothing here says how much data there is, so the numbers are for one whole call.")
    return got


def _several(p):
    import anyfn
    return anyfn.sizes(p)


def _sized(p, n):
    import anyfn
    return anyfn.sized(p, n)


def _doubling(p):
    """The sizes to sweep for any function: (n, bytes). Each needs a watched run of its own to find the buffers' lengths, so nothing is searched for."""
    n, out = 4, []
    while n <= 1 << 24:
        try:
            now = _sized(p, n)
        except Refused:
            break
        if now["bytes"] > 64 << 20 or not now["checked"]:
            break
        if now["bytes"] >= 4096 and (not out or now["bytes"] > out[-1][1]):
            out.append((n, now["bytes"]))
        n *= 2
    if not out:
        raise Refused(f"{p['function']} takes no buffers that grow with a size, so there is nothing to sweep.")
    return out


def _sweep(tmp, p, kind):
    """The same kernel over working sets from 4 KB to 64 MB: where each cache ends shows as a step."""
    points, last, goal = [], 0, 4096
    if p.get("call"):
        for n, total in _doubling(p):
            s = _with_rates(_summary(_execute(tmp, "kernel", ["time", n, 7, 120, "-", *_given(p, n)], 25), n, kind), p, n)
            points.append({k: s[k] for k in ("n", "bytes", "cycles", "ns", "ipc", "pcore", "spread", "share") if k in s} | {"bytes_per_cycle": total / s["cycles"] if s["cycles"] else 0})
        return points
    while goal <= 64 << 20:
        low, high = 1, 1 << 26                  # the largest n whose buffers fit the goal
        while low < high:
            mid = (low + high + 1) // 2
            try:
                fits = counts(p, mid)[1] <= goal
            except Refused:
                fits = False
            low, high = (mid, high) if fits else (low, mid - 1)
        n = low
        if n > last:
            sizes, total = _given(p, n), counts(p, n)[1]
            for _ in range(4):                  # a busy Mac may put a whole point on an efficiency core: try it again
                s = _with_rates(_summary(_execute(tmp, "kernel", ["time", n, 7, 120, "-", *sizes], 25), n, kind), p, n)
                if s["pcore"]:
                    break
            points.append({k: s[k] for k in ("n", "bytes", "cycles", "ns", "ipc", "pcore", "spread", "share") if k in s}
                          | {"bytes_per_cycle": total / s["cycles"] if s["cycles"] else 0})
            last = n
        goal = int(goal * 2)
    return points


def agree(p, a, b):
    """Whether two targets computed the same thing (their outputs come from run())."""
    if a["n"] != b["n"]:
        return None
    return _compare(a["bytes"], b["bytes"], p, a["n"]) | {"n": a["n"]}
