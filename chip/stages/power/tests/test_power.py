"""Power: against two registers whose changes can be counted on one's fingers, priced by hand from the library's tables (chip/stages/timing/tests/byhand.py); the same design idle and busy; a block that
does nothing beside one that works; and the arithmetic on whole histories. About a minute. What needs OpenROAD or Verilator is skipped without them.

    python3 chip/stages/power/tests/test_power.py
"""
import importlib
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "chip/stages/timing/tests")]
import byhand  # noqa: E402
from test_timing import READY, Case  # noqa: E402
from chipsuite import Refused, stages, verilator  # noqa: E402

stages.find("power")
activity = importlib.import_module("chip_stage_power.activity")
SIM = READY and verilator.tool().path

# `a` turns over in every cycle, or never.
BENCH = """`timescale 1ns/1ps
module shift_tb;
  logic clk = 0, a = 0, q;
  shift dut(.*);
  always #5 clk = ~clk;
  initial begin
    repeat (1000) begin @(negedge clk); %s end
    $finish;
  end
endmodule
"""
# Two of the same block: one gets new numbers all the time, the other only zeros.
TWINS = """module acc(input logic clk, rst, input logic [15:0] d, output logic [15:0] sum);
  always_ff @(posedge clk)
    if (rst) sum <= 0;
    else     sum <= sum + d;
endmodule
module twins(input logic clk, rst, input logic [15:0] a, b, output logic [15:0] x, y);
  acc busy(.clk, .rst, .d(a), .sum(x));
  acc idle(.clk, .rst, .d(b), .sum(y));
endmodule
"""
TWINS_BENCH = """`timescale 1ns/1ps
module twins_tb;
  logic clk = 0, rst = 1; logic [15:0] a = 0, b = 0, x, y;
  twins dut(.*);
  always #5 clk = ~clk;
  initial begin
    repeat (3) @(negedge clk);
    rst = 0;
    repeat (400) begin @(negedge clk); a = 16'($urandom); end
    $finish;
  end
endmodule
"""


class Histories(unittest.TestCase):
    def test_against_going_cycle_by_cycle(self):
        r, n = random.Random(1), 777
        for _ in range(20):
            one, keep, flips = r.getrandbits(n), r.getrandbits(n), r.getrandbits(n)
            one &= ~keep
            now, want, up, level = 0, 0, 0, 0
            for t in range(n):
                now = 1 if one >> t & 1 else now if keep >> t & 1 else 0
                level ^= flips >> t & 1
                want |= now << t
                up |= level << t
            self.assertEqual(want, activity.held(one, keep, n))
            self.assertEqual(up, activity.running(flips, n))

    def test_columns(self):
        self.assertEqual([0b01, 0b10, 0b11, 0b00], activity.columns([0b0101, 0b0110], 4))

    def test_a_bit_of_an_array_is_found(self):
        self.assertEqual(("words[3]", 5, "words[3][5]"), activity.signal_of("words[3][5]"))
        self.assertEqual("a[17]", activity.in_a_row("a[2][1]", {"a": [4, 8]}))


@unittest.skipUnless(SIM, "needs OpenROAD, Yosys and Verilator")
class Real(Case):
    def shift(self, name, what):
        d = self.design(name, {"shift.sv": byhand.SHIFT, "shift_tb.sv": BENCH % what}, clock="clk")
        for stage in ("gates", "simulate"):
            self.go(d, stage)
        return d, self.go(d, "power", period_ns=2.0)

    def test_by_hand_busy_and_idle(self):
        """Written down before the first run, in pJ a cycle. Idle: two clock pins, 0.0814. Busy: also a change of `first` (0.0273) and `second` (0.0360) and one at each D (0.0024 each): 0.1495."""
        e = byhand.expected(byhand.library(), 0.01)
        idle = 2 * e["clock each cycle, one register"]
        busy = idle + e["a change of first"] + e["a change of second"] + 2 * e["a change at D"]
        self.assertAlmostEqual(0.0814, idle, places=4)
        self.assertAlmostEqual(0.1495, busy, places=4)
        for name, what, want in (("idle", "a = 0;", idle), ("busy", "a = ~a;", busy)):
            d, got = self.shift(name, what)
            data = got["data"]
            each = data["watts"] * data["period_ns"] * 1000             # W times ns is nJ
            self.assertAlmostEqual(want, each, delta=0.02 * want, msg=name)
            self.assertEqual((2, 2, 0), (data["coverage"]["registers"], data["coverage"]["found"], data["coverage"]["differ"]))
            clock = next(k["watts"] for k in data["kinds"] if k["id"] == "clock") * 2000
            self.assertAlmostEqual(idle, clock, delta=0.02 * idle)

    def test_the_block_that_works_uses_more(self):
        d = self.design("twins", {"twins.sv": TWINS, "twins_tb.sv": TWINS_BENCH}, clock="clk")
        for stage in ("gates", "simulate"):
            self.go(d, stage)
        got = self.go(d, "power", period_ns=5.0)
        rows = {r[0]: r[2] for r in next(t for t in got["tables"] if t["title"] == "By block")["rows"]}
        self.assertGreater(rows["busy"], 1.5 * rows["idle"])
        record = got["data"]["energy"]
        self.assertEqual("modelled", record["kind"])
        self.assertAlmostEqual(record["joules"], sum(p["joules"] for p in record["parts"]), delta=1e-6 * record["joules"])
        self.assertLessEqual(sum(x["joules"] for x in record["lines"]), record["joules"] * (1 + 1e-9))
        self.assertEqual("twins.sv", got["data"]["lines"][0]["file"])
        # the moments of the run add up to the whole
        w = got["data"]["windows"]
        self.assertAlmostEqual(got["data"]["watts"], sum(x["watts"] * (x["last"] - x["first"]) for x in w) / sum(x["last"] - x["first"] for x in w), delta=0.01 * got["data"]["watts"])

    def test_without_a_run_it_says_so(self):
        d = self.design("alone", {"shift.sv": byhand.SHIFT}, clock="clk")
        self.go(d, "gates")
        try:
            self.assertNotEqual("pass", self.go(d, "power", period_ns=2.0)["status"])
        except Refused as err:
            self.assertIn("Simulate", str(err))
        got = self.go(d, "power", period_ns=2.0, assume=0.1)
        self.assertEqual("unknown", got["status"])
        self.assertIn("assumed", got["answer"])
        self.assertIsNone(got["data"]["energy"]["joules"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
