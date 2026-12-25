"""The verdicts, on generated runs with known noise and known changes. No program is timed, so a busy computer changes nothing. python3 perf/always/tests/test_generated.py
What must come out was written first: perf/always/planted/answers.json. The rates it finds are printed."""
import json
import math
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from always import bench, changed, stats  # noqa: E402

SAID = json.loads((ROOT / "always/planted/answers.json").read_text())["generated"]
PARTS = {"parse": 0.4, "render": 0.3, "load": 0.2, "save": 0.07, "log": 0.03}


class Mac:
    """Makes runs. The drift is one for everything, as a warm afternoon is."""

    def __init__(self, seed):
        self.r, self.drift = random.Random(seed), 0.0

    def run(self, seconds=1.0, change=None, pair=None, load=2.0, slow=None, counts=False, **facts):
        r = self.r
        self.drift = 0.9 * self.drift + r.gauss(0, 0.01)
        cost = {k: v * seconds * (change or {}).get(k, 1.0) for k, v in PARTS.items()}
        true = sum(cost.values())
        wall = true * math.exp(self.drift + r.gauss(0, 0.03)) * (1 + r.uniform(0.05, 0.3) if r.random() < 0.05 else 1) * (slow or 1)
        looks = {k: sum(r.random() < v / true for _ in range(200)) for k, v in cost.items()}         # 200 samples in a run
        lines = {(k, "/planted/app.c", 10 * i + 10, "own"): n * 5_000_000 for i, (k, n) in enumerate(looks.items()) if n}
        whole = {"user": round(wall * 0.97e9), "system": round(wall * 0.03e9), "ready": 0, "p_time": round(wall * 0.95e9), "cycles": round(wall * 3.9e9)}
        if counts:
            whole["instructions"] = round(true * 8e9 * (1 + r.gauss(0, 0.0005)))
        return {"amounts": {}, "lines": lines, "slot": 0, "facts": {"complete": True, "wall": round(wall * 1e9), "whole": whole, "load": [load, load], "heat": 0, "cores": 8, "pair": pair, **facts}}

    def pairs(self, n, change=None, **more):
        one, two = [], []
        for i in range(n):
            first = self.r.random() < 0.5
            x = self.run(change=None if first else change, pair=i, **more)
            y = self.run(change=change if first else None, pair=i, **more)
            one.append(x if first else y)
            two.append(y if first else x)
        return one, two


def rate(name, k, n):
    print(f"  {name}: {k} of {n} ({k / n:.2%})", file=sys.stderr)
    return k / n


class Verdicts(unittest.TestCase):
    def test_nothing_changed(self):
        want = SAID["nothing changed"]
        for name, make in (("in turns, 20 pairs", lambda m: m.pairs(20)), ("different moments, 20 and 20", lambda m: ([m.run() for _ in range(20)], [m.run() for _ in range(20)])),
                           ("counts, 10 pairs", lambda m: m.pairs(10, counts=True))):
            wrong = 0
            for i in range(want["comparisons"]):
                a, b = make(Mac(i))
                for p in [*a, *b]:
                    p["lines"] = None                       # the functions have a test of their own
                d = changed.compare(a, b)
                wrong += d["verdict"] != stats.UNSURE or bool(d["work"]) and d["work"]["verdict"] != stats.UNSURE
            with self.subTest(name):
                self.assertLessEqual(rate(f"false alarms, {name}", wrong, want["comparisons"]), want["false alarms at most"])

    def test_nothing_changed_guard(self):
        """The guard looks up to three times, and must not be wrong more often for it. The true change lies exactly on the limit, the worst case."""
        wrong, n = 0, 700
        for i in range(n):
            m, one, two, side = Mac(10_000 + i), [], [], None
            for k in bench.STEPS:
                a, b = m.pairs(k - len(one), change={k: 1.03 for k in PARTS})
                for p, q in zip(a, b):
                    p["lines"] = q["lines"] = None
                    p["facts"]["pair"] = q["facts"]["pair"] = len(one)
                    one.append(p)
                    two.append(q)
                side = bench.decided(changed.compare(one, two, 0.03, stats.SURE / len(bench.STEPS)), 0.03, "auto")
                if side:
                    break
            wrong += side == "over"
        self.assertLessEqual(rate("guard, true change exactly at its limit, called over it", wrong, n), SAID["nothing changed"]["false alarms at most"])

    def test_functions_nothing_changed(self):
        want = SAID["functions, nothing changed"]
        wrong = sum(any(f["sure"] for f in changed.compare(*Mac(20_000 + i).pairs(20))["functions"]) for i in range(want["comparisons"]))
        self.assertLessEqual(rate("a function wrongly named", wrong, want["comparisons"]), want["one or more functions wrongly called sure, at most"])

    def test_five_percent(self):
        want, n = SAID["5% in one function"], 200
        said = named = others = 0
        for i in range(n):
            d = changed.compare(*Mac(30_000 + i).pairs(40, change={"parse": 1 + 0.05 / PARTS["parse"]}))
            ok = d["verdict"] == want["say"] and want["ratio between"][0] <= d["time"]["ratio"]["value"] <= want["ratio between"][1]
            said += ok
            sure = [f["name"] for f in d["functions"] if f["sure"]]
            named += want["function"] in sure
            others += bool(set(sure) - {want["function"]})
        self.assertGreaterEqual(rate("5% slower, found", said, n), want["in at least"])
        rate("5% slower, function named", named, n)
        self.assertLessEqual(rate("5% slower, another function named", others, n), want["others named"])

    def test_moved(self):
        want = SAID["moved"]
        d = changed.compare(*Mac(1).pairs(40, change={"parse": 0.75, "render": 1 + 0.1 / 0.3}))
        self.assertEqual((d["verdict"], d["moved"]), (want["say"], want["moved"]))
        change = {f["name"]: f["change"] for f in d["functions"] if f["sure"]}
        self.assertGreater(change[want["up"]], 0)
        self.assertLess(change[want["down"]], 0)

    def test_rare(self):
        for runs, name, n in ((150, "rare", 40), (250, "rare, 250 runs", 40)):
            want, found = SAID[name], 0
            for i in range(n):
                m = Mac(40_000 + i)
                a = [m.run() for _ in range(runs)]
                b = [m.run(slow=3 if m.r.random() < 1 / 15 else None) for _ in range(runs)]
                for p in [*a, *b]:
                    p["lines"] = None
                d = changed.compare(a, b)
                found += (d["verdict"], d["by"]) == (want["say"], want["by"])
            got = rate(f"rare slow runs among {runs}, found", found, n)
            if "missed" not in want:
                self.assertGreaterEqual(got, want["in at least"])

    def test_busy(self):
        m = Mac(5)
        a, b = [m.run(load=30.0, counts=True) for _ in range(20)], [m.run(load=30.0, change={"parse": 1.75}, counts=True) for _ in range(20)]
        d = changed.compare(a, b)
        self.assertEqual(d["verdict"], SAID["busy"]["say"])
        self.assertIn("load of 30", d["why"])
        self.assertEqual(d["work"]["verdict"], "slower")
        self.assertIn("more work", " ".join(d["notes"]))

    def test_heat(self):
        """Written first: heat on one side only spoils the times, heat on both with the same clock doesn't, and without a known clock it does. A lower clock spoils them with no word of heat."""
        def two(first, then, clock=1.0, known=True):
            m = Mac(6)
            a, b = [m.run(heat=first) for _ in range(20)], [m.run(heat=then, change={"parse": 1.75}) for _ in range(20)]
            for p in b:
                p["facts"]["whole"]["cycles"] = round(p["facts"]["whole"]["cycles"] * clock)
            for p in [*a, *b]:
                if not known:
                    del p["facts"]["whole"]["cycles"]
            return changed.compare(a, b)
        self.assertEqual(two(1, 1)["verdict"], "slower")
        self.assertEqual(two(0, 1)["verdict"], changed.UNSURE)
        self.assertIn("heat pressure in 0% of the runs before and 100% after", two(0, 1)["why"])
        self.assertEqual(two(1, 1, known=False)["verdict"], changed.UNSURE)
        self.assertIn("GHz", two(0, 0, clock=0.8)["why"])


if __name__ == "__main__":
    unittest.main()
