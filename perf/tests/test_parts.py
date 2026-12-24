"""Parts of a job and numbers that merge: python3 perf/tests/test_parts.py"""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import parts  # noqa: E402


class Tallies(unittest.TestCase):
    def test_boxes_hold_their_values_and_are_narrow(self):
        r = random.Random(1)
        last = -1
        for v in list(range(5000)) + sorted(r.randrange(1 << 60) for _ in range(5000)):
            b = parts.bucket(v)
            lo, hi = parts.edges(b)
            self.assertTrue(lo <= v <= hi, (v, b, lo, hi))
            self.assertLessEqual(hi - lo + 1, max(1, lo / 8))
            self.assertGreaterEqual(b, last)
            last = b

    def test_boxes_never_change(self):
        """Saved records hold these numbers."""
        self.assertEqual([parts.bucket(v) for v in (0, 15, 16, 17, 18, 31, 32, 1000, 10**6, 10**9, 1 << 40)], [0, 15, 16, 16, 17, 23, 24, 63, 143, 222, 304])

    def test_any_order_and_grouping_gives_the_same(self):
        r = random.Random(2)
        values = [r.randrange(1 << r.randrange(1, 50)) for _ in range(400)]
        whole = None
        for v in values:
            whole = parts.add(whole, v)
        for _ in range(20):
            pieces = []
            shuffled = values[:]
            r.shuffle(shuffled)
            while shuffled:
                t = None
                for v in [shuffled.pop() for _ in range(min(len(shuffled), r.randrange(1, 60)))]:
                    t = parts.add(t, v)
                pieces.append({"x": {"y": t}})
            while len(pieces) > 1:
                a, b = pieces.pop(r.randrange(len(pieces))), pieces.pop(r.randrange(len(pieces)))
                pieces.append(parts.merge(a, b))
            self.assertEqual(pieces[0], {"x": {"y": whole}})
        values.sort()
        for q in (0, .01, .5, .9, .99, 1):
            lo, hi = parts.quantile(whole, q)
            at = values[max(0, min(len(values), -(-int(q * 1e6) * len(values) // 1000000)) - 1)]
            self.assertTrue(lo <= at <= hi, (q, lo, at, hi))

    def test_fractions_are_refused(self):
        for v in (1.5, -1, True, None):
            with self.assertRaises(ValueError):
                parts.add(None, v)


class Part(unittest.TestCase):
    def test_from_the_environment(self):
        p = parts.here("cuda:1", env={"RANK": "5", "WORLD_SIZE": "8", "LOCAL_RANK": "1"})
        self.assertEqual((p["rank"], p["world"], p["local_rank"], p["job"]), (5, 8, 1, None))
        self.assertEqual(parts.problems({"part": p}), [])
        self.assertIsNone(parts.here(env={})["rank"])

    def test_what_is_wrong_is_said(self):
        p = parts.here(env={"RANK": "8", "WORLD_SIZE": "8"})
        self.assertIn("part.rank must be below part.world", parts.problems({"part": p}))
        s = {"step": 3, "start": 0.0, "end": 1.0, "from": "program", "source": "measured"}
        self.assertEqual(parts.problems({"steps": [s, {**s, "step": 4}]}), [])
        self.assertTrue(parts.problems({"steps": [s, s]}))
        self.assertTrue(parts.problems({"steps": [{**s, "end": -1}]}))
        self.assertEqual(parts.problems({"steps": [{**s, "name": "train"}, {**s, "name": "eval"}]}), [])
        self.assertTrue(parts.problems({"steps": [{**s, "name": "train"}, {**s, "name": "train"}]}))


if __name__ == "__main__":
    unittest.main()
