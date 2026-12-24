"""What the two close-up views share (cycles.py and memory.py): one function of a file, built as the explorer builds it, with its assembly kept.

A function that isn't called `kernel` is built as it is: a small `kernel` that calls it is added below the file, so line numbers hold.
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

import core


def language(name):
    return "c++" if str(name).endswith((".cc", ".cpp", ".cxx")) else "c"


def as_kernel(source, function="kernel"):
    """The source with a `kernel` the harness can call, which calls `function`. The function only gains a
    word that keeps the compiler from copying it into that caller."""
    if function == "kernel":
        return source
    code = core.blank_comments(source)
    m = re.search(r"^[ \t]*((?:[\w:]+[\s*]+)+)" + re.escape(function) + r"\s*\(([^)]*)\)\s*\{", code, re.M)
    if not m:
        raise core.Refused(f"There is no function {function} with a body in this file.")
    source = source[:m.start(1)] + "__attribute__((noinline)) " + source[m.start(1):]
    if re.search(r"\bkernel\b", code):
        source = re.sub(r"\bkernel\b", "kernel_of_the_file", source)
    params = [p.strip() for p in m.group(2).split(",") if p.strip() and p.strip() != "void"]
    names = [re.search(r"(\w+)\s*(\[\s*\])?$", p) for p in params]
    if not all(names):
        raise core.Refused(f"The harness can't read the parameters of {function}.")
    names = [x.group(1) for x in names]
    if "n" not in names:                                    # the size: the first whole number it takes
        i = next((i for i, p in enumerate(params) if re.fullmatch(r"(const\s+)?(size_t|int|long|unsigned|u?int(32|64)_t)\s+(const\s+)?\w+", p)), None)
        if i is None:
            raise core.Refused(f"{function} has no whole-number parameter to use as its size, so nothing says how long its buffers are.")
        params[i], names[i] = re.sub(r"\w+$", "n", params[i]), "n"
    kind = re.sub(r"\b(static|inline|extern|__inline|__inline__)\b", " ", m.group(1)).strip()
    call = f"{function}({', '.join(names)})"
    keep = f"static volatile {kind} kept_; kept_ = {call};" if kind != "void" else f"{call};"
    return f"{source.rstrip()}\nvoid kernel({', '.join(params)}) {{ {keep} }}\n"


def listing(source, function="kernel", compiler="clang", target="arm-native", flags="-O3", lang="c", syntax="intel"):
    """One build: its rows and loops as the page shows them, and the assembly they came from."""
    if len(source) > core.MAX_SOURCE:
        raise core.Refused("The source is over 200 KB.")
    cmd, tflags, tool, goal = core._base(compiler, target, lang)
    style = ["-masm=intel"] if goal["arch"] == "x86_64" and syntax == "intel" else []
    with tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
        file = "kernel.cpp" if lang == "c++" else "kernel.c"
        Path(tmp, file).write_text(source)
        code, _, err = core._call([*cmd, *tflags, *core.check_flags(flags), *style, "-g1", "-fno-exceptions", "-S", file, "-o", "kernel.s"], tmp, 30)
        if code is None:
            raise core.Refused("The compiler took over 30 seconds, so it was stopped.")
        if code != 0:
            bad = [p for p in core._problems(err) if p["level"] == "error"]
            raise core.Refused(f"Line {bad[0]['line']}: {bad[0]['text']}" if bad else (err.strip().splitlines() or ["The build failed."])[-1][:300])
        asm = Path(tmp, "kernel.s").read_text()
    got = core.parse_asm(asm, goal["arch"])
    mine = [f for f in got["functions"] if f["name"] == function or re.match(rf"_Z\d+{re.escape(function)}(?![a-z0-9_])|_Z{len(function)}{re.escape(function)}", f["name"])]
    if not mine:
        raise core.Refused(f"The build has no function {function}. The compiler may have put it inside its callers, which happens when it is static or inline.")
    return {**got, "asm": asm, "arch": goal["arch"], "function": mine[0], "target": target, "compiler": compiler,
            "command": " ".join([Path(tool["path"]).name, *tflags, *flags.split(), *style])}


def loops_of(built):
    """The loops of the function asked about, the busiest guess first."""
    f = built["function"]
    return [x for x in built["loops"] if f["start"] <= x["start"] and x["end"] < f["end"]]


def parts(where):
    """FILE:FUNCTION, or FILE alone for `kernel`. A path may hold colons of its own."""
    file, _, function = where.rpartition(":")
    return (file, function) if file and re.fullmatch(r"\w+", function) and not Path(where).exists() else (where, "kernel")


def _whole(body, name, default, low, high):
    v = body.get(name)
    if v is None:
        return default
    if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
        raise core.Refused(f"{name} must be a whole number from {low} to {high}.")
    return v


def _name(body, key):
    v = body.get(key)
    if v is not None and not (isinstance(v, str) and len(v) < 100):
        raise core.Refused(f"{key} must be a name.")
    return v or None


def api(build_args):
    """The page's calls by name, as server.py wants them."""
    import cycles
    import memory

    def settings(body):
        args = build_args(body)
        if args.pop("lang") == "python":
            raise core.Refused("Python has no loop of machine code of its own. Its Processor instructions are above the listing.")
        return build_args(body)

    def cycles_(body):
        args = settings(body)
        built = listing(**args, syntax="att" if body.get("syntax") == "att" else "intel")
        top = len(built["rows"])
        start, end = _whole(body, "start", 0, 0, top), _whole(body, "end", 0, 0, top)
        cpu = body.get("cpu") or cycles.OWN
        got = cycles.look(built, start, end, cpu, _whole(body, "first", 0, 0, 100000), _whole(body, "turns", 3, 1, 24), "att" if body.get("syntax") == "att" else "intel")
        if body.get("run"):
            got["check"] = cycles.compare(args, built, start, end, got)
        return got

    def memory_(body):
        return memory.trace(**settings(body), n=_whole(body, "n", None, 1, 999_999_999), start=_whole(body, "first", 0, 0, 10**12),
                            count=_whole(body, "count", 1000, 1, memory.WINDOW), warm=bool(body.get("warm")))

    def cache_(body):
        import caches
        return caches.look(_name(body, "chip"), _name(body, "start"), **settings(body), n=_whole(body, "n", None, 1, 999_999_999), warm=bool(body.get("warm")))

    def caches_(body):
        """The chips there are, and one of them; this Mac's when none is asked for."""
        import caches
        try:
            one, why = caches.chip(_name(body, "chip")), None
        except core.Refused as e:
            one, why = None, str(e)
        return {"chips": caches.chips(), "chip": one, "why": why}

    def pipe_(body):
        import pipe
        args = settings(body)
        built = listing(**args, syntax="att" if body.get("syntax") == "att" else "intel")
        start, end = _whole(body, "start", 0, 0, len(built["rows"])), _whole(body, "end", 0, 0, len(built["rows"]))
        got = pipe.look(built, start, end, _name(body, "chip"), _name(body, "core"), _whole(body, "first", 0, 0, 100000), _whole(body, "turns", 3, 1, 24), args, bool(body.get("real")), _whole(body, "wrong", None, 2, 10000))
        if body.get("run"):
            got["check"] = pipe.compare(args, built, start, end, got)
        return got

    def pipeline_(body):
        import pipe
        return pipe.whole_chip(_name(body, "chip"))
    return {"cycles": cycles_, "memory": memory_, "cache": cache_, "caches": caches_, "pipe": pipe_, "pipeline": pipeline_}
