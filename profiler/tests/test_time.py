"""The page of programs over time: its calls, on a made-up history. python3 profiler/tests/test_time.py
What must come out, written first: v2 of `app` takes 20% more, all of it in parse (0.4 s of 1.0 s before, 0.6 s of 1.2 s after); `app2` never mixes with `app`; looking at an empty history makes no file."""
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOME = tempfile.TemporaryDirectory()
os.environ["KERNEL_EXPLORER_HOME"] = HOME.name
sys.path[:0] = [str(ROOT / "cpu"), str(ROOT / "profiler"), str(ROOT / "perf")]
import profile_api as api  # noqa: E402
import server  # noqa: E402

MAIN, PARSE, RENDER = ("main", "/planted/app.c", 9, "own"), ("parse", "/planted/app.c", 3, "own"), ("render", "/planted/app.c", 6, "own")


def fill():
    r = random.Random(4)
    with api.OVER.S.Store() as s:
        for n in range(40):
            version = "v1" if n < 20 else "v2"
            for program, more in (("app", 0.2), ("app2", 0.0)):
                noise = r.gauss(1, 0.004)
                parse, render = ((0.4 + (more if version == "v2" else 0)) * noise, 0.6 * noise)
                paths = [(round(parse * 1e9), 0, round(parse * 50), [MAIN, PARSE]), (round(render * 1e9), 0, round(render * 50), [MAIN, RENDER])]
                whole = round((parse + render) * 1e9)
                s.put(f"{program}-{n}", 1_780_000_000 + n * 600, program, version, {}, {"seconds": whole, "instructions": whole * 3, "user": whole, "system": 0},
                      {"complete": True, "wall": whole, "samples": 50}, paths, {PARSE: paths[0][0], RENDER: paths[1][0]})


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before = api.TIME["time_state"]({})
        cls.made = (Path(HOME.name) / "history.db").exists()
        fill()

    def test_empty(self):
        self.assertEqual((self.before["programs"], self.made), ([], False))
        self.assertIn("record --run", self.before["start"])

    def test_programs(self):
        got = api.TIME["time_state"]({})
        self.assertEqual({p["program"]: p["runs"] for p in got["programs"]}, {"app": 40, "app2": 40})
        one = api.TIME["time_program"]({"program": "app"})
        self.assertEqual([(v["version"], v["runs"], len(v["points"])) for v in one["versions"]], [("v1", 20, 20), ("v2", 20, 20)])
        self.assertAlmostEqual(one["versions"][1]["seconds"] / one["versions"][0]["seconds"], 1.2, delta=0.02)
        rows = {f["name"]: f for f in api.TIME["time_top"]({"program": "app", "version": "v1"})["functions"]}
        self.assertAlmostEqual(rows["parse"]["own"], 0.4, delta=0.01)
        self.assertAlmostEqual(rows["main"]["all"], 1.0, places=6)

    def test_change(self):
        d = api.TIME["time_change"]({"program": "app", "a": "v1", "b": "v2"})
        self.assertEqual([f["name"] for f in d["functions"] if f["sure"]], ["parse"], d)
        p = d["paths"]
        self.assertEqual(p["unit"], "s")
        self.assertAlmostEqual(p["before"], 1.0, delta=0.02)
        self.assertAlmostEqual(p["after"], 1.2, delta=0.02)
        for s, was, now, error in p["values"]:
            name = p["frames"][p["stacks"][s][-1]][0]
            self.assertAlmostEqual(was, {"parse": 0.4, "render": 0.6}[name], delta=0.02)
            self.assertAlmostEqual(now, 0.6, delta=0.02)
            self.assertGreater(error, 0)

    def test_refused(self):
        for name, body in (("time_program", {"program": "ap"}), ("time_program", {}), ("time_change", {"program": "app", "a": "v1", "b": "v9"}), ("time_change", {"program": "app", "a": "v1", "b": "v1"}), ("time_stop", {"id": "nothing"}), ("time_stop", {"id": ""})):
            with self.assertRaises(api.Refused, msg=(name, body)):
                api.TIME[name](body)

    def test_guarded(self):
        self.assertTrue(server.PAGES["profile"][1]["time_stop"].guarded)
        self.assertFalse(getattr(server.PAGES["profile"][1]["time_change"], "guarded", False))


if __name__ == "__main__":
    unittest.main()
