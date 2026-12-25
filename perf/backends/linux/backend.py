"""Any Linux machine, whatever its processor: why a program is slow there, from a recording made on it. See docs/PERF_LINUX.md."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from backends import Ready, Request

from . import explain, linuxlog

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "linux_record.sh"
TITLE = "Any Linux machine, from a recording (untested on a real one)"
SUFFIXES = (".linuxlog",)
_DO = "copy perf/backends/linux/linux_record.sh to that machine, run `sh linux_record.sh PROGRAM ARGS` there, copy the .linuxlog back, then `python3 explorer.py why FILE.linuxlog`"
DEPTHS = [          # `linux` in `for`: every processor that runs Linux
    {"depth": 1, "for": ("linux",), "names": "", "state": "untested", "can": "time, waits, page faults and time without a core for any program; with perf also the hot functions and lines",
     "cannot": "why the core itself was slow, where it has no counters for that", "do": _DO, "next": "perf on that machine, allowed to count your own programs", "proof": ["perf/backends/linux/tests/test_linux.py::Script.test_without_perf", "perf/backends/linux/tests/test_linux.py::Reader.test_every_instruction_set_gets_an_answer"]},
    {"depth": 2, "for": ("topdown",), "names": "", "state": "untested", "can": "with perf's top-down counters: front end, wrong branches, memory or the core itself, for the whole program",
     "cannot": "a cause for each line, and nothing was checked on a real machine", "do": _DO, "next": "Record perf/backends/linux/planted/programs on that machine (programs.sh) and see whether each known cause is named",
     "proof": ["perf/backends/linux/tests/test_linux.py::Reader.test_planted_causes", "perf/backends/linux/tests/test_linux.py::Script.test_with_perf"]},
]
PROGRAMS = sys.platform.startswith("linux")         # on Linux itself the script is run here
ONCE = True
_NOTE = "The reader was tried on made-up recordings in perf's documented format. Nobody has recorded one on a real machine yet."
LANGUAGES = [
    {"name": "C, C++, Rust, Go, Fortran and other compiled languages", "state": "untested", "note": _NOTE + " Build with -g for source lines."},
    {"name": "Python, Ruby, JavaScript and Java", "state": "untested", "note": _NOTE + " The time and the waits are right for any program, but the hot functions are the interpreter's own. For lines of the program, give a recording of the language's own profiler to --on trace."},
]
HOW = f"This isn't Linux, so the recording is made on the other machine: copy {SCRIPT} there, run `sh linux_record.sh PROGRAM ARGS`, copy the .linuxlog back and ask why of that file."


def ready() -> Ready:
    """Reading a recording needs nothing."""
    return Ready(True)


def targets() -> list[dict]:
    return [{"id": "recorded", "name": "the Linux machine the recording was made on (x86, Arm, RISC-V, POWER, IBM Z or any other)", "source": "recorded"}]


def why(request: Request) -> dict:
    if request.function or request.inputs or request.threads:
        raise ValueError("A recording has already run, so it takes no function, inputs or threads.")
    if not request.command:
        return explain.record(linuxlog.load(request.path), request, request.path)
    if not PROGRAMS:
        raise RuntimeError(HOW)
    with tempfile.TemporaryDirectory(prefix="linuxlog-") as tmp:
        out = Path(tmp) / "run.linuxlog"
        code = subprocess.run(["sh", str(SCRIPT), "-o", str(out), "--", *request.command]).returncode
        if code:
            raise RuntimeError(f"The program, or the recording of it, ended with exit code {code}.")
        return explain.record(linuxlog.load(out), request, out)
