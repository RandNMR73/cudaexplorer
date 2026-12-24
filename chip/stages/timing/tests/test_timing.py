"""Timing: against a path worked out by hand from the library's tables (byhand.py), a design with a slow line planted in it, and designs whose clock is missing or in doubt.
About a minute. What needs OpenROAD is skipped without it.

    python3 chip/stages/timing/tests/test_timing.py
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(ROOT / "chip"), str(ROOT / "cpu"), str(HERE)]
import byhand  # noqa: E402
from chipsuite import folder, stages  # noqa: E402

READY = not any(t.missing for t in (*stages.find("timing").tools(), *stages.find("gates").tools())) if hasattr(stages.Tool, "missing") else \
    all(t.path for t in (*stages.find("timing").tools(), *stages.find("gates").tools()))

# Four registers. Three take a cycle easily; `slow` multiplies and adds: line 13 is the one to name.
SLOW = """module slow_one(
  input  logic        clk,
  input  logic [7:0]  a, b,
  output logic [15:0] out,
  output logic [7:0]  easy
);
  logic [7:0] x, y;
  logic [15:0] slow;
  always_ff @(posedge clk) x <= a;
  always_ff @(posedge clk) y <= b;
  always_ff @(posedge clk) easy <= x ^ y;
  // the planted one
  always_ff @(posedge clk) slow <= x * y + 16'(x);
  assign out = slow;
endmodule
"""
NO_CLOCK = "module sum(input logic [7:0] a, b, output logic [7:0] s);\n  assign s = a + b;\nendmodule\n"
TWO_CLOCKS = """module two(input logic clk, input logic other, input logic d, output logic q, output logic r);
  logic p;
  always_ff @(posedge clk) p <= d;
  always_ff @(posedge clk) q <= p;
  always_ff @(posedge other) r <= d;
endmodule
"""
# Two of the same block inside another, so that a cell's name has a way to it.
NESTED = """module add(input logic clk, input logic [7:0] d, output logic [7:0] sum);
  always_ff @(posedge clk) sum <= sum + d;
endmodule
module pair(input logic clk, input logic [7:0] a, output logic [7:0] x, y);
  add first(.clk, .d(a), .sum(x));
  add second(.clk, .d(x), .sum(y));
endmodule
"""


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="timing-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"KERNEL_EXPLORER_HOME": str(self.tmp / "home")})
        env.start()
        self.addCleanup(env.stop)

    def design(self, name, files, **settings):
        at = self.tmp / name
        at.mkdir()
        for f, text in files.items():
            (at / f).write_text(text)
        (at / "chip.json").write_text(json.dumps(settings))
        return folder.Folder(at)

    def go(self, design, stage, **options):
        return stages.run(stage, design, options)

    def number(self, result, name):
        return next(n["value"] for n in result["numbers"] if n["name"] == name)

    def codes(self, result):
        return {m.get("code") for m in result["messages"]}


class Reading(unittest.TestCase):
    def test_a_written_netlist_is_read(self):
        import importlib
        netlist = importlib.import_module("chip_stage_timing.netlist")
        flat = netlist.from_verilog("module t (a, q);\n input [1:0] a;\n output q;\n wire n1;\n INV \\u/x[0] (.A(a[1]), .Y(n1));\n AND _2_ (.A(n1), .B(a[0]), .X(q));\nendmodule\n", "t")
        self.assertEqual(["u/x[0]", "_2_"], list(flat.cells))
        kind, pins = flat.cells["_2_"]
        self.assertEqual("AND", kind)
        self.assertEqual(flat.cells["u/x[0]"][1]["Y"], pins["A"])
        self.assertEqual(flat.ports["a"][1][0], pins["B"][0])
        self.assertEqual(flat.ports["q"][1], pins["X"])


@unittest.skipUnless(READY, "needs OpenROAD and Yosys")
class Real(Case):
    def test_by_hand(self):
        """0.4008 ns: 0.2836 from the clock to the first register's output, 0.1172 for the second to have it in time. (The number written down before the first run was 0.3764. The setup table had
        been read with its axes the wrong way round, which the library's template vio_3_3_1 shows. The first part was right.)"""
        d = self.design("shift", {"shift.sv": byhand.SHIFT}, clock="clk")
        self.go(d, "gates")
        got = self.go(d, "timing", period_ns=1.0)
        want = byhand.expected(byhand.library())
        self.assertAlmostEqual(0.4008, want["period"], places=4)
        self.assertAlmostEqual(1.0 - want["period"], self.number(got, "Setup slack, the worst"), delta=0.002)
        self.assertAlmostEqual(want["period"], self.number(got, "… its period"), delta=0.002)

    def test_with_the_wires_of_a_layout(self):
        """The same two registers, placed and routed: real wires, a clock's tree, and each answer says so. The guess goes on being there for the asking."""
        if any(not t.path for t in stages.find("layout").tools()):
            self.skipTest("Needs Layout's tools.")
        d = self.design("shift", {"shift.sv": byhand.SHIFT}, clock="clk")
        self.go(d, "gates")
        before = self.go(d, "timing", period_ns=2.0)
        self.assertIn("before any layout", before["answer"])
        self.assertIsNone(before["data"]["tree"])
        self.go(d, "layout", period_ns=2.0)
        got = self.go(d, "timing")
        self.assertIn("extracted from the routed layout", got["answer"])
        self.assertEqual(2, got["data"]["tree"]["registers"])
        self.assertGreater(got["data"]["tree"]["first"], 0.05)
        self.assertLess(self.number(got, "Clock skew"), 0.05)
        self.assertEqual({"shift.sv:3"}, {p["from"]["group"] for p in got["data"]["paths"]["max"] if not p["from"]["port"] and not p["to"]["port"]})
        self.assertIn("before any layout", self.go(d, "timing", wires="guessed", period_ns=2.0)["answer"])

    def test_the_slow_line_is_named(self):
        d = self.design("slow", {"slow_one.sv": SLOW}, clock="clk")
        self.go(d, "gates")
        free = self.go(d, "timing")
        self.assertEqual("unknown", free["status"])
        self.assertIn("NOPERIOD", self.codes(free))
        self.assertIn("slow_one.sv:13", free["answer"])
        fastest = self.number(free, "… its period")
        got = self.go(d, "timing", period_ns=round(fastest * 0.8, 3))
        self.assertEqual("fail", got["status"])
        self.assertEqual({13}, {m["line"] for m in got["messages"] if m.get("code") == "SETUP"})
        path = json.loads((stages.place(d, "timing") / "timing.json").read_text())["paths"]["max"]
        path = next(p for p in path if not p["to"]["port"] and not p["from"]["port"])
        self.assertAlmostEqual(path["arrives_ns"] - path["launch_ns"], sum(x["cell_ns"] + x["wire_ns"] for x in path["steps"]) + path["last_wire_ns"], places=3)
        self.assertTrue(all(x["cell_ns"] >= 0 and x["wire_ns"] >= 0 for x in path["steps"]))
        slow = self.go(d, "timing", period_ns=round(fastest * 1.5, 3))
        self.assertNotIn("SETUP", self.codes(slow))

    def test_many_registers_dont_slow_the_clock_before_its_tree_is_built(self):
        d = self.design("wide", {"wide.sv": "module wide(input logic clk, input logic [399:0] d, output logic [399:0] q);\n  logic [399:0] p;\n  always_ff @(posedge clk) p <= d;\n"
                                 "  always_ff @(posedge clk) q <= p;\nendmodule\n"}, clock="clk")
        self.go(d, "gates")
        got = self.go(d, "timing")
        self.assertNotIn("pulse", got["answer"])
        self.assertLess(self.number(got, "… its period"), 0.8)

    def test_the_shortest_period_is_the_shortest(self):
        """A little longer passes and a little shorter fails. Also where a value is taken at the clock's other edge and has half a cycle: the period is then twice what the path needs."""
        for name, edge in (("whole", "posedge"), ("half", "negedge")):
            with self.subTest(name):
                text = f"""module {name}(input logic clk, input logic [7:0] x, output logic [7:0] out);
  logic [7:0] first;
  always_ff @(posedge clk) first <= x;
  always_ff @({edge} clk) out <= first * first + 8'd3;
endmodule
"""
                d = self.design(name, {f"{name}.sv": text}, clock="clk")
                self.go(d, "gates")
                data = self.go(d, "timing")["data"]
                found, path = data["fastest"], data["paths"]["max"][0]
                self.assertEqual(name == "half", path["half"])
                self.assertAlmostEqual(found, path["needs"], delta=0.001)
                self.assertEqual("pass", self.go(d, "timing", period_ns=round(found * 1.02, 3))["status"])
                self.assertEqual("fail", self.go(d, "timing", period_ns=round(found * 0.98, 3))["status"])

    def test_without_a_clock_nothing_passes(self):
        d = self.design("sum", {"sum.sv": NO_CLOCK})
        self.go(d, "gates")
        got = self.go(d, "timing")
        self.assertEqual("unknown", got["status"])
        self.assertNotIn("MHz", got["answer"])

    def test_a_register_no_clock_reaches(self):
        d = self.design("two", {"two.sv": TWO_CLOCKS}, clock="clk")
        self.go(d, "gates")
        got = self.go(d, "timing", period_ns=5.0)
        self.assertNotEqual("pass", got["status"])
        self.assertIn("two.sv", " ".join(m.get("file") or "" for m in got["messages"]))

    def test_blocks_inside_blocks(self):
        d = self.design("pair", {"pair.sv": NESTED}, clock="clk")
        self.go(d, "gates")
        got = self.go(d, "timing", period_ns=5.0)
        full = json.loads((stages.place(d, "timing") / "timing.json").read_text())
        ends = {p["to"]["block"] for p in full["paths"]["max"]}
        self.assertTrue({"first", "second"} <= ends, ends)
        self.assertIn("pair.sv:2", got["answer"] + str(got["tables"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
