"""The CPU backend's own tests, from saved output: they need no counters, no compiler and no Mac."""
import json
import sys
import unittest
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2])]
import collect  # noqa: E402
import explain  # noqa: E402
import pipeline  # noqa: E402
import source  # noqa: E402

COSTS = json.loads((HERE.parent / "costs/apple_m3.json").read_text())
CODE = pipeline.read((HERE / "saved/loops.txt").read_text())


def hot(name):
    return max((pipeline.analyse(r, COSTS) for r in pipeline.regions(name, CODE[name]) if r.loop), key=lambda r: len(r.ops))


class Pipeline(unittest.TestCase):
    def test_an_ordered_sum_is_a_chain(self):
        p = hot("average").parts
        self.assertGreater(p["dependency"], 3 * p["compute"])

    def test_a_vector_loop_is_only_work(self):
        r = hot("blend")
        self.assertEqual(r.lanes, 1)
        self.assertGreater(r.parts["compute"], 0.9 * r.core)

    def test_dividing_is_named(self):
        p = hot("scale").parts
        self.assertGreater(p["divide"], 3 * p["compute"])

    def test_parts_add_up(self):
        for name in ("average", "blend", "scale"):
            r = hot(name)
            self.assertAlmostEqual(sum(r.parts.values()), r.core, places=6)

    def test_bytes(self):
        for name, text, want in (("ldp", "q2, q3, [x9, #-0x20]", 32), ("ldrb", "w1, [x0], #0x1", 1), ("str", "s0, [x1]", 4), ("ld1.4s", "{ v0, v1 }, [x0]", 32), ("ldrsw", "x14, [x10]", 4)):
            self.assertEqual(pipeline.moved(pipeline.decode(0, name, text)), want, name)

    def test_a_store_to_a_moving_address_is_not_read_back(self):
        ops = [pipeline.decode(0, "ldr", "s0, [x0]"), pipeline.decode(4, "fadd", "s0, s0, s1"), pipeline.decode(8, "str", "s0, [x0], #0x4"), pipeline.decode(12, "b", "0x0")]
        self.assertLess(pipeline.simulate(ops, COSTS), 2)
        ops[2] = pipeline.decode(8, "str", "s0, [x0]")
        self.assertGreater(pipeline.simulate(ops, COSTS), 5)


    def test_whether_an_address_was_loaded_depends_on_the_order(self):
        table = [pipeline.decode(0, "ldr", "x9, [x0, x1, lsl #3]"), pipeline.decode(4, "add", "x1, x1, #0x1"), pipeline.decode(8, "b.ne", "0x0")]
        self.assertFalse(pipeline.chases(pipeline.Region("f", table, 0, 8, True)))
        chain = [pipeline.decode(0, "ldr", "x9, [x9]"), pipeline.decode(4, "subs", "x1, x1, #0x1"), pipeline.decode(8, "b.ne", "0x0")]
        self.assertTrue(pipeline.chases(pipeline.Region("f", chain, 0, 8, True)))

    def test_the_least_is_never_more_than_the_work(self):
        for name in ("average", "blend", "scale"):
            r = hot(name)
            self.assertLessEqual(pipeline.least(r, COSTS), r.ideal)
            self.assertGreater(pipeline.least(r, COSTS), 0)


class Advice(unittest.TestCase):
    def test_the_range_follows_the_price(self):
        a = explain._advice([{"id": "sync", "share": 0.9}, {"id": "branch", "share": 0.06}, {"id": "compute", "share": 0.04}], 1.0, {})
        self.assertEqual([x["cause"] for x in a], ["sync", "branch"])
        self.assertAlmostEqual(a[0]["predicted"]["low"], 0.07)
        self.assertAlmostEqual(a[0]["predicted"]["high"], 0.64)
        a = explain._advice([{"id": "sync", "share": 0.9}], 1.0, {}, clock=0.5)
        self.assertAlmostEqual(a[0]["predicted"]["low"], 0.035)


class Samples(unittest.TestCase):
    def test_only_neighbours_on_one_core_count(self):
        rows = collect.parse((HERE / "saved/samples.xml").read_bytes())
        self.assertEqual([(x.core, x.pcore) for x in rows], [(4, True), (4, True), (0, False), (4, True)])
        rec = collect.Recording(("FIXED_CYCLES", "FIXED_INSTRUCTIONS", "E"), rows, "", 0)
        self.assertEqual([d for _, _, d in rec.steps(1000)], [{"FIXED_CYCLES": 4000, "FIXED_INSTRUCTIONS": 7000, "E": 20}])


class Causes(unittest.TestCase):
    def split(self, cycles, **counts):
        class Lines:
            def find(self, addr):
                return ("blend.c", 5)

        class Prog:
            lines = Lines()

            def analyse(self, r):
                return r
        r = hot("blend")
        g = explain.Group(("blend", 0, 1), {1: (r, 10)}, Counter({**dict.fromkeys(explain.EVENTS, 0), "FIXED_INSTRUCTIONS": 10**6, "FIXED_CYCLES": cycles, **counts}), cycles)
        explain._explain(g, Prog(), {}, COSTS, False)
        return g.split

    def test_waiting_without_evidence_stays_unexplained(self):
        self.assertLess(sum(self.split(2 * 10**6).values()), 0.25)

    def test_a_count_buys_only_what_it_costs(self):
        s = self.split(2 * 10**6, BRANCH_MISPRED_NONSPEC=20000)
        price = 20000 * COSTS["mispredict"] / 2e6
        self.assertGreaterEqual(s["branch"], price * 0.999)
        self.assertLessEqual(s["branch"], price * 1.051)

    def test_a_gap_after_a_wrong_guess_is_not_the_front_ends(self):
        quiet = self.split(2 * 10**6, BRANCH_MISPRED_NONSPEC=20000, MAP_DISPATCH_BUBBLE=int(20000 * COSTS["refill"]))
        self.assertLess(quiet.get("frontend", 0), 0.001)
        self.assertAlmostEqual(self.split(2 * 10**6, MAP_DISPATCH_BUBBLE=800000)["frontend"], 0.41, places=1)

    def test_kernel_time_is_the_systems_and_no_more(self):
        t = explain.Thread(1, 0, 1000, 1000.0, 10**6, 10**6, 0, kernel=300.0, shares={("outside",): 1.0})
        got = explain._per_thread(t, {}, COSTS, False)
        self.assertEqual((got["system"], got["unexplained"]), (300.0, 700.0))

    def test_never_more_than_all_of_it(self):
        self.assertLessEqual(sum(self.split(3 * 10**5, BRANCH_MISPRED_NONSPEC=10**5, L2_TLB_MISS_DATA=10**5).values()), 1.0001)


class Files(unittest.TestCase):
    def test_flags(self):
        self.assertEqual(source.check_flags(None), ["-O3", "-mcpu=native"])
        for bad in ("-fplugin=x.dylib", "-o/tmp/x", "@args", "-Xclang", "-B/tmp", "-Wl,-e,x;y"):
            with self.assertRaises(source.Refused):
                source.check_flags([bad])

    def test_thread_lines(self):
        t, slide = explain._threads("out\n@perf image 64\n@perf thread 5 10 110 90 1000 400 100 50 7 3 2 1 0 25\n@perf span 5 l 20 27\n")
        self.assertEqual(t[5].kernel, 25)
        self.assertEqual((slide, t[5].ins, t[5].cyc, t[5].cyc_e, t[5].locks, t[5].spans), (64, 1100, 450, 50, 2, [("l", 20, 27)]))


if __name__ == "__main__":
    unittest.main()
