"""Raspberry Pi and microcontrollers: why a kernel is slow on a board, from a recording made on that board. See docs/EMBEDDED.md."""
from __future__ import annotations

from backends import Ready, Request

from . import explain, logs

TITLE = "Raspberry Pi and microcontrollers"
SUFFIXES = (".boardlog",)
ENERGY_NEEDS = "a meter on the board's supply while it ran, written into the recording as a line `energy JOULES SECONDS WHAT IT COVERS`; a Raspberry Pi 5 can read its own supply (vcgencmd pmic_read_adc)"
DEPTHS = [
    {"depth": 4, "names": r"raspberry|\bpi ?(3|4|5|400|500|zero)\b|\bpico\b|rp2040|rp2350|stm32f407|teensy|cortex-?m(0\+?|4|7|33)\b|cortex-?a(53|72|76)\b", "state": "untested",
     "can": "causes for a kernel from the board's own counters and samples", "cannot": "the reader was tried on made-up recordings only", "do": "embedded/record/pi_record.sh on a Pi, or embedded/record/cycles.h in a microcontroller's project, then `python3 explorer.py why FILE.boardlog`",
     "next": "One recording from a real board, of embedded/examples", "proof": ["perf/backends/embedded/tests/test_embedded.py::MadeUp.test_pi3_waits_for_memory", "perf/backends/embedded/tests/test_embedded.py::Header.test_builds_for_every_microcontroller"]},
]
_NOTE = "The readers were tried on made-up recordings only. Nobody has checked a cause on a board yet."
LANGUAGES = [
    {"name": "C and C++ on a Raspberry Pi", "state": "untested", "note": _NOTE + " Any program perf can run; build with -g for source lines."},
    {"name": "Rust and other compiled languages on a Raspberry Pi", "state": "untested", "note": _NOTE + " perf counts the machine code, whatever it was written in."},
    {"name": "C and C++ on a microcontroller", "state": "untested", "note": _NOTE + " It needs embedded/record/cycles.h in your project."},
    {"name": "MicroPython and CircuitPython", "state": "no", "note": "The samples would name the interpreter, not your line of Python."},
]
HOW = ("There is no board here, so nothing can be timed. Record on yours: embedded/record/pi_record.sh runs a program on a Raspberry Pi, and embedded/record/cycles.h goes into a "
       "microcontroller's project. Then ask why of the .boardlog file. To see the code and its modelled time without a board: python3 explorer.py embedded FILE --board pico.")


def ready() -> Ready:
    """Reading a recording needs nothing."""
    return Ready(True)


def targets() -> list[dict]:
    return [{"id": k, "name": b["name"], "source": "recorded"} for k, b in logs.boards().items()]


def why(request: Request) -> dict:
    if request.path.suffix.lower() not in SUFFIXES:
        raise RuntimeError(HOW)
    return explain.record(logs.load(request.path), request)
