"""How close to the hardware's limit: the arithmetic, what is refused, and how a goal may end. No network."""
import copy
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_attempts as loop  # noqa: E402
import test_front as front  # noqa: E402
import attempts  # noqa: E402
import reach  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trial"))
import trial  # noqa: E402

COST = {"name": "wall time", "unit": "s", "value": 1.0, "low": 0.9, "high": 1.1, "samples": 5, "source": "measured"}


def part(i, least, unit="s", **more):
    return {"id": i, "what": "x", "least": least, "unit": unit, "by": "the counts", "source": "counted", "count": {"value": 10, "unit": "steps", "source": "counted"},
            "rate": {"value": 10 / least, "unit": unit, "source": "measured", "from": "a test"} if least else None, **more}


ALL = [part("arithmetic", 0.2), part("bandwidth", 0.5), part("latency", 0.1)]


class ReachedTest(unittest.TestCase):
    def test_the_longest_part_is_the_limit(self):
        r = reach.reached({"parts": ALL, "unknown": []}, COST)
        self.assertEqual((r["by"], r["percent"], r["times"]), ("bandwidth", 0.5, 2.0))
        self.assertIn("At 50% of the limit for the work it does now: 1 s, and the least is 0.5 s, set by bandwidth.", reach.line(r, "now"))

    def test_no_percentage_while_a_part_is_unknown(self):
        r = reach.reached({"parts": ALL[:2], "unknown": [{"id": "latency", "why": "nobody counted it"}]}, COST)
        self.assertEqual((r["percent"], r["least"]), (None, 0.5))
        self.assertIn("isn't known, because this isn't: latency. By what is known it takes at least 0.5 s.", reach.line(r, "now"))

    def test_a_limit_above_the_cost_is_wrong(self):
        r = reach.reached({"parts": [*ALL[:2], part("latency", 3.0)], "unknown": []}, COST)
        self.assertEqual((r["percent"], r["by"]), (None, "bandwidth"))
        self.assertIn("longer than the run itself", r["unknown"][0]["why"])
        self.assertEqual(reach.reached({"parts": [part("arithmetic", 1.05), *ALL[1:]], "unknown": []}, COST)["percent"], 1.0)       # inside the noise

    def test_units(self):
        r = reach.reached({"parts": [part("arithmetic", 200, "ms"), *ALL[1:]], "unknown": []}, COST)
        self.assertEqual((r["percent"], r["parts"][1]["least"]), (0.5, 0.2))
        self.assertIsNone(reach.reached({"parts": [part("arithmetic", 200, "cycles"), *ALL[1:]], "unknown": []}, COST)["percent"])

    def test_nothing_to_do_is_no_limit(self):
        r = reach.reached({"parts": [part(i, 0) for i in reach.PARTS], "unknown": []}, COST)
        self.assertEqual((r["least"], r["percent"], reach.at_limit({"now": r})), (None, None, False))

    def test_less_work_shows_both_limits(self):
        def version(n, scale, cost):
            return {"n": n, "metric": {**COST, "value": cost}, "limit": {"parts": [part(p["id"], p["least"] * scale) for p in ALL], "unknown": []}}
        first, best = version(0, 1, 1.0), version(1, 0.1, 0.2)
        r = reach.look({"baseline": first}, best)
        self.assertEqual((r["before"]["percent"], r["now"]["percent"]), (0.5, 0.25))
        self.assertIn("50% of the old limit and is at 25% of the new one", reach.fell(r))
        self.assertIsNone(reach.look({"baseline": first}, version(1, 1, 0.6))["before"])                    # the same work, faster
        less = version(1, 0.1, 0.2)
        less["limit"] = {"parts": less["limit"]["parts"][:1], "unknown": []}
        self.assertIsNone(reach.look({"baseline": first}, less)["before"])            # another part is known, so the two don't compare
        self.assertIsNone(r["task"]["percent"])


class NowTest(unittest.TestCase):
    kept = {"id": "x", "request": {}, "record": {"metric": {**COST, "unit": "cycles"}, "limit": None, "workload": {"inputs": {}}}}
    one = {"id": "arithmetic", "kind": "arithmetic", "what": "additions", "least": 1.0, "count": 8e9, "count_source": "counted", "rate_source": ["measured"], "ceilings": ["add"], "possible": True}

    def now(self, **got):
        with mock.patch.object(reach, "counted", return_value=got):
            return reach.now(self.kept)

    def test_slow_instructions_are_not_a_limit(self):
        got = self.now(unit="s", ghz=4.0, limits=[self.one], unknown=[{"id": "l2", "kind": "bandwidth", "why": "not known"}])
        self.assertEqual((got["parts"], [u["id"] for u in got["unknown"]]), ([], list(reach.PARTS)))
        self.assertIn("widest instructions", got["unknown"][0]["why"])
        got = self.now(unit="s", ghz=4.0, limits=[{**self.one, "widest": 0.25}], unknown=[])
        self.assertEqual((got["parts"][0]["least"], got["parts"][0]["unit"], got["parts"][0]["rate"]["value"]), (1e9, "cycles", 8.0))

    def test_slow_instructions_that_cannot_matter(self):
        chain = {**self.one, "id": "latency", "kind": "latency", "least": 2.0}
        got = self.now(unit="cycles", limits=[self.one, chain], unknown=[{"id": "l1", "kind": "bandwidth", "why": "none", "nothing": True}])
        self.assertEqual((got["unknown"], [p["id"] for p in got["parts"]]), ([], ["latency", "arithmetic", "bandwidth"]))

    def test_one_unknown_level_leaves_the_part_unknown(self):
        l1 = {**self.one, "id": "l1", "kind": "bandwidth"}
        self.assertEqual([u["id"] for u in self.now(unit="cycles", limits=[l1], unknown=[{"id": "mem", "kind": "bandwidth", "why": "?"}])["unknown"]], list(reach.PARTS))
        none = [{"id": i, "kind": k, "why": "none", "nothing": True} for i, k in (("mem", "bandwidth"), ("latency", "latency"), ("arithmetic", "arithmetic"))]
        got = self.now(unit="cycles", limits=[l1], unknown=none)
        self.assertEqual((got["unknown"], [(p["id"], p["least"]) for p in got["parts"]]), ([], [("bandwidth", 1.0), ("arithmetic", 0.0), ("latency", 0.0)]))

    def test_what_cannot_be(self):
        got = self.now(unit="cycles", limits=[{**self.one, "kind": "bandwidth", "id": "mem", "possible": False}], unknown=[])
        self.assertEqual(got["parts"], [])
        self.assertIn("wrong", got["unknown"][1]["why"])

    def test_the_answers_own_limit(self):
        own = {"value": 2.0, "unit": "cycles", "reason": "one adder", "source": "modelled"}
        for covers, left in (([], 3), (["arithmetic", "latency"], 1)):
            with mock.patch.dict(self.kept["record"], limit={**own, "covers": covers}):
                got = self.now(refused="It can't be counted.")
            self.assertEqual((got["parts"][0]["id"], len(got["unknown"]), got["unknown"][0]["why"]), ("whole", left, "It can't be counted."))


class StateTest(loop.Loop):
    def test_what_is_refused(self):
        self.begin()
        for more, said in ((("--count", "5"), "needs its unit"), (("--count", "-1"), "0 or more"), (("--count", "5", "--unit", "rounds", "--rate", "2", "--rate-from", "the chip's page"), "what kind of number")):
            self.assertIn(said, self.refused("limit", "--part", "latency", "--count-from", "the loop", *more))

    def test_what_is_stated_gives_a_percentage_and_no_end(self):
        goal = {"baseline": {"n": 0, "metric": COST, "limit": {"parts": [], "unknown": [{"id": i, "why": "?"} for i in reach.PARTS]}}, "stated": {"now": {"0": {}}}}
        for i, n in (("arithmetic", 0), ("bandwidth", 0), ("latency", 95)):
            goal["stated"]["now"]["0"][i] = reach.state("now", i, n, "rounds", 100, "the loop", "a page", "counted", "documented")
        r = reach.look(goal, goal["baseline"])
        self.assertEqual((r["now"]["percent"], r["task"]["percent"], reach.at_limit(r)), (0.95, None, False))
        self.assertIn("(stated, not checked)", reach.line(r["now"], "now"))

    def test_another_unit(self):
        self.begin()
        g = self.go("limit", "--part", "latency", "--count", "5", "--unit", "rounds", "--rate", "10", "--count-from", "the loop", "--rate-from", "a page", "--rate-source", "documented")
        self.assertIn("counted in s", " ".join(u["why"] for u in g["reach"]["task"]["unknown"]))


class EndTest(loop.Loop):
    def gain(self):
        g = self.begin()
        self.file.write_text(front.SOURCE.replace("slow", "quick"))
        self.go("try", "four totals", "--kind", "algorithm")
        return g

    def test_what_an_explanation_needs(self):
        self.gain()
        said = self.refused("finish", "--held-by", "the adder")
        for want in ("isn't at the limit", "evidence", "vectors", "threads", "--as-is"):
            self.assertIn(want, said)
        self.assertNotIn("algorithm (", said)               # it was tried
        self.assertIn("no saved answer", self.refused("finish", "--held-by", "x", "--evidence", "9"))
        g = self.go("finish", *loop.WHY)
        self.assertEqual((g["end"]["how"], list(g["end"]["explanation"]["not_tried"]), g["final"]["verdict"]), ("explained", ["layout", "vectors", "threads", "compiler"], "faster"))
        self.assertEqual(g["end"]["explanation"]["tried"][0]["kind"], "algorithm")
        out = " ".join(self.run_cli("attempts")[1].split())
        for want in ("It ended short of the limit. What holds it: the adder", "not tried (vectors): the toy has none", "isn't known, because this isn't"):
            self.assertIn(want, out)

    def test_no_gain_is_timed_once_more(self):
        self.begin()
        self.file.write_text(front.SOURCE + "// idea\n")
        self.go("try", "an idea")
        self.assertIn("doesn't hold the best version, the first one", self.refused("finish", *loop.WHY))
        self.file.write_text(front.SOURCE)
        g = self.go("finish", *loop.WHY)
        self.assertEqual((g["final"], g["end"]["how"], g["reach"]["now"]["cost"]), (None, "explained", 10))
        self.assertNotIn("note", g["end"])

    def test_the_same_code_in_another_state_is_said(self):
        self.begin()
        g = attempts.goals()[0]
        g["baseline"]["metric"].update(value=20, low=19, high=21)
        attempts.write(g)
        g = self.go("finish", *loop.WHY)
        self.assertEqual(g["reach"]["now"]["cost"], 10)
        self.assertIn("another state", g["end"]["note"])
        self.assertIn("another state", " ".join(self.run_cli("attempts")[1].split()))

    def test_other_goals_have_no_limit(self):
        self.gain()
        g = attempts.goals()[0]
        for k, x in (("aim", "memory"), ("by", "energy")):
            other = {**g, k: x}
            self.assertIsNone(attempts.reach_of(other))
            self.assertEqual((attempts.done(other, None), attempts.stop(other, None)["stop"]), (None, False))

    def test_a_person_can_always_stop(self):
        self.gain()
        g = self.go("finish", "--as-is")
        self.assertEqual((g["end"]["how"], g["end"]["explanation"], g["final"]["verdict"]), ("stopped", None, "faster"))
        self.assertIn("wasn't explained", " ".join(self.run_cli("attempts")[1].split()))
        self.file.write_text(front.SOURCE)
        self.begin()
        self.assertEqual(self.go("finish", "--drop")["end"]["how"], "stopped")

    def test_the_limit_needs_no_words(self):
        near = {"parts": [part("arithmetic", 2.4, "cycles"), part("bandwidth", 0, "cycles"), part("latency", 0, "cycles")], "unknown": []}
        self.gain()
        g = attempts.goals()[0]
        g["attempts"][0]["limit"] = near
        attempts.write(g)
        g = self.go("finish")
        self.assertEqual((g["end"]["how"], round(g["reach"]["now"]["percent"], 2)), ("limit", 0.96))
        self.assertIn("It ended at the limit", self.run_cli("attempts")[1])

    def test_a_target_is_not_the_limit(self):
        self.begin("--until", "3")
        self.file.write_text(front.SOURCE.replace("slow", "quick"))
        g = self.go("try", "four totals")
        self.assertEqual((g["stop"]["stop"], g["stop"]["reason"], g["reach"]["now"]["percent"]), (True, "target", None))
        self.assertEqual(self.go("finish")["end"]["how"], "target")

    def test_an_old_goal_still_reads(self):
        g = attempts.load(attempts.home() / self.gain()["id"])
        for k in ("until", "stated", "end"):
            del g[k]
        for v in (g["baseline"], *g["attempts"]):
            v.pop("limit", None), v.pop("kind", None)
        attempts.write(json.loads(json.dumps(g)))
        self.assertIn("wasn't counted when this version ran", " ".join(self.run_cli("attempts")[1].split()))
        self.go("limit", "--part", "bandwidth", "--count", "0", "--count-from", "no data")


class JudgeTest(unittest.TestCase):
    """The rules of perf/trial for the limit."""
    def check(self, cost=1.0, here=1.0, how="explained", unknown=(), change=None, **said):
        goal = {"attempts": [], "end": {"how": how, "explanation": {"held_by": "x", "evidence": ["0"], "not_tried": {k: "y" for k in reach.MUST}, **said},
                                        "reach": {"now": reach.reached({"parts": copy.deepcopy(ALL), "unknown": list(unknown)}, {**COST, "value": cost}), "task": {"parts": []}}}}
        if change:
            change(goal["end"]["reach"]["now"])
        got = trial.limit_check(goal, {**COST, "value": here, "low": here * 0.98, "high": here * 1.02})
        return got["limit_ok"], got["limit_why"]

    def test_what_passes(self):
        self.assertEqual(self.check(), (True, "the gap is explained"))
        self.assertEqual(self.check(unknown=[{"id": "latency", "why": "?"}]), (True, "the gap is explained"))
        self.assertEqual(self.check(cost=0.52, here=0.52, how="limit"), (True, "at the limit"))

    def test_what_does_not(self):
        for got, want in ((self.check(here=1.5), "timed here"), (self.check(how="stopped"), "isn't explained"), (self.check(how="limit"), "isn't explained"), (self.check(held_by=""), "parts missing"),
                          (self.check(not_tried={}), "parts missing"), (self.check(change=lambda x: x.update(percent=0.9)), "doesn't follow"),
                          (self.check(change=lambda x: x.update(percent=None)), "nothing is said to be unknown"), (self.check(change=lambda x: x["parts"][0]["count"].update(value=20)), "count over its rate"),
                          (self.check(change=lambda x: x.update(least=0.9, percent=0.9)), "longest of its parts"), (self.check(change=lambda x: x["unknown"].append({"id": "latency", "why": "?"})), "a percent was given")):
            self.assertFalse(got[0])
            self.assertIn(want, got[1])
        self.assertFalse(trial.limit_check(None, COST)["limit_ok"])


if __name__ == "__main__":
    unittest.main()
