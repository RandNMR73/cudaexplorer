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
PROGRAMS = True
ONCE = True                 # with --once the program is started only one time
RUNS = 2
LANGUAGES = [
    {"name": "Metal (compute kernels)", "state": "untested", "note": "The grade hasn't been run yet."},
    {"name": "MLX (Python)", "state": "untested", "note": "The grade hasn't been run yet."},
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
