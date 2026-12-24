"""What the stages that use Verilator share: how a design is given to it, and its messages as data."""
from __future__ import annotations

import importlib
import re
import sys

from .folder import ROOT
from .stages import Tool, program

SAID = re.compile(r"%(Error|Warning)(?:-(\w+))?: (?:(.+?):(\d+):(?:(\d+):)? )?(.*)")


def tool() -> Tool:
    got = program("verilator", "brew install verilator, or apt install verilator (5.0 or later)")
    m = re.search(r"Verilator (\d+)", got.version)
    if got.path and (not m or int(m[1]) < 5):
        return Tool("verilator", None, got.version, "Verilator 5 or later: brew install verilator")
    return got


def rtl(name):
    """A module of the RTL views' backend, which builds and records simulations: build, waves, explain."""
    if str(ROOT / "perf") not in sys.path:
        sys.path.append(str(ROOT / "perf"))
    import backends
    backends.load("rtl")
    return importlib.import_module("perf_backend_rtl." + name)


def given(design, bench=False) -> tuple[list, list]:
    """(arguments, parameters that can't be passed): the design's files and settings, for its own top or for the testbench's. Verilator sets parameters of the top only,
    so with a testbench they reach the design when the testbench has parameters of the same names."""
    top, files = design.top, design.sources()
    has = None
    if bench:
        top, files = design.bench_top, [*files, *(design.path / f for f in design.bench_files)]
        has = {p for f in design.bench_files for m in design.modules[f] if m["name"] == top for p in m["params"]}
    lost = [k for k in design.parameters if has is not None and k not in has]
    text = lambda v: str(v) if isinstance(v, int) else f'"{v}"'         # noqa: E731
    return ["--top-module", top, *(f"-I{p}" for p in design.includes()), *(f"-D{k}={v}" for k, v in design.defines.items()),
            *(f"-G{k}={text(v)}" for k, v in design.parameters.items() if k not in lost), *map(str, design.path.rglob("*.vlt")), *map(str, files)], lost


def messages(said) -> list[dict]:
    """Every error and warning in what Verilator said. The advice that comes with one goes into `help`; its drawing of the line is left out, since the page has the line."""
    out = []
    for s in said.splitlines():
        m = SAID.match(s)
        if m:
            if m[6].startswith(("Exiting due to", "Command Failed")):
                continue
            out.append({"level": m[1].lower(), "code": m[2], "file": m[3], "line": int(m[4]) if m[4] else None, "column": int(m[5]) if m[5] else None, "text": m[6].strip()})
        elif out and (n := re.match(r"\s+(?:: )?\.\.\. (.*)", s)):
            said_more = re.sub(r"^note: ", "", n[1])
            if not said_more.startswith(("For warning description", "For error description", "Use \"/*", "See the manual")):
                out[-1]["more"] = "; ".join(filter(None, [out[-1].get("more"), said_more]))
    seen, kept = set(), []
    for m in out:                                                       # a module used twice says everything twice
        key = (m["file"], m["line"], m["column"], m["code"], m["text"])
        if key not in seen:
            seen.add(key)
            kept.append(m)
    return kept
