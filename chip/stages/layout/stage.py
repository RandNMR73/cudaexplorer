"""Layout: OpenROAD places the cells of the Gates stage and routes the wires between them. docs/CHIP_LAYOUT.md says how, what it leaves behind, and how far to trust it."""
from __future__ import annotations

import json

from chipsuite import Refused
from chipsuite.stages import program

from . import run as runs

routed = runs.routed                                                    # what other stages call: stages.find("layout").module.routed(job)

TITLE = "Layout"
ORDER = 70
TOOL = "OpenROAD"
SHOWS = "The floorplan, where each cell sits, the clock tree, the wires, and where they are crowded."
PROVES = "OpenROAD can place these cells and join them with wires in this area, and this is one way."
PROVES_NOT = "It is not a chip that could be made: the rules of the process are for Layout checks, times and power are estimates for one corner, and there are no pads around it."
OPTIONS = {
    "period_ns": {"default": 0.0, "about": "the clock's period to aim for, in ns. 0: chip.json's period_ns"},
    "utilisation": {"default": 45.0, "about": "how much of the area the cells may fill at first, in percent. Lower gives the wires more room"},
}


def tools():
    return [program("openroad", "https://github.com/The-OpenROAD-Project/OpenROAD", ("-version",))]


def run(job):
    d, o = job.design, job.options
    d.check()
    got, folder = job.earlier("gates")
    if not 1 <= o["utilisation"] <= 100:
        raise Refused("utilisation should be from 1 to 100 percent.")
    period = o["period_ns"] or d.period_ns
    if d.clock and not period:
        slow = max((p["ps"] for p in got["data"].get("paths", []) if "ps" in p), default=None)
        raise Refused("Which clock period is it to aim for? Give period_ns=, or period_ns in chip.json." + (f" Without wires the slowest path takes {slow / 1000:.2f} ns, and wires add to that." if slow else ""))
    if d.clock and not 0.001 <= period <= 1e6:
        raise Refused("period_ns should be over 0.001 ns, and not over a millisecond.")
    record = runs.lay_out(job, got, folder, d.clock, period, o["utilisation"])
    runs.finish(job, record)
    return {"status": "pass", "answer": f"Routed in {record['seconds']} s.", "outputs": [{"file": f, "about": runs.FILES[f]} for f in record["files"]], "data": {"run": record}}
