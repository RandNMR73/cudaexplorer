"""One call of a program through a chip's caches, on cases worked out by hand. The simulator itself is tested in cache/tests.
python3 -m unittest explorer_tests/test_caches.py"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "cpu"))
import caches  # noqa: E402
import core  # noqa: E402

CASES = ROOT / "explorer_tests" / "deep"
TOY = {"id": "toy", "name": "Toy", "kind": "cpu", "about": "", "curves": [], "notes": [], "start": None, "memory": [
    {"id": "l1", "name": "L1", "kind": "cache", "next": "l2", "count": 4, "shared_by": 1, "size": 131072, "line": 128, "ways": 8, "replacement": "lru", "latency": 4},
    {"id": "l2", "name": "L2", "kind": "cache", "next": "mem", "count": 1, "shared_by": 4, "size": 16 << 20, "line": 128, "ways": 16, "replacement": "lru", "latency": 20},
    {"id": "mem", "name": "Memory", "kind": "main", "next": None, "count": 1, "latency": 300}]}


@unittest.skipUnless(core.TARGETS["arm-native"]["runs"], "needs an ARM Mac")
class Programs(unittest.TestCase):
    def setUp(self):
        self.real = caches.chip
        caches.chip = lambda name=None: {**json.loads(json.dumps(TOY)), "starts": {"Core": "l1"}}

    def tearDown(self):
        caches.chip = self.real

    def look(self, name, change=None, **more):
        source = (CASES / f"{name}.c").read_text()
        for a, b in (change or {}).items():
            self.assertIn(a, source)
            source = source.replace(a, b)
        got = caches.look(source=source, **more)
        return got, {x["id"]: x for x in got["levels"]}

    def test_addresses_that_collide(self):
        """x starts at a page, so all sixteen lines are in set 0: 16 first touches, then every one of the other 1,584 is badly placed."""
        got, at = self.look("collide")
        x = next(a for a in at["l1"]["arrays"] if a["name"] == "x")
        self.assertEqual((x["accesses"], x["hits"], x["reasons"]["first"], x["reasons"]["conflict"]), (1600, 0, 16, 1584))
        self.assertEqual((sum(1 for v in at["l1"]["sets"]["conflict"] if v), max(at["l1"]["sets"]["conflict"])), (1, 1584))
        self.assertEqual(got["wait"]["cycles"], 1584 * 20 + 16 * 300)
        _, at = self.look("collide", changes={"l1.ways": "16"})                             # with sixteen places they fit
        self.assertEqual(at["l1"]["misses"], 16)

    def loose(self, name, **more):
        """The toy chip, but nobody knows which line its first cache drops."""
        toy = json.loads(json.dumps(TOY))
        toy["memory"][0]["replacement"] = {"value": None, "unit": "", "kind": "unknown", "source": "not looked for"}
        caches.chip = lambda name=None: {**json.loads(json.dumps(toy)), "starts": {"Core": "l1"}}
        return self.look(name, **more)

    def test_two_rules_where_the_rule_is_not_known(self):
        """Sixteen lines in a circle for eight places: the strict rule always misses. Drawn at random, a line is still there after 15 others with m of them missing
        when (7/8)^(15 m) = 1 - m, so m is 79.9%."""
        import deepcli
        got, at = self.loose("collide")
        l1 = at["l1"]
        self.assertEqual((l1["misses"], got["rules"]["levels"]), (1600, ["l1"]))
        self.assertAlmostEqual((l1["random"]["misses"] - 16) / 1584, .799, delta=.03)
        self.assertEqual(l1["random"]["reasons"]["conflict"], l1["random"]["misses"] - 16)
        self.assertLess(got["wait"]["random"], got["wait"]["cycles"])
        self.assertEqual(sum(r["random"]["misses"] for r in l1["lines"]), l1["random"]["misses"])
        self.assertRegex(deepcli.both(l1, "misses"), r"^1,\d\d\d to 1,600$")
        self.assertEqual(self.loose("collide")[1]["l1"]["random"], l1["random"])                     # the same draw every time
        self.assertNotIn("dropped here", " ".join(got["left_out"]))

    def test_one_number_where_it_makes_no_difference(self):
        import deepcli
        self.assertIsNone(self.look("collide")[0]["rules"])                                         # the rule is given
        got, at = self.loose("stride", warm=True)                                                  # it fits: nothing is dropped, so there is no second run
        self.assertEqual((got["rules"], "random" in at["l1"]), (None, False))
        got, at = self.loose("collide", changes={"l1.replacement": "lru"})                         # asked for by name
        self.assertIsNone(got["rules"])
        for a, b, want in ((1000, 991, "1,000"), (1000, 989, "989 to 1,000"), (0, 0, "0")):
            self.assertEqual(deepcli.both({"misses": a, "random": {"misses": b}}, "misses"), want)

    def test_just_inside_and_just_outside(self):
        source = (CASES / "twice.c").read_text()
        n = next(int(x.split("=")[1]) for x in source.splitlines() if x.startswith("//@ n"))
        for lines, second in ((1024, 0), (1025, 9)):
            got = caches.look(source=source, n=lines * n // 1024 if n >= 1024 else lines)
            l1 = got["levels"][0]
            # in a circle of 1,025 lines only set 0 has nine for eight places: those nine miss, and the rest hit. Any line anywhere would lose all 1,025
            self.assertEqual((l1["reasons"]["first"], l1["misses"] - l1["reasons"]["first"]), (lines, second))
        self.assertEqual(l1["lucky"], 1016)

    def test_false_sharing(self):
        got, at = self.look("counters")
        self.assertGreater(at["l1"]["false_sharing"], 1990)
        self.assertIn("take turns", " ".join(got["notes"]))
        _, at = self.look("counters", {"//@ gap = 1\n": "//@ gap = 16\n"})
        self.assertEqual(at["l1"]["false_sharing"], 0)

    def test_the_second_call(self):
        got, at = self.look("stride", warm=True)
        self.assertEqual((got["warm"], at["l1"]["misses"]), (True, 0))

    def test_nothing_to_simulate(self):
        with self.assertRaises(core.Refused):
            self.look("chain")

    def test_what_if_is_checked(self):
        for bad in ({"l9.size": "1K"}, {"l1.colour": "2"}, {"l1.size": "1000"}):
            with self.assertRaises(core.Refused):
                self.look("stride", changes=bad)


class Waits(unittest.TestCase):
    """The sum of waits where a latency is a span and depends on the core."""
    SPECS = {"l1": {"latency": {"value": 4}}, "l2": {"latency": {"value": 18, "to": 25, "unit": "cycles", "cases": [{"on": "cores 4 and 5", "value": 18, "to": 20}, {"on": "cores 6 and 7", "value": 23, "to": 25}]}},
             "tlb": {"latency": {"value": 6, "unit": "cycles more when it misses"}}}

    @staticmethod
    def level(id, hits, near=0):
        return {"id": id, "kind": "tlb" if id == "tlb" else "cache", "hits": hits, "near": near}

    def test_from_end_to_end_and_for_each_core(self):
        strict = [self.level("l1", 0), self.level("l2", 100), self.level("tlb", 90, near=10)]
        drawn = [self.level("l1", 50), self.level("l2", 50), self.level("tlb", 90, near=10)]
        got = caches._waits(strict, drawn, self.SPECS)
        self.assertEqual(got["range"], [50 * 4 + 50 * 18 + 60, 100 * 25 + 60])
        self.assertEqual({c["on"]: c["range"] for c in got["cases"]}, {"cores 4 and 5": [1160, 2060], "cores 6 and 7": [50 * 4 + 50 * 23 + 60, 2560]})
        self.assertEqual((got["cycles"], got["random"]), (1860, 1160))

    def test_what_never_answered_adds_no_case(self):
        got = caches._waits([self.level("l1", 9), self.level("l2", 0)], None, self.SPECS)
        self.assertEqual((got["range"], got["cases"], got["random"]), ([36, 36], [], None))

    def test_a_latency_nobody_knows(self):
        self.assertIsNone(caches._waits([self.level("l1", 1)], None, {"l1": {"latency": {"value": None, "kind": "unknown"}}}))
        self.assertIsNone(caches._waits([self.level("l1", 1)], None, {"l1": {}}))


class Chips(unittest.TestCase):
    def test_a_modelled_value_is_not_marked_measured(self):
        import deepcli
        marks = [deepcli.said({"size": {"value": 20, "unit": "cycles", "kind": k}}, "size") for k in ("measured", "documented", "modelled", "simulated")]
        self.assertEqual(marks, ["20 cycles (m)", "20 cycles (d)", "20 cycles (~)", "20 cycles (simulated)"])

    def test_every_file_is_sound(self):
        done = subprocess.run([sys.executable, str(ROOT / "cache/check.py")], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_the_command_on_the_oldest_python(self):
        python = "/usr/bin/python3" if Path("/usr/bin/python3").exists() else sys.executable
        done = subprocess.run([python, str(ROOT / "explorer.py"), "cache", "--chip", "list", "--json"], capture_output=True, text=True, timeout=60)
        self.assertIsInstance(json.loads(done.stdout), list, done.stderr)


if __name__ == "__main__":
    unittest.main()
