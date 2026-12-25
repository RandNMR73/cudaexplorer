"""A processor nobody here has, from a compiler that knows it: LLVM's model of its core, and an emulator's count of what ran. Never a time. See docs/PERF_MODEL.md.

It calls cpu/across.py and cpu/core.py, which build, model and emulate for the CPU explorer; the chips come from cpu/processors."""
from __future__ import annotations

import sys
from pathlib import Path

from backends import Ready, Request

CPU = Path(__file__).resolve().parents[3] / "cpu"
TITLE = "Processors with only a compiler: modelled and counted, not timed"
SUFFIXES = ()                                       # C goes to the processor that is here
ASKED = (".c", ".cc", ".cpp", ".cxx")               # and to this with --on model --target CHIP
def DEPTHS():
    """The chips cpu/processors holds, by their names there."""
    import re
    chips = engine().catalog.CHIPS
    shown = {t["id"] for t in targets()}
    words = sorted({w.strip().lower() for k, c in chips.items() if k in shown for w in (k, c["name"], c["name"].partition(" ")[2] if c["name"].startswith(c["maker"]) else "", c["cpu"], *(c.get("sold_as") or "").split(",")) if w.strip()}, key=len, reverse=True)
    return [{"depth": 3, "names": r"\b(" + "|".join(re.escape(w) for w in words) + r")(?![\w.])", "state": "simulated", "can": "the modelled cycles of a loop of C or C++ and what holds it up in the model, and the exact count of instructions in an emulator",
             "cannot": "any time, and anything about memory: every load is taken to hit the first cache", "do": "`python3 explorer.py why FILE:FUNCTION --on model --target ID`", "next": "A recording from the machine itself: --on linux",
             "proof": ["perf/backends/model/tests/test_model.py::Model.test_planted_causes_on_every_instruction_set"]}]
_NOTE = "LLVM's model was never checked against one of these chips here, so its cycles are a guess at the core alone, with every load in the first cache."
LANGUAGES = [{"name": "C", "state": "untested", "note": _NOTE}, {"name": "C++", "state": "untested", "note": _NOTE},
             {"name": "Rust and other languages", "state": "no", "note": "This builds C and C++ only. Any other compiler's code can still be recorded on the machine itself: --on linux."}]


def engine():
    """cpu/across.py. Its folder goes last on the path: it has a cli.py too."""
    if str(CPU) not in sys.path:
        sys.path.append(str(CPU))
    import across
    return across


def ready() -> Ready:
    across = engine()
    if not (across.core.LLVM / "clang").exists() or not (across.core.LLVM / "llvm-mca").exists():
        return Ready(False, "It needs Homebrew's LLVM, for its compilers and models.", "brew install llvm")
    return Ready(True)


def targets() -> list[dict]:
    """Every chip in cpu/processors that LLVM has a timing table for, with whose table it is when it isn't the chip's own."""
    goals = engine().core.TARGETS
    return [{"id": k, "name": t["label"] + (", with its own table" if t["own"] else f", with {t['table']}'s table"), "source": "modelled"} for k, t in goals.items() if t.get("chip") and t.get("table")]


def why(request: Request) -> dict:
    from . import explain
    return explain.why(request, engine())
