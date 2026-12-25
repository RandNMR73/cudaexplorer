"""The energy model of the processor: the fit, the loops it is tested on, and how a total is shared out. No energy is measured here but in the last class."""
import json
import random
import sys
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2])]
import energy  # noqa: E402
import joules  # noqa: E402
import record  # noqa: E402
import spend  # noqa: E402

APPLE = sys.platform == "darwin" and Path("/usr/bin/clang").exists()


def made(mix, price, clock=3e9, scale=1.0, n=6):
    """Rows as joules.rows gives them, for loops that cost exactly what `price` says, give or take 1%."""
    out = []
    rand = random.Random(4)
    for name, x in mix.items():
        cyc = x["cycle"]
        for _ in range(n):
            nj = sum(v * price[k] for k, v in x.items()) * 0.3 * scale
            out.append({"name": name, "ins": 1.0, "cycles": cyc, "nj": nj * rand.uniform(0.99, 1.01), "ref": 0.3 * scale, "hz": clock})
    return out


class FitTest(unittest.TestCase):
    PRICE = {"cycle": 0.5, "inst": 0.05, "int": 0.2, "load": 0.4, "fp": 0.6}

    def test_known_prices_come_back(self):
        rand = random.Random(1)
        mix = {f"e_{i}": {"cycle": rand.uniform(0.1, 2), "inst": 1.0, **{k: rand.random() for k in ("int", "load", "fp")}} for i in range(14)}
        mix.update({f"x_{i}": {"cycle": rand.uniform(0.1, 2), "inst": 1.0, **{k: rand.random() for k in ("int", "load", "fp")}} for i in range(4)})
        got = joules.fit(made(mix, self.PRICE), {k: Counter({a: b for a, b in v.items() if a != "cycle"}) for k, v in mix.items()})
        for k in ("cycle", "int", "load", "fp"):
            self.assertAlmostEqual(got["price"][k], self.PRICE[k], delta=0.06, msg=k)
        self.assertLess(got["error"]["held"], 0.02)
        self.assertEqual((got["fitted_on"], got["tested_on"]), (14, 4))

    def test_the_test_loops_change_no_price(self):
        mix = {f"e_{i}": {"cycle": 0.2 + i / 5, "inst": 1.0, "int": (i % 3) / 3} for i in range(8)}
        mix["x_odd"] = {"cycle": 1.0, "inst": 1.0, "int": 1.0}
        rows, bare = made(mix, self.PRICE), {k: Counter({a: b for a, b in v.items() if a != "cycle"}) for k, v in mix.items()}
        with_it = joules.fit([{**r, "nj": r["nj"] * (2 if r["name"] == "x_odd" else 1)} for r in rows], bare)
        self.assertEqual(with_it["price"], joules.fit([r for r in rows if r["name"] != "x_odd"], bare)["price"])
        self.assertAlmostEqual(with_it["error"]["held"], 0.5, delta=0.05)

    def test_between_two_clocks(self):
        p = {"clock": [[2.8, 0.30, 9], [3.2, 0.34, 9]], "ref": 0.32, "hz": 3e9}
        self.assertAlmostEqual(joules.yardstick(p, 3.0e9), 0.32)
        self.assertEqual((joules.yardstick(p, 1e9), joules.yardstick(p, 9e9)), (0.30, 0.34))


def sitting(yard=1.0, clocks=(3.0,), odd=1.0, seed=1):
    """A sitting's raw lines. Work costs in proportion to the clock; `yard` is what the yardstick reads of what it should, `odd` what the x_ loops do at the first clock."""
    rand, out = random.Random(seed), []
    names = [f"e_{i}" for i in range(6)] + [f"x_{i}" for i in range(5)]
    for ghz in clocks:
        def line(name, each):
            ins, cyc = 3 * 10 ** 7, 2 * 10 ** 7
            nj = ins * each * ghz / 3 * rand.uniform(0.99, 1.01)
            return f"P {name} 1 1000 {ins} {cyc} 0 0 {nj:.0f} 0 {cyc / ghz / joules.TICK:.0f} 0"
        for _ in range(4):
            for i, n in enumerate(names):
                out += [line("ref", 0.3 * yard), line(n, 0.2 + i / 20 * (odd if n[0] == "x" and ghz == clocks[0] else 1)), line("ref", 0.3 * yard)]
    return "\n".join(out) + "\n"


class SittingTest(unittest.TestCase):
    """What happened on 25 December 2026: another compiler's version of the yardstick read a quarter low, and nothing in its own sitting showed it."""

    def test_sittings_that_agree(self):
        self.assertLess(joules.agree([joules.units(sitting(seed=i)) for i in range(3)]), 0.02)
        self.assertIsNone(joules.agree([joules.units(sitting())]))

    def test_a_yardstick_that_reads_a_quarter_low_is_refused(self):
        good, low = [joules.units(sitting(seed=i)) for i in range(2)], joules.units(sitting(0.75, seed=5))
        for each, known in (([*good, low], None), ([good[0], low], None), ([low], good[0])):
            with self.assertRaisesRegex(joules.Refused, "yardstick"):
                joules.agree(each, known)

    def test_the_command_refuses_it_and_keeps_nothing(self):
        import contextlib
        import io
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            files = [Path(d, f"{i}.txt") for i in range(3)]
            for i, f in enumerate(files):
                f.write_text(sitting(0.75 if i == 2 else 1.0, seed=i))
            said = io.StringIO()
            with mock.patch.object(joules.collect, "CACHE", Path(d, "kept", "x")), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
                self.assertEqual(joules.main(["--fit", *map(str, files), "--keep"]), 1)
            self.assertFalse(Path(d, "kept").exists())
            self.assertIn("1.33x", said.getvalue())

    def test_one_sitting_alone_makes_the_error_wider(self):
        self.assertGreater(joules.off({"error": {"held": 0.05, "between": None}}), joules.off({"error": {"held": 0.05, "between": 0.02}}))
        self.assertGreaterEqual(joules.off({"error": {"held": 0.0}}), joules.APART)

    def test_the_clocks_curve_and_its_error(self):
        clock, apart = joules.by_clock([sitting(clocks=(2.0, 3.0), seed=i) for i in range(2)])
        self.assertAlmostEqual(clock[0][1] / clock[1][1], 2 / 3, delta=0.02)
        self.assertLess(apart, 0.03)
        self.assertGreater(joules.by_clock([sitting(clocks=(2.0, 3.0), odd=2)])[1], 0.1)

    def test_a_cost_at_one_clock_is_no_surer_than_the_curve(self):
        p = {"clock": [[2.0, 0.2, 9], [3.0, 0.3, 9]], "hz": 3e9, "ref": 0.3, "error": {"clock": 0.15}}
        with mock.patch.object(joules, "prices", lambda: p):
            got = spend.steady({"each": [(1.0, 2e9), (1.01, 2e9)]})
            self.assertLessEqual(got["low"], 1.5 * 0.85)
            self.assertGreaterEqual(got["high"], 1.515 * 1.15)
            p["error"]["clock"] = None
            self.assertIsNone(spend.steady({"each": [(1.0, 2e9)]}))


class CountTest(unittest.TestCase):
    def line(self, calls, nj, fast=10 ** 6, slow=0):
        return f"@perf joules {calls} {fast} {fast * 2} 20000 0 {nj} {slow} {slow} 0 0 {slow // 10}"

    def test_a_call(self):
        got = spend.per_call("\n".join([self.line(10, 1000), self.line(10, 1100), self.line(20, 2100), self.line(10, 9, fast=10, slow=10 ** 6), "@perf sample 1 2"]))
        self.assertAlmostEqual(got["joules"], 105e-9)
        self.assertAlmostEqual(got["low"] * 1e9, 100)
        self.assertAlmostEqual(got["high"] * 1e9, 110)
        self.assertIsNone(spend.per_call(self.line(10, 1000)))                  # one reading says nothing of the noise
        self.assertIsNone(spend.per_call("\n".join([self.line(10, 0)] * 5)))      # macOS counted none


class ShareTest(unittest.TestCase):
    """Two loops of equal instructions: one adds, the other waits for memory."""

    def setUp(self):
        self.p = {"price": {"cycle": 0.5, "inst": 0.05, "int": 0.2, "guess": 15.0, "memory": 2.0, "wait": 0.4}, "clock": [[3.0, 0.3, 9]], "ref": 0.3, "hz": 3e9, "tested_on": 7, "error": {"held": 0.1, "held_most": 0.2}}
        ops = {10: SimpleNamespace(addr=10, kind="int"), 20: SimpleNamespace(addr=20, kind="int")}
        self.prog = SimpleNamespace(analyse=lambda r: r, lines=SimpleNamespace(find=lambda a: ("a.c", a // 10)))

        def group(addr, cycles, split, far=0.0):
            region = SimpleNamespace(ops=[ops[addr]], core=1.0, lanes=1, parts={})
            return SimpleNamespace(counts={"FIXED_INSTRUCTIONS": 1000, "FIXED_CYCLES": 1000 * cycles, "BRANCH_MISPRED_NONSPEC": 0}, regions={0: (region, 100)}, split=split, evidence={"_far": far, "_l2": 0.0}, cycles=1000 * cycles, unchecked=0.0)
        self.groups = {("f", 0, 1): group(10, 0.5, {"compute": 1.0}), ("f", 1, 2): group(20, 5.0, {"memory": 0.9}, 0.05)}
        self.seen = {("f", 0, 1): Counter({("a.c", 1): 50}), ("f", 1, 2): Counter({("a.c", 2): 500})}

    def share(self, total, groups=None, seen=None):
        with mock.patch.object(joules, "prices", lambda: self.p), mock.patch.object(joules, "kinds", lambda o: Counter({"inst": 1, "int": 1})), mock.patch.object(joules, "chained", lambda o, r: False):
            return spend.share(total, 3e9, 5500, groups or self.groups, self.prog, seen or self.seen, "a.c")

    def said(self):
        """What the prices come to: (0.25 + 0.5*0.5) for the first and (0.25 + 5*0.5 + 5*0.9*0.4 + 0.05*2) for the second, 1000 instructions each."""
        return (0.5 * 1000 + 4.65 * 1000) * 0.3e-9

    def test_it_adds_up_and_the_dear_line_is_first(self):
        total = self.said() * 1.1
        e = energy.of(total, 1e-6, "estimate", "measured", "the cores", **self.share(total))
        self.assertEqual(energy.problems(e), [])
        self.assertEqual([l["line"] for l in e["lines"]], [2, 1])
        self.assertAlmostEqual(sum(c["joules"] for c in e["causes"]) + e["unexplained"], total)
        cycles_unknown = 5 * 0.1 * 0.5 * 1000 * 0.3e-9            # the tenth of the second loop's time that has no cause
        self.assertAlmostEqual(e["unexplained"], total - self.said() + cycles_unknown, delta=1e-12)
        self.assertEqual(e["causes"][0]["id"], "memory")

    def test_the_memorys_part_stands_apart(self):
        self.p["line"] = {"read": {"DRAM": {"nj": 5.0}, "AMCC": {"nj": 1.0}}}
        part = self.share(1.0)["parts"][0]
        ran = 5500 / 2 * 0          # the first loop asks for none
        ran += 5500 * 5000 / 5500 / 5.0 * 0.05
        self.assertAlmostEqual(part["joules"], ran * 6e-9)
        self.assertEqual((part["kind"], part["shared"]), ("modelled", False))

    def test_prices_that_say_too_much_are_cut_to_the_total(self):
        total = self.said() / 2
        got = self.share(total)
        self.assertLessEqual(sum(c["joules"] for c in got["causes"]), total)
        self.assertLessEqual(sum(l["joules"] for l in got["lines"]), total * 1.000001)
        self.assertIn("further from the count", got["notes"][0])

    def test_a_loop_hardly_seen_gets_no_number(self):
        seen = {**self.seen, ("f", 1, 2): Counter({("a.c", 2): 5})}
        got = self.share(self.said(), seen=seen)
        self.assertEqual([l["line"] for l in got["lines"]], [1])
        self.assertTrue(any("too few times" in n for n in got["notes"]))

    def test_a_chip_without_prices(self):
        self.p = None
        got = self.share(1.0)
        self.assertEqual(list(got), ["notes"])
        self.assertIn("--measure", got["notes"][0])


@unittest.skipUnless(APPLE, "it reads macOS's counts")
class LoopsTest(unittest.TestCase):
    def test_every_loop_has_its_contents_and_a_count(self):
        import subprocess
        import tempfile
        mix = joules.contents()
        self.assertTrue(set(mix) >= {"e_fp", "t_table", "h_dot", "x_sign", "read_64K"})
        self.assertTrue(all(abs(m["inst"] - 1) < 1e-6 and set(m) <= set(joules.SAY) for m in mix.values()), mix)
        with tempfile.TemporaryDirectory() as d:
            text = subprocess.run([str(joules.build(d)), "2", "e_fp"], capture_output=True, text=True, timeout=60).stdout
        names = [x.split()[1] for x in text.splitlines()]
        self.assertEqual(names, ["ref", "e_fp", "ref"])
        self.assertGreater(int(text.splitlines()[1].split()[8]) + int(text.splitlines()[1].split()[9]), 0)

    def test_shipped_prices_say_how_far_off_they_are(self):
        for f in (HERE.parent / "costs").glob("*_energy.json"):
            p = json.loads(f.read_text())
            self.assertEqual(p["version"], joules.VERSION)
            self.assertTrue(0 < p["error"]["held"] < 0.4 and p["tested_on"] >= 5, p["error"])
            self.assertTrue(all(v >= 0 for v in p["price"].values()))


if __name__ == "__main__":
    unittest.main()
