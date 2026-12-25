"""CPU: why a C or C++ function or program is slow on this Mac. See docs/PERF_CPU.md."""
from __future__ import annotations

import platform
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from backends import Ready, Request  # noqa: E402

TITLE = "CPU (this Mac)"
SUFFIXES = (".c", ".cc", ".cpp", ".cxx")
FLAGS = True                        # takes request.options["flags"], the compiler's
_NEXT = "Nothing deeper is written. For a chip's own numbers, measure it with chips/measure_mac.py on that Mac."
DEPTHS = [          # perf/ADDING_HARDWARE.md, "How deep it goes"
    {"depth": 4, "names": r"(?<!cortex[- ])\bm3\b(?! (gpu|pro|max|ultra))", "state": "measured", "can": "causes for each line of C and C++ from its own counters; whole programs in any language, with every wait",
     "cannot": "the last grade wasn't passed (docs/PERF_CPU.md), so a cause can be wrong", "do": "`python3 explorer.py why FILE:FUNCTION`, on that Mac", "next": _NEXT,
     "proof": ["perf/backends/cpu/tests/test_cpu.py::Causes.test_waiting_without_evidence_stays_unexplained", "perf/backends/cpu/tests/test_cpu.py::Whole.test_a_program"]},
    {"depth": 4, "names": r"(?<!cortex[- ])\bm([1245]|3 (pro|max|ultra))( pro| max| ultra)?\b(?! gpu)|apple silicon|macbook|imac|mac (mini|studio|pro)", "state": "untested", "can": "the same as on an M3, with counters macOS names for that chip",
     "cannot": "what each miss costs was measured on an M3 only, so the split of the time is less sure", "do": "`python3 explorer.py why FILE:FUNCTION`, on that Mac, if its chip is Apple's", "next": "Run cpu's planted programs there: `python3 perf/check.py cpu --grade`",
     "proof": ["perf/backends/cpu/tests/test_cpu.py::Causes.test_a_count_buys_only_what_it_costs"]},
]


def ready() -> Ready:
    if sys.platform != "darwin" or platform.machine() != "arm64":
        return Ready(False, "It reads Apple silicon's counters, so it needs a Mac with an Apple chip.")
    import collect
    try:
        collect.xcode()
        collect.events()
    except collect.Unavailable as err:
        return Ready(False, str(err), "Install Xcode from the App Store, open it once, then run: sudo xcode-select -s /Applications/Xcode.app")
    return Ready(True)


def targets() -> list[dict]:
    if platform.machine() != "arm64" or sys.platform != "darwin":
        return [{"id": "apple", "name": "Apple silicon", "source": "measured"}]
    import costs
    return [{"id": "this", "name": costs.chip()["name"], "source": "measured"}]


def why(request: Request) -> dict:
    import explain
    return explain.why(request)


def prove(slow, fixed, case) -> dict:
    import explain
    return explain.prove(slow, fixed, case)
