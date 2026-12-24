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
# 4,096 bits: Gates leaves it whole. Written in 200 cycles; then read at another address in each of 200 more.
STORE = """module store(input logic clk, we, input logic [7:0] at, input logic [15:0] d, output logic [15:0] q);
  logic [15:0] pad [256];
  always_ff @(posedge clk) begin
    if (we) pad[at] <= d;
    q <= pad[at];
  end
endmodule
"""
STORE_BENCH = """`timescale 1ns/1ps
module store_tb;
  logic clk = 0, we = 0; logic [7:0] at = 0; logic [15:0] d = 0, q;
  store dut(.*);
  always #5 clk = ~clk;
  initial begin
    repeat (2) @(negedge clk);
    we = 1;
    for (int i = 0; i < 200; i++) begin at = 8'(i); d = 16'(i * 77); @(negedge clk); end
    we = 0;
    for (int i = 0; i < 200; i++) begin at = 8'(i); @(negedge clk); end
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
        self.twins("sky130hd")

    def test_the_same_where_registers_give_out_the_opposite(self):
        """asap7's flip-flops have only an inverted output."""
        self.twins("asap7")

    def test_blocks_in_a_layout(self):
        """A layout has one piece, where `busy/_1_` is a whole name. OpenSTA must find those pins too: it says nothing of names it doesn't know, and guesses."""
        d = self.twins("sky130hd")
        self.go(d, "layout", period_ns=5.0)
        got = self.go(d, "power")
        self.assertEqual("routed", got["data"]["wires"], got["answer"])
        self.assertNotIn("didn't recognise", got["data"]["coverage"]["said"])
        self.assertEqual(0, got["data"]["coverage"]["differ"])

    def twins(self, process):
        d = self.design("twins", {"twins.sv": TWINS, "twins_tb.sv": TWINS_BENCH}, clock="clk", process=process)
        for stage in ("gates", "simulate"):
            self.go(d, stage)
        got = self.go(d, "power", period_ns=5.0)
        rows = {r[0]: r[2] for r in next(t for t in got["tables"] if t["title"] == "By block")["rows"]}
        self.assertGreater(rows["busy"], 1.5 * rows["idle"])
        seen = got["data"]["coverage"]
        self.assertEqual((32, 32, 0), (seen["registers"], seen["found"], seen["differ"]))
        record = got["data"]["energy"]
        self.assertEqual("modelled", record["kind"])
        self.assertAlmostEqual(record["joules"], sum(p["joules"] for p in record["parts"]), delta=1e-6 * record["joules"])
        self.assertLessEqual(sum(x["joules"] for x in record["lines"]), record["joules"] * (1 + 1e-9))
        self.assertEqual("twins.sv", got["data"]["lines"][0]["file"])
        # the moments of the run add up to the whole
        w = got["data"]["windows"]
        self.assertAlmostEqual(got["data"]["watts"], sum(x["watts"] * (x["last"] - x["first"]) for x in w) / sum(x["last"] - x["first"] for x in w), delta=0.01 * got["data"]["watts"])
        return d

    def test_a_memory_left_whole(self):
        """Its energy is not known, and says so. With a price for each use it is 200 writes, and one read for each change of address (199, 1 and 199), whatever OpenSTA says of the rest."""
        d = self.design("store", {"store.sv": STORE, "store_tb.sv": STORE_BENCH}, clock="clk", period_ns=5)
        for stage in ("gates", "simulate"):
            self.go(d, stage)
        timing = self.go(d, "timing")
        self.assertEqual("unknown", timing["status"])
        self.assertIn("memory", timing["answer"])
        got = self.go(d, "power")
        self.assertEqual(0, got["data"]["coverage"]["differ"], got["data"]["coverage"]["said"])
        self.assertEqual(1.0, got["data"]["coverage"]["known"] / got["data"]["coverage"]["wires"])
        row = next(t for t in got["tables"] if t["title"].startswith("Memories left whole"))["rows"][0]
        self.assertEqual([399, 200, "not known"], row[2:])
        self.assertIn("Not counted: the memory pad, whose energy isn't known.", got["answer"])
        self.assertIn("isn't in these numbers", " ".join(got["caveats"]))
        self.assertTrue(any("Not in it: the memories" in n for n in got["data"]["energy"]["notes"]))
        (d.path / "chip.json").write_text('{"clock": "clk", "period_ns": 5, "stages": {"power": {"macros": {"pad": {"read_pJ": 10, "write_pJ": 12, "from": "made up for a test"}}}}}')
        from chipsuite import folder
        d = folder.Folder(d.path)
        for stage in ("gates", "simulate"):
            self.go(d, stage)
        got = self.go(d, "power")
        row = next(t for t in got["tables"] if t["title"].startswith("Memories left whole"))["rows"][0]
        want = (399 * 10 + 200 * 12) / (got["data"]["cycles"] * 5) * 1000             # pJ over ns is mW
        self.assertAlmostEqual(want, row[4], delta=0.001 * want)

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
