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
