"""The shape of `energy` in a record: what is worked out, what is refused, and that records from before still load."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import energy  # noqa: E402
import record  # noqa: E402
from test_shared import GOOD  # noqa: E402

OLD = {"joules": 1.25, "fast": 1.0, "wakeups": 12, "source": "modelled", "covers": "macOS's own estimate"}
MODEL = {"name": "small loops", "error": 0.1, "tested": "6 loops it wasn't fitted on"}


def full(**more):
    return energy.of(10.0, 2.0, "estimate", "modelled", "the cores", causes=[{"id": "dependency", "joules": 6.0, "kind": "modelled"}], idle={"joules": 1.0, "kind": "modelled", "why": "its cores awake"},
                     lines=[{"file": "a.toy", "line": 3, "function": "f", "joules": 5.0, "kind": "modelled", "causes": []}], units=[{"id": "core 0", "joules": 9.0, "kind": "modelled"}], peak=7.0, model=MODEL, **more)


class EnergyTest(unittest.TestCase):
    def check(self, e):
        return record.problems({**GOOD, "energy": e})

    def test_an_old_record_still_loads(self):
        self.assertEqual(self.check(OLD), [])
        self.assertEqual(energy.kind(OLD), "modelled")
        self.assertIn("1.25 J, modelled; 80% of it on the fast cores; 12 wake-ups", energy.said(OLD)[0])

    def test_what_follows_is_worked_out(self):
        e = full()
        self.assertEqual(self.check(e), [])
        self.assertEqual((e["watts"]["average"], e["delay"], e["unexplained"]), (5.0, 20.0, 3.0))
        said = " ".join(energy.said(e))
        for x in ("10 J, the maker's own estimate; 5 W on average, 7 W at most", "10% of it is idle power", "30% of it isn't explained", "10% off on 6 loops"):
            self.assertIn(x, said)

    def test_unknown_says_what_is_needed(self):
        e = energy.unknown("a meter")
        self.assertEqual(self.check(e), [])
        self.assertEqual(energy.said(e), ["Not known here. It would take a meter."])
        self.assertTrue(self.check({**e, "needs": ""}))
        self.assertTrue(self.check({**e, "joules": 3}))

    def test_a_total_alone_is_enough(self):
        self.assertEqual(self.check(energy.of(3.0, None, "measured", "recorded", "the board")), [])

    def test_each_mistake_is_found(self):
        def bad(f):
            e = copy.deepcopy(full())
            f(e)
            return self.check(e)
        for f in (lambda e: e.update(kind="guess"), lambda e: e.update(joules=float("nan")), lambda e: e.update(unexplained=9.0), lambda e: e["causes"][0].update(id="magic"),
                  lambda e: e["lines"][0].update(kind="measured"), lambda e: e["lines"].append(e["lines"][0]), lambda e: e["lines"].append({**e["lines"][0], "line": 4, "joules": 6.0}),
                  lambda e: e["units"][0].update(id="moon"), lambda e: e["watts"].update(average=50.0), lambda e: e["watts"].update(peak=1.0), lambda e: e.update(delay=1.0),
                  lambda e: e.pop("model"), lambda e: e.update(low=11.0, high=12.0), lambda e: e.update(throttle="hot"), lambda e: e.pop("covers"), lambda e: e["idle"].pop("why")):
            self.assertTrue(bad(f), f)

    def test_units_inside_others_are_not_added_twice(self):
        e = full()
        e["units"] = [{"id": "chip", "joules": 10.0, "kind": "modelled"}, {"id": "core 0", "parent": "chip", "joules": 9.0, "kind": "modelled"}]
        self.assertEqual(self.check(e), [])

    def test_a_shared_part_can_be_more_than_the_total(self):
        self.assertEqual(self.check(full(parts=[{"name": "memory", "joules": 40.0, "kind": "estimate", "shared": True}])), [])

    def two(self, a, b, **more):
        """The verdict on 10 J at a clock against 7 J at another."""
        return [energy.of(j, 1.0, "estimate", "measured", "the cores", low=j * 0.999, high=j * 1.001, clock={"hz": hz, "most": None, "kind": "measured"}, **more) for j, hz in (a, b)]

    def test_two_clocks_without_prices_say_what_is_missing(self):
        got = energy.compare(*self.two((10.0, 3.6e9), (7.0, 2.2e9), steady_needs="this chip's prices"))
        self.assertEqual(got["verdict"], "unclear")
        self.assertIn("To take both to one clock it needs this chip's prices.", got["why"])

    def test_at_one_clock_the_counts_are_compared_not_the_model(self):
        wide = {"joules": 10.0, "low": 8.0, "high": 12.0, "hz": 3e9, "kind": "modelled"}
        self.assertEqual(energy.compare(*self.two((10.0, 3.6e9), (8.5, 3.65e9), steady=wide))["verdict"], "less")
        self.assertEqual(energy.compare(*self.two((10.0, 3.6e9), (9.3, 3.6e9), steady=wide))["verdict"], "unclear")       # a repeat can differ that much
        self.assertEqual(energy.compare(*self.two((10.0, 3.6e9), (9.0, 2.2e9), steady=wide))["verdict"], "unclear")


if __name__ == "__main__":
    unittest.main()
