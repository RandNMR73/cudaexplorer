"""CPU: where a whole program's time goes on this Mac, whatever it is written in. See docs/PERF_WHOLE.md."""
from __future__ import annotations

import platform
import sys
from pathlib import Path

from backends import Ready, Request

TITLE = "CPU (this Mac)"
SUFFIXES = ()                       # no single files: they are for perf/backends/cpu
PROGRAMS = True
DEFAULT = True                      # any program of this computer can run here, so `why --run` takes this one when no hardware is named
RUNS = 2
WINDOW = True                       # can record seconds A to B of a run, with --window
ATTACH = True                       # can look at a program that is running already, with --pid
ONCE = True                         # with --once; twice without it, or three times when a recording fails
OWN_ENERGY = True                   # macOS counts the energy of the processor cores for each process
PROGRAM_TARGETS = [{"id": "recorded", "name": "this Mac, for --run: adds the kernel's own recording of every thread and page fault. Slower, and one at a time", "source": "measured"}]


def ready() -> Ready:
    if sys.platform != "darwin" or platform.machine() != "arm64":
        return Ready(False, "Whole programs can be explained on a Mac with an Apple chip.")
    if not Path("/usr/bin/clang").exists():
        return Ready(False, "It builds a small library with clang.", "xcode-select --install")
    return Ready(True)


def targets() -> list[dict]:
    return [{"id": "this", "name": "this Mac", "source": "measured"}, *PROGRAM_TARGETS]


def why(request: Request) -> dict:
    if not request.command:
        raise ValueError("Only whole programs can be explained on this processor yet: python3 explorer.py why --on cpu --run COMMAND")
    from whole import explain
    if request.options.get("attach"):
        from whole import attach
        return attach.why(request)
    return explain.why(request)
