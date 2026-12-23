"""RTL: why a program is slow on a hardware design whose source is available, followed cycle by cycle in simulation. See docs/PERF_RTL.md."""
from __future__ import annotations

from backends import Ready, Request

TITLE = "RTL simulation"
SUFFIXES = (".tva",)            # a design that runs .c or .cpp files is named with --target, so ordinary C still goes to the CPU without asking


def ready() -> Ready:
    from . import build
    try:
        build.verilator()
    except build.Unavailable as err:
        return Ready(False, "Verilator isn't installed.", str(err).split(": ", 1)[-1])
    return Ready(True)


def targets() -> list[dict]:
    """Every design whose description is complete. Only designs with public source can be here: no NVIDIA or Apple chip is."""
    from . import design
    out = []
    for name in sorted(design.names(), key=lambda n: n != "tiny"):
        try:
            d = design.load(name)
        except design.Wrong:
            continue
        out += [{"id": t, "name": v["name"], "source": "simulated"} for t, v in d.get("TARGETS").items()]
    return out


def why(request: Request) -> dict:
    from . import explain
    return explain.why(request)


def prove(slow, fixed, case) -> dict:
    from . import explain
    return explain.prove(slow, fixed, case)
