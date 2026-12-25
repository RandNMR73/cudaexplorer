"""What a two-register design must take and use, worked out from the library's own tables without OpenSTA: a small reader, a straight line between the points of a table, and a sum.

    shift.sv: first <= a; second <= first; q = second        two sky130_fd_sc_hd__dfxtp_1, nothing else

The tests of Timing and Power hold the stages against this. Run it to see the numbers: python3 chip/stages/timing/tests/byhand.py"""
import re
from pathlib import Path

VOLTS = 1.8
WIRE_UM, PF_UM = 23.27, 1.36233e-4                                      # the library's length for one load; met2 of the platform's setRC.tcl
SHIFT = """module shift(input logic clk, input logic a, output logic q);
  logic first, second;
  always_ff @(posedge clk) first <= a;
  always_ff @(posedge clk) second <= first;
  assign q = second;
endmodule
"""


def library():
    from chipsuite import stages
    import importlib
    stages.find("layout")
    return Path(str(importlib.import_module("chip_stage_layout.process").Process("sky130hd").library.files[0])).read_text()


def block(text, start):
    """The text between the braces that open at or after `start`."""
    at = text.index("{", start)
    depth, i = 0, at
    while True:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if not depth:
            return text[at + 1:i]
        i += 1


class Cell:
    def __init__(self, text, name):
        self.text = block(text, re.search(rf'cell \("?{name}"?\)', text).end() - 1)

    def pin(self, name):
        return block(self.text, re.search(rf'\bpin \("{name}"\)', self.text).end())

    def cap(self, pin):
        return float(re.search(r"\n\s*capacitance : ([\d.]+)", self.pin(pin))[1])

    def leak(self):
        return float(re.search(r"cell_leakage_power : ([\d.]+)", self.text)[1])

    def look(self, pin, table, x, y=None, kind=None):
        """One table of a pin, read at (x, y) along straight lines, also past its ends."""
        text = self.pin(pin)
        if kind:
            text = next(b for b in (block(text, m.start()) for m in re.finditer(r"timing \(\)", text)) if kind in b)
        body = block(text, re.search(rf"\b{table} \(", text).end())
        numbers = lambda s: [float(n) for n in re.findall(r"-?[\d.]+(?:e-?\d+)?", s)]      # noqa: E731
        first = numbers(re.search(r'index_1\("([^"]*)"', body)[1])
        second = re.search(r'index_2\("([^"]*)"', body)
        values = numbers(re.search(r"values\((.*?)\);", body, re.S)[1].replace("\\", ""))
        if not second:
            return between(first, values, x)
        second = numbers(second[1])
        rows = [values[i * len(second):(i + 1) * len(second)] for i in range(len(first))]
        return between(first, [between(second, r, y) for r in rows], x)


def between(at, values, x):
    i = min(max(sum(a <= x for a in at) - 1, 0), len(at) - 2)
    return values[i] + (values[i + 1] - values[i]) * (x - at[i]) / (at[i + 1] - at[i])


def expected(text, out_load=0.0):
    """ns and pJ. The clock is ideal: its edge takes no time. `out_load` is what hangs on the port q, in pF."""
    ff = Cell(text, "sky130_fd_sc_hd__dfxtp_1")
    load = ff.cap("D") + WIRE_UM * PF_UM
    ways = {}
    for way in ("rise", "fall"):
        out = ff.look("Q", f"cell_{way}", 0.0, load)
        edge = ff.look("Q", f"{way}_transition", 0.0, load)
        setup = ff.look("D", f"{way}_constraint", 0.0, edge, "setup_rising")          # the clock's edge first, then the data's: the template vio_3_3_1
        ways[way] = {"clock to Q": out, "edge": edge, "setup": setup, "period": out + setup}
    clock = ff.look("CLK", "rise_power", 0.0) + ff.look("CLK", "fall_power", 0.0)
    inner = lambda pf: (ff.look("Q", "rise_power", 0.0, pf) + ff.look("Q", "fall_power", 0.0, pf)) / 2                 # noqa: E731
    at_d = (ff.look("D", "rise_power", ways["rise"]["edge"]) + ff.look("D", "fall_power", ways["fall"]["edge"])) / 2
    return {"load": load, "ways": ways, "period": max(w["period"] for w in ways.values()),
            "clock each cycle, one register": clock,
            "a change of first": inner(load) + load * VOLTS ** 2 / 2, "a change of second": inner(out_load) + out_load * VOLTS ** 2 / 2, "a change at D": at_d, "leakage nW, one register": ff.leak()}


if __name__ == "__main__":
    import json
    import sys
    sys.path[:0] = [str(Path(__file__).resolve().parents[3])]
    print(json.dumps(expected(library(), 0.01), indent=1))
