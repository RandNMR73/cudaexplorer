"""This Mac's own GPU through Metal: why a compute kernel, or a program that uses Metal, is slow. See docs/PERF_METAL.md."""
from __future__ import annotations

import platform
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from backends import Ready, Request  # noqa: E402

TITLE = "Apple GPU (this Mac)"
SUFFIXES = (".metal",)
_TESTS = "perf/backends/metal/tests/test_metal.py::"
_CAN = "a kernel's causes by line, from experiments that change one thing at a time, and exact counts of how often each line ran"
DEPTHS = [          # perf/ADDING_HARDWARE.md, "How deep it goes"
    {"depth": 4, "names": r"\bm3 gpu\b", "state": "measured", "can": _CAN,
     "cannot": "the grade isn't passed: it named 9 of 12 held-out causes, and divergence, barriers and uneven work were each missed once. Metal gives a program no counter but the time, so these aren't the chip's own counters",
     "do": "python3 explorer.py why FILE.metal, on a Mac with Xcode", "next": "docs/PERF_METAL.md says what each miss was; a new grade needs new held-out kernels",
     "proof": [_TESTS + "Here.test_counts_are_exact", _TESTS + "Accounts.test_memory_and_what_no_evidence_explains"]},
    {"depth": 4, "names": r"\b(apple gpu|m\d( pro| max| ultra)? gpu|applegpu\w*|metal)\b", "state": "untested",
     "can": _CAN, "cannot": "it was tried on an M3 only, where it missed 3 of 12 causes. Metal gives a program no counter but the time, so these aren't the chip's own counters",
     "do": "python3 explorer.py why FILE.metal, on a Mac with Xcode", "next": "On that Mac, run perf/backends/metal/metal_facts.py --turn until it ends with 0, then python3 perf/check.py metal --grade",
     "proof": [_TESTS + "Here.test_counts_are_exact", _TESTS + "Accounts.test_memory_and_what_no_evidence_explains"]},
    {"depth": 1, "names": r"\bm3 gpu\b", "state": "measured",
     "can": "a whole program that uses Metal: when the GPU ran, copied, waited for work on its way, or had none", "cannot": "why a kernel inside is slow; and only MLX was tried, with four planted programs",
     "do": "python3 explorer.py why --on metal --run python3 train.py", "next": "Ask about one kernel's .metal file",
     "proof": [_TESTS + "Programs.test_every_moment_is_one_thing", _TESTS + "Programs.test_the_record_is_one"]},
    {"depth": 1, "names": r"\b(apple gpu|m\d( pro| max| ultra)? gpu|applegpu\w*|metal)\b", "state": "untested",
     "can": "a whole program that uses Metal: when the GPU ran, copied, waited for work on its way, or had none", "cannot": "why a kernel inside is slow; and only MLX was tried, on an M3",
     "do": "python3 explorer.py why --on metal --run python3 train.py", "next": "Ask about one kernel's .metal file",
     "proof": [_TESTS + "Programs.test_every_moment_is_one_thing", _TESTS + "Programs.test_the_record_is_one"]},
]
PROGRAMS = True
ONCE = True                 # with --once the program is started only one time
RUNS = 2
LANGUAGES = [
    {"name": "Metal (compute kernels)", "state": "proven", "note": "On an M3 it named 7 of 10 held-out causes. Divergence, barriers and uneven work were each missed once."},
    {"name": "MLX (Python)", "state": "proven", "note": "Both held-out programs were right and their fixes won as predicted. Why a kernel is slow inside isn't known."},
    {"name": "PyTorch (MPS)", "state": "untested", "note": "It isn't installed here, so nobody has tried it."},
    {"name": "Swift, Objective-C and anything else that uses Metal", "state": "untested", "note": "The program must not be signed with a hardened runtime, or macOS keeps the watching library out."},
]


def ready() -> Ready:
    if sys.platform != "darwin" or platform.machine() != "arm64":
        return Ready(False, "It measures the GPU of an Apple chip, so it needs a Mac with one.")
    import metal_run
    try:
        for tool in ("metal", "metallib", "clang"):
            metal_run.find(tool)
    except metal_run.Unavailable as err:
        return Ready(False, str(err), "Install Xcode from the App Store, open it once, then run: sudo xcode-select -s /Applications/Xcode.app")
    return Ready(True)


def targets() -> list[dict]:
    name = "Apple GPU"
    if sys.platform == "darwin" and platform.machine() == "arm64":
        import subprocess
        name = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], stdout=subprocess.PIPE, text=True).stdout.strip() + " GPU"
    return [{"id": "this", "name": name, "source": "measured"}]


def why(request: Request) -> dict:
    if request.command:
        import metal_program
        return metal_program.why(request)
    import metal_explain
    return metal_explain.why(request)


def prove(slow, fixed, case) -> dict:
    if case.get("run"):
        import metal_program
        return metal_program.prove(slow, fixed, case)
    import metal_explain
    return metal_explain.prove(slow, fixed, case)
