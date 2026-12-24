"""The cache simulator against cases worked out by hand, and against a second, slow and simple one on random traces.
python3 -m unittest cache/tests/test_model.py"""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import model  # noqa: E402


def level(id, size=None, next="mem", **more):
    return {"id": id, "kind": "cache", "size": size, "line": 64, "next": next, "shared_by": 1, "replacement": "lru", **more}


MEM = {"id": "mem", "kind": "main", "next": None, "count": 1}


def go(memory, *accesses, **more):
    """accesses: (line number or address, "r"/"w"/"a", unit)"""
    got = model.run(memory, [(t, u, a, 8, k, "s") for t, (a, k, u) in enumerate(accesses)], **more)
    return {x["id"]: x for x in got["levels"]}


def lines(*n, kind="r", unit=0):
    return [(x * 64, kind, unit) for x in n]


def why(x):
    return {k: v for k, v in x["reasons"].items() if v}


class ByHand(unittest.TestCase):
    def test_pages_looked_up_for_what_a_cache_had(self):
        """Three pages in a circle and a TLB of two: every access lacks its page. The first three go to memory, whose latency has that in it; the other three don't."""
        tlb = {"id": "tlb", "kind": "tlb", "size": 8192, "line": 4096, "next": None, "shared_by": 1, "replacement": "lru"}
        got = go([level("l1", 256, ways=4), tlb, MEM], *[(p * 4096, "r", 0) for p in (0, 1, 2, 0, 1, 2)])
        self.assertEqual((got["tlb"]["misses"], got["tlb"]["near"], got["l1"]["hits"]), (6, 3, 3))

    def test_a_random_cache_of_unknown_ways_blames_no_placement(self):
        got = go([level("l1", 256, replacement="random"), MEM], *lines(*list(range(5)) * 20))["l1"]
        self.assertEqual(got["reasons"]["conflict"], 0)
        self.assertGreater(got["hits"], 0)

    def test_first_touch(self):
        got = go([level("l1", 256, ways=4), MEM], *lines(0, 1, 2, 0, 1, 2))["l1"]
        self.assertEqual((got["accesses"], got["hits"], why(got)), (6, 3, {"first": 3}))

    def test_capacity(self):
        """Four lines fit. Five in a circle never hit, and no other placement would help."""
        got = go([level("l1", 256, ways=4), MEM], *lines(*range(5), *range(5)))["l1"]
        self.assertEqual((got["hits"], why(got)), (0, {"first": 5, "capacity": 5}))
        got = go([level("l1", 256, ways=4), MEM], *lines(*range(4), *range(4)))["l1"]
        self.assertEqual((got["hits"], why(got)), (4, {"first": 4}))

    def test_conflict(self):
        """Eight lines, two ways: four sets. Lines 0, 4 and 8 share set 0, and three don't fit in two ways although the cache has room."""
        got = go([level("l1", 512, ways=2), MEM], *lines(0, 4, 8, 0, 4, 8))["l1"]
        self.assertEqual((got["hits"], why(got)), (0, {"first": 3, "conflict": 3}))
        self.assertEqual((got["sets"]["accesses"], got["sets"]["conflict"]), ([6, 0, 0, 0], [3, 0, 0, 0]))

    def test_better_than_any_line_anywhere(self):
        """Lines 0, 2, 4, 1, in a circle of misses for set 0, leave line 1 alone in set 1. Four lines are too many for three places used in turn, so the comparison has lost it."""
        got = go([level("l1", 256, ways=2), MEM], *lines(1, 0, 2, 4, 6, 1))["l1"]
        self.assertEqual((got["hits"], got["lucky"]), (1, 1))

    def test_taken_by_another_core(self):
        two = [level("l1", 256, ways=4, next="l2"), level("l2", 1024, ways=16, count=1), MEM]
        got = go(two, (0, "r", 0), (0, "w", 1), (0, "r", 0))                                # the same bytes: really shared
        self.assertEqual((why(got["l1"]), got["l1"]["false_sharing"]), ({"first": 2, "taken": 1}, 0))
        got = go(two, (0, "r", 0), (8, "w", 1), (0, "r", 0))                                # other bytes of the line: false sharing
        self.assertEqual((why(got["l1"]), got["l1"]["false_sharing"], got["l1"]["thrown_out"]), ({"first": 2, "taken": 1}, 1, 1))
        got = go(two, (0, "r", 0), (8, "w", 1), (0, "w", 1), (0, "r", 0))                   # and the second write was to ours after all
        self.assertEqual(got["l1"]["false_sharing"], 0)
        got = go(two, (0, "r", 0), (8, "w", 1), (0, "r", 0), coherent=False)
        self.assertEqual((got["l1"]["hits"], why(got["l1"])), (1, {"first": 2}))

    def test_a_changed_line_is_written_back_for_another_core(self):
        two = [level("l1", 256, ways=4, next="l2"), level("l2", 1024, ways=16, count=1), MEM]
        got = go(two, (0, "w", 0), (0, "r", 1), (0, "r", 0))
        self.assertEqual((got["l1"]["hits"], got["l1"]["bytes_out"], why(got["l2"]), got["l2"]["hits"]), (1, 64, {"first": 1}, 1))

    def test_pushed_out_by_an_inclusive_level(self):
        """Lines 0 and 2 meet in the one way of set 0 below, so line 0 leaves the level above, which had room for both."""
        for inclusive, hits, found in ((True, 0, {"first": 2, "pushed": 1}), (False, 1, {"first": 2})):
            got = go([level("l1", 128, ways=2, next="l2"), level("l2", 128, ways=1, inclusive=inclusive), MEM], *lines(0, 2, 0))["l1"]
            self.assertEqual((got["hits"], why(got)), (hits, found))

    def test_a_level_of_dropped_lines(self):
        """One line above, two below that only take what is dropped: three lines in a circle all stay on the chip."""
        got = go([level("l1", 64, ways=1, next="l2"), level("l2", 128, ways=2, inclusive="exclusive"), MEM], *lines(0, 1, 2, 0, 1, 2))
        self.assertEqual((got["l1"]["hits"], got["l2"]["hits"], got["mem"]["accesses"]), (0, 3, 3))

    def test_sectors(self):
        """A line of 128 in four sectors: the second sector is a miss of its own, and brings 32 bytes."""
        one = [level("l1", 256, line=128, sector=32, ways=2), MEM]
        got = go(one, (0, "r", 0), (8, "r", 0), (32, "r", 0), (0, "r", 0))["l1"]
        self.assertEqual((got["hits"], why(got), got["fetched"], got["used"]), (2, {"first": 2}, 64, 24))

    def test_bytes_used(self):
        got = go([level("l1", 256, ways=4), MEM], *lines(0, 1, 0))["l1"]
        self.assertEqual((got["fetched"], got["used"]), (128, 16))

    def test_writing(self):
        got = go([level("l1", 64, ways=1), MEM], *lines(0, kind="w"), *lines(1))             # changed, then dropped: the whole line goes back
        self.assertEqual((got["l1"]["bytes_out"], got["mem"]["bytes_out"], got["mem"]["bytes_in"]), (64, 64, 128))
        got = go([level("l1", 64, ways=1, write="through"), MEM], *lines(0, 0, kind="w"))["l1"]
        self.assertEqual((got["hits"], got["bytes_out"], why(got)), (1, 16, {"first": 1}))
        got = go([level("l1", 64, ways=1, write="through", allocate=False), MEM], *lines(0, 0, kind="w"), *lines(0))["l1"]
        self.assertEqual((got["passed"], got["bytes_out"], why(got)), (2, 16, {"first": 1}))

    def test_an_access_over_two_lines(self):
        got = go([level("l1", 256, ways=4), MEM], (60, "r", 0))["l1"]
        self.assertEqual((got["accesses"], why(got), got["used"]), (2, {"first": 2}, 8))

    def test_which_line_goes(self):
        """0 1 2 3 fill four ways, 0 is used again, 4 comes, and then each is asked for. Unused longest: 1 went. First in: 0 went. The tree: 0's use points at the other half, last used 2 then 3, so 2 went."""
        for policy, gone in (("lru", 1), ("fifo", 0), ("tree-plru", 2)):
            for n in range(4):
                got = go([level("l1", 256, ways=4, replacement=policy), MEM], *lines(0, 1, 2, 3, 0, 4, n))["l1"]
                self.assertEqual(got["hits"], 1 if n == gone else 2, (policy, n))

    def test_tlb(self):
        """Two pages fit: three in a circle miss each time."""
        tlb = {"id": "tlb", "kind": "tlb", "next": None, "size": {"value": 2, "unit": "pages"}, "line": 4096, "shared_by": 1}
        got = go([tlb, level("l1", 4096, ways=64), MEM], *[(p * 4096, "r", 0) for p in (0, 1, 2, 0, 1, 2)])["tlb"]
        self.assertEqual((got["hits"], why(got)), (0, {"first": 3, "capacity": 3}))

    def test_no_cache_at_all(self):
        got = go([{"id": "l1", "kind": "scratchpad", "next": None, "size": 1 << 20}], *lines(0, 1, 2))["l1"]
        self.assertEqual((got["accesses"], got["hits"], got["misses"], got["bytes_in"]), (3, 3, 0, 24))

    def test_two_kinds_of_core(self):
        memory = [level("a", 128, ways=2, next="slc"), level("b", 64, ways=1, next="slc"), level("slc", 1024, ways=16, count=1), MEM]
        with self.assertRaises(model.Refused):
            go(memory, *lines(0))
        got = go(memory, *lines(0, 1, 0, 1), *lines(0, 1, 0, 1, unit=1), enter={0: "a", 1: ("b", 0)})
        self.assertEqual((got["a"]["hits"], got["b"]["hits"], got["slc"]["hits"], got["mem"]["accesses"]), (2, 0, 4, 2))

    def test_what_is_not_known_is_said(self):
        got = model.run([level("l1", 256, next="l2"), {"id": "l2", "kind": "cache", "size": {"value": None, "kind": "unknown", "source": ""}, "next": "mem"}, MEM], [(0, 0, 0, 8, "r", 0)])
        said = " ".join(got["left_out"])
        for words in ("Prefetchers", "l1: how many ways", "l2: its size"):
            self.assertIn(words, said)
        self.assertFalse(got["levels"][0]["conflicts_known"])
        self.assertEqual(got["kind"], "modelled")

    def test_regions_sites_and_time(self):
        got = model.run([level("l1", 128, ways=2), MEM], [(t, 0, t * 64, 8, "r", t % 2) for t in range(4)], regions=[("x", 0, 128), ("y", 128, 256)])["levels"][0]
        self.assertEqual({k: v["misses"] for k, v in got["regions"].items()}, {"x": 2, "y": 2})
        self.assertEqual({k: v["accesses"] for k, v in got["sites"].items()}, {0: 2, 1: 2})
        self.assertEqual(got["over_time"], [[0, [1, 0, 0]], [1, [2, 0, 0]], [2, [1, 1, 0]], [3, [0, 2, 0]]])

    def test_a_warm_start(self):
        """The first four only fill. After them line 0 is still there and line 9 is new."""
        got = model.run([level("l1", 256, ways=4), MEM], [(t, 0, x * 64, 8, "r", 0) for t, x in enumerate((0, 1, 2, 3, 0, 9))], skip=4)
        self.assertEqual((got["accesses"], got["levels"][0]["hits"], why(got["levels"][0])), (2, 1, {"first": 1}))

    def test_shapes(self):
        self.assertEqual(model.shape({"id": "x", "size": {"value": 32, "unit": "KB"}, "line": 64, "sets": 64})["ways"], 8)
        with self.assertRaises(model.Refused):
            model.shape({"id": "x", "size": 1000, "line": 64, "ways": 4})


class Simple:
    """Private first caches over one shared second one, written another way: plain lists, oldest first, and nothing kept that can be looked up again."""

    def __init__(self, cores, sets1, ways1, sets2, ways2):
        self.history = {}                                   # cache -> [[event, line]] since the start
        self.caches = {**{c: (sets1, ways1, [[] for _ in range(sets1)]) for c in range(cores)}, "l2": (sets2, ways2, [[] for _ in range(sets2)])}
        self.any = {c: [] for c in self.caches}
        self.dirty, self.lost = set(), {c: set() for c in self.caches}
        self.ever = {c: set() for c in self.caches}
        self.hits = {c: 0 for c in self.caches}
        self.reasons = {c: {} for c in self.caches}
        self.back = {c: 0 for c in self.caches}

    def use(self, c, line, counts):
        sets, ways, held = self.caches[c]
        group, hit = held[line % sets], line in held[line % sets]
        if counts and hit:
            self.hits[c] += 1
        if counts and not hit:
            r = "first" if line not in self.ever[c] else "taken" if line in self.lost[c] else "conflict" if line in self.any[c] else "capacity"
            self.reasons[c][r] = self.reasons[c].get(r, 0) + 1
            if c != "l2":
                self.use("l2", line, True)
        gone = None
        if hit:
            group.remove(line)
        elif len(group) == ways:
            gone = group.pop(0)
        if gone is not None and (c, gone) in self.dirty:
            self.dirty.remove((c, gone))
            self.back[c] += 1
            if c != "l2":
                self.use("l2", gone, False)
                self.dirty.add(("l2", gone))
        group.append(line)
        self.any[c] = [x for x in self.any[c] if x != line][-(sets * ways - 1):] + [line] if sets * ways > 1 else [line]
        self.ever[c].add(line)
        self.lost[c].discard(line)

    def access(self, core, line, write):
        for c in self.caches:
            if c in (core, "l2"):
                continue
            group = self.caches[c][2][line % self.caches[c][0]]
            if line not in group:
                continue
            if (c, line) in self.dirty:
                self.dirty.remove((c, line))
                self.back[c] += 1
                if write:
                    group.remove(line)
                self.use("l2", line, False)
                self.dirty.add(("l2", line))
            elif write:
                group.remove(line)
            if write:
                self.any[c] = [x for x in self.any[c] if x != line]
                self.lost[c].add(line)
        self.use(core, line, True)
        if write:
            self.dirty.add((core, line))


class AgainstASimpleOne(unittest.TestCase):
    def test_random_traces(self):
        rng = random.Random(7)
        for round_ in range(150):
            cores, s1, w1, s2, w2 = rng.choice((1, 2, 3)), rng.choice((1, 2, 4)), rng.choice((1, 2, 3, 4)), rng.choice((2, 4, 8)), rng.choice((2, 4, 8))
            span, near = rng.choice((8, 20, 60, 200)), rng.random()
            memory = [level("l1", 64 * s1 * w1, ways=w1, next="l2"), level("l2", 64 * s2 * w2, ways=w2, count=1), MEM]
            simple, trace, at = Simple(cores, s1, w1, s2, w2), [], 0
            for t in range(600):
                at = (at + rng.choice((1, 1, 2, 4))) % span if rng.random() < near else rng.randrange(span)
                trace.append((t, rng.randrange(cores), at * 64 + 8 * rng.randrange(8), 8, rng.choice("rrw"), 0))
            for _, u, a, _, k, _ in trace:
                simple.access(u, a // 64, k == "w")
            got = {x["id"]: x for x in model.run(memory, trace)["levels"]}
            sums = {}
            for c in range(cores):
                for r, n in simple.reasons[c].items():
                    sums[r] = sums.get(r, 0) + n
            self.assertEqual((got["l1"]["hits"], why(got["l1"]), got["l1"]["bytes_out"]), (sum(simple.hits[c] for c in range(cores)), sums, 64 * sum(simple.back[c] for c in range(cores))), round_)
            self.assertEqual((got["l2"]["hits"], why(got["l2"]), got["l2"]["bytes_out"]), (simple.hits["l2"], simple.reasons["l2"], 64 * simple.back["l2"]), round_)

    def test_sums(self):
        """Any mix of features: what goes in comes out. Sites, regions and sets each add up to the level, and a level is asked exactly for what the one above lacked."""
        rng = random.Random(3)
        for round_ in range(120):
            memory = [level("l1", 1024, ways=rng.choice((2, 4, 16)), sector=rng.choice((16, 64)), next="l2", write=rng.choice(("back", "through")), allocate=rng.choice((True, False)), replacement=rng.choice(("lru", "fifo", "tree-plru", "random"))),
                      level("l2", 4096, line=rng.choice((64, 128)), ways=4, count=1, inclusive=rng.choice((True, False)), replacement=rng.choice(("lru", "random", "tree-plru"))), MEM]
            trace = [(t, rng.randrange(3), rng.randrange(12000), rng.choice((1, 4, 8, 32, 100)), rng.choice("rrwa"), rng.randrange(5)) for t in range(500)]
            got = model.run(memory, trace, regions=[("x", 0, 5000), ("y", 6000, 9000)])
            by = {x["id"]: x for x in got["levels"]}
            for x in by.values():
                self.assertEqual(x["accesses"], x["hits"] + x["misses"] + x["passed"], round_)
                for part in (x["sites"], x["regions"]):
                    self.assertEqual(sum(p["misses"] for p in part.values()), x["misses"])
                    self.assertEqual(sum(p["accesses"] for p in part.values()), x["accesses"])
            for x in (by["l1"], by["l2"]):
                self.assertEqual((sum(x["sets"]["accesses"]), sum(x["sets"]["misses"]), sum(x["sets"]["conflict"])), (x["accesses"], x["misses"], x["reasons"]["conflict"]))
                self.assertEqual(x["bytes_in"], x["fetched"])
            self.assertEqual(by["mem"]["bytes_in"], by["l2"]["fetched"], round_)
            self.assertEqual(by["mem"]["bytes_out"], by["l2"]["bytes_out"], round_)


if __name__ == "__main__":
    unittest.main()
