"""What to do next, goals and attempts, with the toy hardware of test_front.py. No network."""
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_front as front  # noqa: E402
import attempts  # noqa: E402
import cli  # noqa: E402
import reach  # noqa: E402
import record  # noqa: E402

WHY = ("--held-by", "the adder", "--evidence", "0", *(x for k in ("algorithm", "layout", "vectors", "threads", "compiler") for x in ("--not-tried", f"{k}=the toy has none")))
CHECK = f"{sys.executable} check.py"
M = {"name": "wall time", "unit": "s", "value": 1.0, "low": 0.9, "high": 1.1, "samples": 5, "source": "measured"}


class Loop(front.Front):
    def setUp(self):
        super().setUp()
        self.work = self.dir / "work"
        self.work.mkdir()
        self.file = self.work / "sum.toy"
        self.file.write_text(front.SOURCE)
        (self.work / "check.py").write_text("import sys\nsys.exit('sum is gone' if 'total +=' not in open('sum.toy').read() else 0)\n")
        self.addCleanup(os.chdir, os.getcwd())

    def go(self, *args):
        code, out, err = self.run_cli(*args, "--json")
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def refused(self, *args):
        code, out, err = self.run_cli(*args)
        self.assertEqual((code, out), (1, ""), out)
        return " ".join(err.split())

    def begin(self, *more):
        return self.go("optimize", f"{self.file}:sum", "--check", CHECK, *more)


class NextTest(Loop):
    def test_bottlenecks_in_order(self):
        self.run_cli("why", f"{self.file}:sum")
        got = self.go("next")
        rows = got["next"]
        self.assertEqual([r["id"] for r in rows], ["dependency", "compute", "unexplained"])
        top = rows[0]
        self.assertAlmostEqual(top["at_most"]["saves"], 0.8)
        self.assertAlmostEqual(top["at_most"]["cost"], 2.0)
        self.assertAlmostEqual(top["at_most"]["times"], 5.0)
        self.assertEqual((top["name"], top["where"][0]["line"], top["unit"], top["advice"][0]["predicted"]["low"]), ("adder stall", 3, None, 0.25))
        self.assertIsNone(rows[2]["source"])
        self.assertEqual((got["lines"][0]["line"], got["lines"][0]["causes"][0]), (3, "dependency"))
        self.assertEqual((got["limits"][0]["of"], got["limits"][0]["gap"], got["limits"][0]["source"]), ("the whole run", 5.0, "modelled"))
        out = self.run_cli("next")[1]
        for want in ("arithmetic, not a prediction", "The most it can save is 80%", "unexplained: 1%", "least is 2 cycles (modelled)", "misses are not counted"):
            self.assertIn(want, out)
        self.assertTrue(all(len(x) <= 100 for x in out.splitlines()), out)

    def test_a_unit_is_named_when_it_stands_out(self):
        units = [{"id": "chip", "parent": None, "share": 1, "causes": []}] + [{"id": f"core {i}", "parent": "chip", "share": s, "causes": [{"id": "sync", "share": 0.5}]} for i, s in enumerate((0.2, 0.8))]
        self.assertEqual([attempts.unit_of(units, "sync"), attempts.unit_of(units, "tlb"), attempts.unit_of(units[:2], "sync")], ["core 1", None, None])

    def test_no_limit_is_never_made_up(self):
        self.run_cli("why", f"{self.file}:sum")
        rec = cli.find("last")["record"]
        rec.update(limit=None, moves=[])
        self.assertEqual(attempts.limits(rec), [])
        self.assertIn("Not known", "\n".join(attempts.steps_text({"next": [], "aside": [], "lines": [], "limits": []})))
        rec["moves"] = [{"from": "a", "to": "b", "bytes": 100, "busy": None, "limit": 50, "source": "measured"}, {"from": "a", "to": "b", "bytes": 1, "busy": None, "limit": None, "source": "measured"}]
        self.assertEqual([(l["value"], l["gap"]) for l in attempts.limits(rec)], [(2.0, None)])


class VerdictTest(unittest.TestCase):
    def test_the_rules(self):
        def verdict(beside=True, old=M, **new):
            return attempts.judge(old, {**M, **new}, beside)[0]
        self.assertEqual(verdict(value=0.5, low=0.4, high=0.6), "faster")
        self.assertEqual(verdict(value=2, low=1.9, high=2.1), "slower")
        self.assertEqual(verdict(value=0.5, low=0.4, high=0.95), "unclear")         # the ranges touch
        self.assertEqual(verdict(value=0.5, low=0.5, high=0.5, samples=1), "unclear")
        self.assertEqual(verdict(value=0.5, low=0.4, high=0.6, unit="ms"), "unclear")
        self.assertEqual(verdict(value=0.5, low=0.4, high=0.6, source="modelled"), "unclear")
        tight = {**M, "low": 0.999, "high": 1.001}
        self.assertEqual(verdict(old=tight, value=0.99, low=0.989, high=0.991), "unclear")     # apart, and still too small
        self.assertEqual(verdict(old=tight, value=0.95, low=0.949, high=0.951), "faster")
        self.assertEqual(verdict(False, tight, value=0.95, low=0.949, high=0.951), "unclear")   # a time from earlier needs more
        count = {**M, "unit": "instructions", "source": "simulated"}
        self.assertEqual(attempts.judge(count, {**count, "value": 0.1, "low": 0.1, "high": 0.1}, True)[0], "unclear")
        self.assertEqual(attempts.judge({**M, "value": 0, "low": 0, "high": 0}, M, True)[2], None)

    def test_instructions_stand_beside_the_cost_and_decide_nothing(self):
        def run(seconds, ran):
            return {"seconds": seconds, "memory": None, "instructions": ran}
        old, new = attempts.metric_of([run(1.0, 1000), run(1.01, 1001), run(0.99, 1000)]), attempts.metric_of([run(1.0, 500), run(1.01, 502), run(0.99, 501)])
        self.assertEqual(old["instructions"]["value"], 1000)
        w = attempts.work(old, new)
        self.assertEqual((w["ratio"], w["clear"]), (0.501, True))
        self.assertEqual(attempts.judge(old, new, True)[0], "unclear")                  # half the instructions in the same time is no gain
        slow = attempts.metric_of([run(2.0, 500), run(2.01, 502), run(1.99, 501)])
        self.assertEqual(attempts.judge(old, slow, True)[0], "slower")
        self.assertFalse(attempts.work(old, attempts.metric_of([run(1, 1001)] * 3))["clear"])
        self.assertIsNone(attempts.work(old, attempts.metric_of([run(1.0, None)] * 3)))
        self.assertIsNone(attempts.work(old, None))
        self.assertEqual(attempts.joined([old, new])["instructions"]["low"], 501)
        self.assertNotIn("instructions", attempts.joined([old, attempts.metric_of([run(1.0, None)])]))

    def test_the_spread(self):
        self.assertEqual(attempts.spread([3, 1, 2]), (2, 1, 3))
        self.assertEqual(attempts.spread([5, 1, 2, 3, 4]), (3, 1, 5))
        self.assertEqual(attempts.spread(range(1, 10)), (5, 2, 8))
        self.assertEqual(attempts.spread(range(1, 16)), (8, 4, 12))


class GoalTest(Loop):
    def test_from_start_to_finish(self):
        g = self.begin()
        self.assertEqual((g["baseline"]["metric"]["value"], g["status"], g["total"], g["stop"]["stop"]), (10, "open", None, False))
        self.assertIn("same code as the first version", self.refused("try", "nothing"))
        # broken, and faster: never a gain
        self.file.write_text("int sum() { return 0; }\n")
        g = self.go("try", "return 0", "--cause", "dependency")
        a = g["attempts"][0]
        self.assertEqual((a["verdict"], g["best"], a["check"]["passed"], a["metric"]["value"]), ("wrong", 0, False, 2.5))
        self.assertIn("sum is gone", a["why"])
        self.assertEqual(g["next"][0]["tried"], [{"n": 1, "note": "return 0", "verdict": "wrong"}])
        self.file.write_text(front.SOURCE + "// other\n")
        a = self.go("try", "a comment")["attempts"][1]
        self.assertEqual((a["verdict"], a["change"]["files"]), ("unclear", ["sum.toy"]))
        # the real one
        good = front.SOURCE.replace("slow", "quick")
        self.file.write_text(good)
        g = self.go("try", "four totals", "--cause", "dependency")
        a = g["attempts"][2]
        self.assertEqual((a["verdict"], a["ratio"]["value"], g["best"], a["against"]["n"], a["against"]["side_by_side"]), ("faster", 0.25, 3, 0, True))
        self.assertIn("+    total += a[i];  // quick", a["change"]["diff"])
        self.assertEqual(a["causes"][0], {"id": "dependency", "before": 8.0, "after": 0.5})
        self.assertEqual((Path(g["best_files"]) / "sum.toy").read_text(), good)
        self.assertEqual(g["total"]["value"], 0.25)
        # back to the slow one: slower than the best, and refused as already known
        self.file.write_text(front.SOURCE)
        self.assertIn("same code as the first version", self.refused("try", "back"))
        g = self.go("try", "back", "--again")
        self.assertEqual((g["attempts"][3]["verdict"], g["best"]), ("slower", 3))
        self.assertIn("doesn't hold the best version", self.refused("finish"))
        self.file.write_text(good)
        self.assertIn("needs an explanation", self.refused("finish"))
        g = self.go("finish", *WHY)
        self.assertEqual((g["status"], g["final"]["verdict"], g["final"]["ratio"]["value"], g["final"]["against"]["n"]), ("finished", "faster", 0.25, 0))
        self.assertEqual([f.name for f in (attempts.home() / g["id"]).iterdir()], ["goal.json"])
        self.assertIn("is finished", self.refused("try", "more", "--goal", g["id"]))
        out = self.run_cli("attempts")[1]
        self.assertTrue(out.startswith("sum.toy:sum is faster: 0.25x"), out)
        for want in ("wrong results", "no clear difference", "slower", "return 0"):
            self.assertIn(want, out)
        self.assertIn("// quick", self.run_cli("attempts", "-n", 3)[1])
        self.assertEqual(len(attempts.for_record(cli.find(g["attempts"][2]["record"]))), 1)

    def test_when_to_stop(self):
        g = self.begin()
        for i in range(3):
            self.file.write_text(front.SOURCE + f"// {i}\n")
            g = self.go("try", f"idea {i}")
        self.assertEqual((g["stop"]["stop"], g["stop"]["reason"]), (False, "stuck"))          # another kind of change, and no end
        self.assertIn("another kind of change", g["stop"]["said"])
        self.assertIn("vectors", g["stop"]["said"])
        g["attempts"][1]["verdict"] = "wrong"       # a broken version says nothing of the idea
        self.assertIsNone(attempts.stop(g, g["reach"])["reason"])

        def at(least, **more):
            limit = {"parts": [{"id": "whole", "what": "one adder", "least": least, "unit": "cycles", "count": None, "rate": None, "source": "modelled", "by": "the answer", **more}], "unknown": []}
            return attempts.stop(g, {"now": reach.reached(limit, g["baseline"]["metric"])})
        self.assertEqual((at(9.5)["stop"], at(9.5)["reason"]), (True, "near_limit"))
        self.assertFalse(at(5)["stop"])
        self.assertFalse(at(20)["stop"])                    # a limit above the cost is wrong
        self.assertFalse(at(9.5, id="latency")["stop"])     # a chain can often be broken
        self.assertFalse(at(9.5, by="stated")["stop"])      # and nobody checked this one
        self.assertEqual(attempts.stop({**g, "until": 11}, {"now": reach.reached({"parts": [], "unknown": []}, g["baseline"]["metric"])})["reason"], "target")

    def test_a_changed_check_vouches_for_nothing(self):
        self.begin()
        self.file.write_text(front.SOURCE.replace("slow", "quick"))
        (self.work / "check.py").write_text("")
        g = self.go("try", "quick")
        self.assertEqual((g["attempts"][0]["verdict"], g["best"]), ("unclear", 0))
        self.assertIn("check itself was changed", g["attempts"][0]["why"])

    def test_an_answer_that_calls_itself_unreliable(self):
        self.begin()
        self.toy(text=(front.TOY % {"ok": True, "cost": ""}).replace('"detail": "built with -O2"', '"detail": "built with -O2", "reliable": False'))
        self.file.write_text(front.SOURCE.replace("slow", "quick"))
        g = self.go("try", "quick")
        self.assertEqual((g["attempts"][0]["verdict"], g["best"]), ("unclear", 0))

    def test_an_unreliable_turn_is_run_again(self):
        self.begin()
        self.toy(text=(front.TOY % {"ok": True, "cost": ""}).replace('"detail": "built with -O2"', '"detail": "built with -O2", "reliable": before').replace(
            '    print("noise from a backend")', '    again = pathlib.Path(__file__).with_name("again"); before = again.exists(); again.touch()'))
        self.file.write_text(front.SOURCE.replace("slow", "quick"))
        a = self.go("try", "quick")["attempts"][0]
        self.assertEqual(a["verdict"], "faster")
        self.assertIn("1 of 2 turns called themselves unreliable and were left out.", a["notes"])

    def test_what_is_refused(self):
        what = f"{self.file}:sum"
        for args, want in ((["optimize"], "Name a function or a whole program"), (["optimize", what], "Say how to tell that the results are right"),
                           (["optimize", what, "--same-output"], "no output to compare"), (["optimize", what, "--check", "false"], "doesn't pass the check"),
                           (["optimize", what, "--check", "true", "--folder", self.hw], "is not in the folder"),
                           (["optimize", what, "--check", "true", "--build", "false"], "didn't build"),
                           (["optimize", "--same-output", "--run", "true"], "whether the program may run many times"),
                           (["optimize", "--once", "--same-output", "--run", "true"], "the output isn't compared"),
                           (["optimize", self.file, "--check", "true"], "Name the function"), (["try", "x"], "There is no goal yet"), (["attempts"], "There is no goal yet"), (["attempts", "zz"], "No goal matches")):
            self.assertIn(want, self.refused(*args))
        self.assertEqual(attempts.goals(), [])
        self.assertEqual(list(attempts.home().glob("*")), [])       # nothing half made is left

    def test_it_never_spends(self):
        self.toy(cost="a dollar an hour")
        self.assertIn("a dollar an hour", self.refused("optimize", f"{self.file}:sum", "--check", CHECK))
        self.assertFalse(self.ran())
        self.toy()
        self.begin()
        (self.hw / "toy" / "ran").unlink()
        self.toy(cost="a dollar an hour")
        self.file.write_text(front.SOURCE.replace("slow", "quick"))
        self.assertIn("a dollar an hour", self.refused("try", "quick"))
        self.assertFalse(self.ran())


PROGRAM = '''import sys, time
open("log.txt", "a").write("ran\\n")
time.sleep(0.25)  # wait
print("answer", 42)
'''


def program(causes, *, name="wall time", value=2.0, advice=(), lines=(), units=(), **target):
    """A saved answer about a whole program."""
    causes = [{"id": i, "share": sum(p[1] for p in parts) if isinstance(parts, list) else parts, "source": "sampled", "evidence": "; ".join(f"{p[0]} {p[1] * value:.3g} s" for p in parts) if isinstance(parts, list) else "seen",
               **({"parts": [{"name": p[0], "share": p[1], "source": "sampled", "file": p[2] if len(p) > 2 else None, "line": 7 if len(p) > 2 else None} for p in parts]} if isinstance(parts, list) else {})} for i, parts in causes.items()]
    rec = {"format": 1, "backend": "toy", "target": {"name": "Toy", "detail": "as it is", **target}, "subject": {"file": "/bin/python3.15", "function": "", "digest": "0"}, "workload": {"inputs": {}, "generated": False},
           "metric": {"name": name, "unit": "s", "value": value, "low": value, "high": value, "samples": 1, "source": "measured"}, "limit": None, "causes": causes, "unexplained": 1 - sum(c["share"] for c in causes),
           "units": list(units), "moves": [], "spans": [], "lines": list(lines), "advice": list(advice), "caveats": [], "answer": "It is slow."}
    assert not record.problems(rec), record.problems(rec)
    return {"id": "20260101-000000-abcd", "when": 1.0, "request": {"file": "/bin/python3.15", "command": ["python3", "report.py"]}, "file_sha256": None, "record": rec}


class WhatAFixCanSave(unittest.TestCase):
    PARTS = {"overhead": [("this profiler", 0.5, "/a.py"), ("importing modules", 0.1)], "launch": [("starting a process", 0.12), ("the interpreter's own start and end", 0.03)],
             "system": [("ready, but no core was free", 0.15), ("page faults", 0.06)]}
    ADVICE = [{"cause": "overhead", "try": "Import less", "predicted": None, "at_most": 0.1, "why": "It is 10%"}, {"cause": "launch", "try": "Keep a helper", "predicted": {"low": 0.88, "high": 1.0}, "why": "It is 12%"},
              {"cause": "system", "try": "Run fewer threads", "predicted": None, "at_most": 0.15, "why": "It is 15%"}]

    def test_the_profilers_own_time_is_never_a_gain(self):
        k = program(self.PARTS, name="wall time while watched", advice=self.ADVICE, lines=[{"file": "/a.py", "line": 7, "share": 0.55, "source": "sampled", "causes": [{"id": "overhead", "share": 1.0}]}])
        p = attempts.plan(k)
        self.assertAlmostEqual(p["metric"]["value"], 1.0)
        self.assertEqual([r["id"] for r in p["next"]], ["launch", "overhead", "system", "unexplained"])
        launch, overhead, system, _ = p["next"]
        self.assertAlmostEqual(overhead["at_most"]["saves"], 0.2)
        self.assertAlmostEqual(overhead["at_most"]["cost"], 0.8)
        self.assertNotIn("profiler", overhead["evidence"] + str(overhead["parts"]) + str(overhead["where"]))
        self.assertEqual((overhead["advice"][0]["about"], round(overhead["advice"][0]["at_most"]["saves"], 6)), ("importing modules", 0.2))
        self.assertAlmostEqual(p["lines"][0]["share"], 0.1)
        self.assertEqual([a["id"] for a in p["aside"]], ["profiler", "other_programs"])
        self.assertAlmostEqual(sum(r["share"] for r in p["next"]) + p["aside"][1]["share"], 1)
        self.assertEqual((system["evidence"], system["advice"]), ("page faults 0.12 s", []))
        text = " ".join(" ".join(attempts.steps_text(p)).split())
        self.assertIn("No change to it saves that", text)

    def test_a_cost_taken_without_the_profiler_stays(self):
        p = attempts.plan(program(self.PARTS))
        self.assertEqual(p["metric"]["value"], 2.0)
        self.assertAlmostEqual(p["next"][1]["at_most"]["cost"], 1.6)

    def test_each_part_has_the_ceiling_of_its_advice(self):
        launch = attempts.plan(program(self.PARTS, advice=self.ADVICE))["next"][0]
        self.assertAlmostEqual(launch["at_most"]["saves"], 0.3)
        self.assertEqual([round(x["at_most"]["saves"], 6) for x in launch["parts"]], [0.24, 0.06])
        a = launch["advice"][0]
        self.assertEqual((a["about"], round(a["at_most"]["saves"], 6), a["predicted"]), ("starting a process", 0.24, None))

    def test_no_prediction_goes_past_the_most(self):
        advice = [{"cause": "dependency", "try": "Several totals", "predicted": {"low": 0.32, "high": 0.94}, "why": "It leaves the rest"}]
        p = attempts.plan(program({"dependency": 0.5, "compute": 0.3, "scalar": 0.2}, advice=advice))
        top = p["next"][0]
        self.assertEqual((top["id"], round(top["alone"], 6), round(top["at_most"]["saves"], 6)), ("dependency", 0.5, 0.68))
        self.assertEqual([r["alone"] for r in p["next"][1:3]], [r["at_most"]["saves"] for r in p["next"][1:3]])
        self.assertIn("The most it can save is 68%", " ".join(" ".join(attempts.steps_text(p)).split()))
        self.assertIn("more than its own 50%", " ".join(" ".join(attempts.steps_text(p)).split()))

    def test_the_path_and_not_the_share(self):
        k = program({"storage": 0.6, "compute": 0.4}, advice=[{"cause": "storage", "try": "Read less", "predicted": None, "at_most": 0.15, "why": "The rest is behind other work"}])
        rows = attempts.plan(k)["next"]
        self.assertEqual([(r["id"], r["share"], r["at_most"]["saves"]) for r in rows], [("compute", 0.4, 0.4), ("storage", 0.6, 0.15)])
        self.assertEqual(rows[1]["advice"][0]["at_most"], rows[1]["at_most"])
        self.assertIn("60% of the time (sampled), 15% on the path", " ".join(" ".join(attempts.steps_text(attempts.plan(k))).split()))

    def test_waiting_for_a_core_that_the_program_itself_took(self):
        units = [{"id": f"t{i}", "kind": "thread", "parent": None, "busy": 0.5, "share": 1 / 16, "causes": [], "source": "sampled", "states": {"running": 0.5, "ready": 0.5, "blocked": 0.0, "source": "sampled"}} for i in range(16)]
        k = program({"system": [("ready, but no core was free", 0.4)], "compute": 0.6}, units=units, cores=8, advice=[{**self.ADVICE[2], "at_most": 0.4}])
        p = attempts.plan(k)
        self.assertEqual((p["next"][1]["id"], p["next"][1]["advice"][0]["try"], p["aside"]), ("system", "Run fewer threads", []))
        k["record"]["target"]["cores"] = 32
        self.assertEqual([a["id"] for a in attempts.plan(k)["aside"]], ["other_programs"])

    def test_neither_can_look_like_a_gain_in_an_attempt(self):
        t = attempts.Timing({"id": "x"}, None)
        t.kept = program(self.PARTS, name="wall time while watched")
        shares = {c["id"]: c["share"] for c in t.shares()}
        self.assertAlmostEqual(sum(shares.values()), 1)
        self.assertAlmostEqual(shares["overhead"], 0.2)
        self.assertAlmostEqual(shares["other_programs"], 0.3)

    def test_a_program_goes_by_its_command(self):
        k = program({"compute": 0.9})
        self.assertEqual(cli.where(k), "python3 report.py")


class ProgramTest(Loop):
    def setUp(self):
        super().setUp()
        text = front.TOY % {"ok": True, "cost": ""} + front.PROGRAM + "ONCE = True\n"
        text = text.replace('p = pathlib', 'import subprocess; subprocess.run(list(request.command), check=True); p = pathlib')
        self.toy(text=text)
        self.prog = self.work / "prog.py"
        self.prog.write_text(PROGRAM)
        os.chdir(self.work)
        real = attempts.once

        def once(goal, argv, where, *rest):
            """Really run, but with a time that a busy computer can't change."""
            got = real(goal, argv, where, *rest)
            return {**got, "seconds": 1.0 if "0.25" in (Path(where) / "prog.py").read_text() else 0.1}
        steady = mock.patch.object(attempts, "once", once)
        steady.start()
        self.addCleanup(steady.stop)

    def runs(self):
        return len((self.work / "log.txt").read_text().splitlines())

    def begin(self, *how):
        return self.go_run("optimize", "--on", "toy", *how, "--json", "--run", sys.executable, "prog.py")

    def go_run(self, *args):
        code, out, err = self.run_cli(*args)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def test_a_program_by_its_output(self):
        g = self.begin("--same-output", "--repeat")
        self.assertEqual((g["writes"], g["copies"], g["baseline"]["metric"]["samples"]), (["log.txt"], True, 5))
        self.prog.write_text(PROGRAM.replace("0.25", "0").replace("42", "41"))
        a = self.go("try", "no wait")["attempts"][0]
        self.assertEqual((a["verdict"], a["why"]), ("wrong", "Line 1 of the output should be 'answer 42' and is 'answer 41'."))
        self.prog.write_text("raise SystemExit('boom')")
        a = self.go("try", "broken")["attempts"][1]
        self.assertEqual((a["verdict"], a["metric"], a["check"]["passed"]), ("wrong", None, None))
        self.assertIn("boom", a["why"])
        self.prog.write_text(PROGRAM.replace("0.25", "0"))
        g = self.go("try", "no wait")
        if sys.platform == "darwin":
            self.assertGreater(g["attempts"][2]["instructions"]["before"], 1e6)
            self.assertIn("instructions", self.run_cli("attempts")[1])
        self.assertEqual((g["attempts"][2]["verdict"], g["attempts"][2]["change"]["files"]), ("faster", ["prog.py"]), g["attempts"][2])

    def test_side_effects_happen_once(self):
        g = self.begin("--check", "true", "--once")
        self.assertEqual(self.runs(), 1)
        self.assertFalse(g["copies"])
        self.prog.write_text(PROGRAM.replace("0.25", "0"))
        g = self.go("try", "no wait")
        self.assertEqual(self.runs(), 2)
        self.go("finish", "--drop")
        self.assertEqual(self.runs(), 2)

    def test_output_that_changes_by_itself(self):
        self.prog.write_text("import time; print(time.time_ns())")
        self.assertIn("gave different output", self.refused("optimize", "--on", "toy", "--same-output", "--repeat", "--run", sys.executable, "prog.py"))

    def test_a_run_that_never_ends_is_stopped(self):
        self.prog.write_text("import subprocess, sys; subprocess.run([sys.executable, '-c', 'import time; time.sleep(60)'])")
        t0 = time.monotonic()
        goal = {"subject": {"folder": str(self.work)}}
        got = attempts.once(goal, [sys.executable, "prog.py"], self.work, self.dir / "out", 0.5)
        self.assertTrue(got["late"])
        self.assertLess(time.monotonic() - t0, 10)

    def test_a_copy_runs_its_own_files(self):
        goal = {"subject": {"folder": "/a/b"}}
        self.assertEqual(attempts.moved(goal, ["x", "/a/b/c.py", "/a/bc", "/a/b"], "/copy"), ["x", "/copy/c.py", "/a/bc", "/copy"])

    def test_a_git_folder_keeps_ignored_files_out(self):
        for a in (["init", "-q"], ["add", "prog.py"]):
            subprocess.run(["git", *a], check=True, cwd=self.work)
        (self.work / ".gitignore").write_text("*.big\n")
        (self.work / "data.big").write_text("x")
        goal = {"copies": True, "writes": [], "build": None, "subject": {"file": None, "command": ["prog.py"]}}
        self.assertEqual(sorted(attempts.files(goal)), [".gitignore", "check.py", "prog.py", "sum.toy"])


class AgentTest(Loop):
    def test_the_loop_through_the_tools(self):
        c = front.Client(self)
        c.greet()
        g = c.tool("start_goal", file=str(self.file), function="sum", check=[sys.executable, "check.py"], note="less time")
        self.assertEqual((g["next"][0]["id"], g["stop"]["stop"]), ("dependency", False), g)
        self.assertEqual(c.tool("next_steps", id=g["baseline"]["record"])["next"][0]["id"], "dependency")
        self.file.write_text(front.SOURCE.replace("slow", "quick"))
        g = c.tool("try_change", note="four totals", cause="dependency")
        self.assertEqual((g["attempts"][0]["verdict"], g["best"]), ("faster", 1), g)
        self.assertNotIn("diff", json.dumps(g))
        self.assertIn("quick", c.tool("goal", attempt=1)["change"]["diff"])
        self.assertIn("held_by, evidence and not_tried", c.tool("finish_goal"))
        g = c.tool("state_limit", of="task", part="bandwidth", count=0, count_from="it reads one number")
        self.assertIsInstance(g, dict, g)
        self.assertEqual([u["id"] for u in g["reach"]["task"]["unknown"]], ["arithmetic", "latency"])
        self.assertIsNone(g["reach"]["now"]["percent"])
        g = c.tool("finish_goal", held_by="the adder", evidence=["1"], not_tried={k: "the toy has none" for k in reach.MUST})
        self.assertEqual((g["final"]["verdict"], g["end"]["how"], g["end"]["explanation"]["held_by"]), ("faster", "explained", "the adder"))
        self.assertEqual(c.tool("goal", list=True)["goals"][0]["attempts"], 1)
        self.assertIn("safe_to_repeat", c.tool("start_goal", command=["true"], check=["true"], on="toy"))
        self.assertIn("list of words", c.tool("start_goal", file=str(self.file), check=[1]))

    def test_the_page_can_rely_on_the_shape(self):
        v = attempts.view(attempts.load(attempts.home() / self.begin()["id"]))
        for k in ("id", "status", "subject", "check", "baseline", "attempts", "best", "final", "total", "next", "lines", "limits", "reach", "percent", "stop", "best_files"):
            self.assertIn(k, v)
        self.assertTrue(set(r["id"] for r in v["next"]) <= {*record.CAUSES, "unexplained"})


class EnergyTest(Loop):
    """The quick version of the toy takes a quarter of the time, and as much energy as `after` says. The slow one takes 10 J."""

    def energy(self, after):
        text = front.TOY % {"ok": True, "cost": ""}
        text = text.replace('"advice": [{', """"energy": energy.of(joules, 2.0, "measured", "simulated", "the toy", low=joules * 0.99, high=joules * 1.01, idle={"joules": 1.0, "kind": "measured", "why": "awake"},
            causes=[{"id": "compute", "joules": joules * 0.7, "kind": "modelled"}, {"id": "dependency", "joules": joules * 0.1, "kind": "modelled"}], model={"name": "toy", "error": 0.1, "tested": "nothing"},
            lines=[{"file": str(request.path), "line": 2, "joules": joules * 0.6, "kind": "modelled"}, {"file": str(request.path), "line": 3, "joules": joules * 0.1, "kind": "modelled"}]),
        "advice": [{""", 1).replace("    cost = 2.0 + wait", f"    cost = 2.0 + wait\n    import energy\n    joules = 10.0 if 'slow' in source else {after}", 1)
        self.toy(text=text)

    def change(self, *more):
        self.begin(*more)
        self.file.write_text(front.SOURCE.replace("slow", "quick"))
        return self.go("try", "four totals")

    def test_the_order_by_energy_is_another(self):
        self.energy(10.0)
        self.run_cli("why", f"{self.file}:sum")
        got = self.go("next", "--by", "energy")
        self.assertEqual([r["id"] for r in got["next"]], ["compute", "dependency", "unexplained"])
        self.assertEqual((got["next"][0]["where"][:1], got["lines"][0]["line"], got["metric"]["unit"]), ([], 2, "J"))
        self.assertAlmostEqual(got["next"][0]["at_most"]["cost"], 3.0)
        self.assertEqual((got["limits"], got["next"][1]["advice"][0]["predicted"]), ([], None))        # both were about time
        self.assertIn("awake", got["aside"][0]["said"])
        self.assertEqual(self.go("next")["next"][0]["id"], "dependency")
        out = self.run_cli("next", "--by", "energy")[1]
        self.assertIn("70% of the energy", out)
        out = self.run_cli("why", "--last")[1]
        for want in ("by cause", "by line", "of the time"):
            self.assertIn(want, out)

    def test_it_is_refused_where_it_isnt_known(self):
        self.run_cli("why", f"{self.file}:sum")
        self.assertIn("can't be ranked by energy", self.refused("next", "--by", "energy"))
        self.assertIn("can't be the goal", self.refused("optimize", f"{self.file}:sum", "--check", CHECK, "--by", "energy"))
        self.assertEqual(self.change()["attempts"][0]["energy"]["verdict"], "unknown")

    def test_faster_and_dearer_is_said(self):
        self.energy(14.0)
        g = self.change()
        a = g["attempts"][0]
        self.assertEqual((a["verdict"], a["energy"]["verdict"], a["energy"]["ratio"]["value"], g["best"]), ("faster", "more", 1.4, 1))
        self.assertIn("less time but more energy: 1.4x the energy, at 5.6x the power", a["notes"][0])
        self.assertIn("less time but more energy", self.run_cli("attempts")[1].replace("\n    ", " "))
        d = self.go("compare", g["baseline"]["record"], a["record"])
        self.assertEqual((d["verdict"], d["energy"]["verdict"]), ("faster", "more"))
        self.assertIn("less time but more energy", d["energy"]["warning"])
        self.assertEqual(self.go("finish", *WHY)["final"]["energy"]["verdict"], "more")

    def test_two_clocks(self):
        """Against an earlier run, what is missing is said. Beside each other at one clock, the counts decide, though the model's ranges touch."""
        def cost(v, wide=0.001, **more):
            return {"name": "energy", "unit": "J", "value": v, "low": v * (1 - wide), "high": v * (1 + wide), "samples": 3, "source": "estimate", **more}
        got = attempts.spent({}, cost(10.0), cost(7.0, needs="this chip's prices"), False, None)
        self.assertEqual(got["verdict"], "unclear")
        self.assertIn("To take both to one clock it needs this chip's prices.", got["why"])
        self.assertEqual(attempts.spent({}, cost(10.0, 0.2), cost(8.0, 0.2), True, None)["verdict"], "unclear")
        self.assertEqual(attempts.spent({}, cost(10.0, 0.2), cost(8.0, 0.2), True, None, (cost(8.0), cost(10.0)))["verdict"], "less")

    def test_a_goal_by_energy(self):
        self.energy(14.0)
        g = self.change("--by", "energy")
        self.assertEqual((g["attempts"][0]["verdict"], g["best"], g["next"][0]["id"]), ("more", 0, "compute"))
        self.go("finish", "--drop")
        self.file.write_text(front.SOURCE)
        self.energy(6.0)
        g = self.change("--by", "energy")
        self.assertEqual((g["attempts"][0]["verdict"], g["best"], g["total_energy"]["ratio"]["value"]), ("less", 1, 0.6))
        self.assertAlmostEqual(g["next"][0]["at_most"]["cost"], 6.0 * 0.3)
        f = self.go("finish")
        self.assertEqual((f["final"]["verdict"], f["total_energy"]["verdict"]), ("less", "less"))
        self.assertIn("0.6x the first energy", self.run_cli("attempts", f["id"])[1])

    @unittest.skipUnless(sys.platform == "darwin", "macOS counts it")
    def test_a_programs_own_energy(self):
        def run(code):
            return attempts.once({"subject": {"folder": str(self.dir)}}, [sys.executable, "-c", code], self.dir, self.dir / "out", 60)
        one = run("sum(range(3 * 10**6))")
        self.assertEqual(one["code"], 0)
        self.assertGreater(one["joules"], 0.005)
        other = f"import subprocess, sys; subprocess.run([sys.executable, '-c', 'sum(range(3 * 10**6))'])"
        self.assertIsNone(run(other)["joules"])          # most of it was another process's, which isn't in the count


if __name__ == "__main__":
    unittest.main()
