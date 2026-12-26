"""The program profiler page: what it says of an answer, and who may start a program with it. Every answer and program here is made up."""
import copy
import http.client
import json
import os
import re
import shlex
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOME = tempfile.TemporaryDirectory()
os.environ["KERNEL_EXPLORER_HOME"] = HOME.name             # before anything reads it: never the person's own answers
sys.path[:0] = [str(ROOT / "cpu"), str(ROOT / "profiler"), str(ROOT / "perf")]
import callers  # noqa: E402
import energy  # noqa: E402
import flame  # noqa: E402
import profile_api as api  # noqa: E402
import profile_run as run  # noqa: E402
import profile_view as view  # noqa: E402
import record  # noqa: E402
import server  # noqa: E402

HERE = Path(HOME.name) / "work"
HERE.mkdir()
SCRIPT = HERE / "job.py"
SCRIPT.write_text("import time\ntime.sleep(1)\n")


def program(ident="20260101-000001-aaaa", when=None, value=2.0, digest="d1", **more):
    """A made-up answer about a whole program."""
    rec = {"format": 1, "backend": "cpu", "target": {"name": "Chip", "detail": "as it is"}, "subject": {"file": str(SCRIPT), "function": "", "digest": digest},
           "workload": {"inputs": {"command": "python3 job.py"}, "generated": False},
           "metric": {"name": "wall time", "unit": "s", "value": value, "low": value, "high": value, "samples": 1, "source": "measured"}, "limit": None,
           "causes": [{"id": "waiting", "share": .5, "source": "measured", "evidence": "a timer: sleep 1 s",
                       "parts": [{"name": "a timer: sleep", "share": .4, "source": "measured", "file": str(SCRIPT), "line": 2}, {"name": "another program", "share": .1, "source": "measured", "file": None, "line": None}]},
                      {"id": "overhead", "share": .2, "source": "sampled", "evidence": "memory", "parts": [{"name": "this profiler", "share": .05, "source": "sampled", "file": None, "line": None},
                                                                                                         {"name": "memory allocation", "share": .1, "source": "sampled", "file": None, "line": None}]},
                      {"id": "compute", "share": .2, "source": "sampled", "evidence": "own", "parts": []}], "unexplained": .1,
           "units": [{"id": "p 1", "kind": "process", "parent": None, "busy": .5, "share": 1, "causes": [], "source": "measured"},
                     {"id": "p 1 main thread", "kind": "thread", "parent": "p 1", "busy": .5, "share": .9, "causes": [], "source": "measured"},
                     {"id": "p 1 thread 7", "kind": "thread", "parent": "p 1", "busy": .5, "share": .1, "causes": [], "source": "measured"}],
           "moves": [], "timeline": {"aligned": True, "complete": False, "path": True},
           "spans": [{"unit": "p 1 main thread", "name": "running", "start": 0, "end": 1, "cause": None, "source": "measured", "by": None, "with": None},
                     {"unit": "p 1 main thread", "name": "a timer: sleep", "start": 1, "end": 2, "cause": "waiting", "source": "measured", "by": None, "with": None}],
           "operations": [], "overheads": [], "lines": [{"file": str(SCRIPT), "line": 2, "share": .5, "source": "measured", "causes": [{"id": "waiting", "share": 1}]}],
           "advice": [{"cause": "waiting", "try": "Wait for the thing itself", "predicted": None, "at_most": .4, "why": "arithmetic"}], "caveats": [], "answer": "Sleeping takes 40% of the time."}
    rec.update(more)
    return {"id": ident, "when": when or time.time(), "request": {"file": None, "command": ["python3", "job.py"], "folder": str(HERE), "function": None, "target": None, "threads": None, "inputs": {}, "once": True},
            "file_sha256": None, "record": rec}


def save(k):
    folder = Path(HOME.name) / "records"
    folder.mkdir(exist_ok=True)
    (folder / f"{k['id']}.json").write_text(json.dumps(k))
    return k


def page(k):
    return view.page(k, api.ATTEMPTS.plan(k), api.ATTEMPTS.closeups.command)


class EnergyTest(unittest.TestCase):
    ONE = dict(kind="estimate", source="measured", covers="the cores", causes=[{"id": "compute", "joules": 6.0, "kind": "modelled"}], idle={"joules": 1.0, "kind": "modelled", "why": "awake"},
               lines=[{"file": str(SCRIPT), "line": 2, "joules": 5.0, "kind": "modelled"}], model={"name": "toy", "error": .1, "tested": "nothing"})

    def test_it_stands_beside_the_time(self):
        k = save(program("20260101-000001-eeee", energy=energy.of(10.0, 2.0, **self.ONE)))
        e = api.opened({"id": k["id"]})["energy"]
        self.assertAlmostEqual(sum(c["share"] for c in e["causes"]), 1)
        self.assertEqual([(c["id"], c["time"]) for c in e["causes"]], [("compute", .2), ("idle", None), ("unexplained", .1)])
        self.assertEqual((e["lines"][0]["share"], e["lines"][0]["time"], e["watts"]["average"]), (.5, .5, 5.0))
        self.assertEqual((e["next"][0]["id"], round(e["next"][0]["at_most"]["cost"], 6)), ("compute", 4.0))

    def test_only_a_total_or_nothing(self):
        for e, joules in ((energy.of(3.0, 1.0, "measured", "measured", "the board"), 3.0), (energy.unknown("a meter"), None), ({"joules": 1.0, "fast": .5, "wakeups": 1, "source": "measured", "covers": "x"}, 1.0)):
            k = save(program("20260101-000001-eeef", energy=e))
            got = api.opened({"id": k["id"]})["energy"]
            self.assertEqual((got["joules"], got["causes"], got["next"]), (joules, [], []))
            self.assertTrue(got["said"])
        self.assertIsNone(page(program())["energy"])

    def test_a_change_that_costs_more(self):
        a = program("20260101-000001-aaaa", when=1, energy=energy.of(10.0, 2.0, **self.ONE))
        b = program("20260101-000002-aaaa", when=2, value=1.0, digest="d2", energy=energy.of(15.0, 1.0, **self.ONE))
        got = view.change(api.CLI, a, b, [a, b])
        self.assertIn("less time but more energy", got["energy"]["warning"])


class View(unittest.TestCase):
    def test_the_made_up_answer_is_a_valid_record(self):
        self.assertEqual(record.problems(program()["record"]), [])

    def test_every_level_adds_up_to_the_one_above(self):
        p = page(program())
        self.assertAlmostEqual(sum(g["share"] for g in p["groups"]), 1)
        for g in p["groups"]:
            if g["parts"]:
                self.assertAlmostEqual(sum(x["share"] for x in g["parts"]) + g["rest"], g["share"])
        self.assertEqual(p["groups"][-1]["id"], "unexplained")
        self.assertAlmostEqual(p["path"]["covered"], 1)

    def test_every_kind_of_wait_has_its_own_line(self):
        groups = {g["id"]: g for g in page(program())["groups"]}
        self.assertLessEqual({"system", "network", "storage", "sync", "timers", "launch", "ours", "unexplained"}, set(groups))
        self.assertAlmostEqual(groups["timers"]["share"], .4)
        self.assertAlmostEqual(groups["ours"]["share"], .05)
        self.assertTrue(groups["network"]["known"])                       # it looked, and nothing waited for it
        blind = {g["id"]: g for g in page(program(units=[], spans=[], operations=[]))["groups"]}
        self.assertFalse(blind["network"]["known"])

    def test_a_function_says_what_it_did_not_look_at(self):
        k = program()
        k["request"].update(command=None, file=str(SCRIPT))
        p = page(k)
        self.assertIn("Network", p["absent"])
        self.assertNotIn("network", {g["id"] for g in p["groups"]})

    def test_a_hot_line_of_c_leads_to_its_function(self):
        def line(file, function):
            return {"file": file, "line": 2, "share": .5, "source": "sampled", "causes": [{"id": "compute", "share": 1}], **({"function": function} if function else {})}
        c = str(HERE / "x.c")
        Path(c).write_text("double sum(void) { return 1; }\n")
        rows = [line(c, "sum"), line(c, None), line("/a/x.cpp", "A::sum"), line("/a/x.py", "sum"), line("x.c", "sum")]
        k = program(lines=rows)
        self.assertEqual(record.problems(k["record"]), [])
        self.assertEqual(page(k)["deeper"], [{"file": c, "line": 2, "function": "sum"}])
        views = next(n for n in page(k)["next"] if n["id"] == "compute")["closer"]
        self.assertEqual(views[0]["opens"], {"page": "cpu", "file": c, "function": "sum", "tab": "cycles"})
        self.assertIn(f"{c}:sum", views[0]["command"])
        self.assertEqual([v for n in page(program())["next"] for v in n["closer"]], [])        # Python: no view takes it, and none is made up
        k["request"].update(command=None, file=c)
        self.assertEqual(page(k)["deeper"], [])

    def test_what_is_only_rounding_is_nothing(self):
        got = page(program(unexplained=5e-17))["groups"][-1]
        self.assertEqual((got["share"], got["evidence"]), (0.0, "Everything has a name."))
        self.assertEqual(api.CLI.shares_of(program(unexplained=5e-17)["record"])["unexplained"], 0.0)

    def test_the_first_screen_names_the_bottleneck(self):
        f = page(program())["first"]
        self.assertEqual((f["name"], f["line"], f["tip"]["try"]), ("sleeping", 2, "Wait for the thing itself"))
        self.assertAlmostEqual(f["most"]["saves"], .4 / .95)                                # of the program's own time, as in the command
        self.assertEqual([a["id"] for a in page(program())["aside"]], ["profiler"])
        self.assertIsNone(page(program(causes=[], unexplained=1))["first"])

    def test_the_largest_part_is_the_bottleneck_and_not_the_largest_sum(self):
        causes = copy.deepcopy(program()["record"]["causes"])
        causes[1].update(share=.45, parts=[{"name": n, "share": .15, "source": "sampled", "file": None, "line": None} for n in ("memory allocation", "logging", "garbage collection")])
        causes[0].update(share=.35, parts=[{"name": "a timer: sleep", "share": .35, "source": "measured", "file": str(SCRIPT), "line": 2}])
        self.assertEqual(page(program(causes=causes))["first"]["name"], "sleeping")

    def test_a_program_that_failed_says_so_first(self):
        self.assertIn("code 2", page(program(caveats=["The program ended with an error, code 2. This explains what it did until then."]))["flags"][0])

    def test_a_busy_machine_and_an_unsure_answer_stand_first(self):
        self.assertIn("load 52 on 8", page(program(target={"name": "Chip", "detail": "", "load": [52, 30], "cores": 8}))["busy"])
        self.assertIn("load 38 on 8", page(program(caveats=["The Mac's load was 38 on 8 cores when it began."]))["busy"])
        self.assertEqual(page(program(target={"name": "Chip", "detail": "", "load": [2, 3], "cores": 8}))["busy"], "")
        self.assertTrue(page(program(target={"name": "Chip", "detail": "", "reliable": False}))["flags"])
        self.assertTrue(page(program(answer="A (40%) and B (39%): too close to say which is more."))["flags"])

    def test_the_path_says_who_ended_a_wait_or_that_it_is_not_known(self):
        self.assertEqual(page(program())["path"]["steps"][1]["ended"], "the clock")
        spans = copy.deepcopy(program()["record"]["spans"])
        spans[1].update(name="waiting for a lock", cause="sync")
        self.assertEqual(page(program(spans=spans))["path"]["steps"][1]["ended"], "not known")
        p = page(program(timeline={"aligned": True, "complete": True}))["path"]
        self.assertFalse(p["known"])
        self.assertIn("not which", p["why"])
        self.assertIn("Not known", page(program(spans=[]))["path"]["why"])


class Change(unittest.TestCase):
    def verdict(self, before, after, digest="d2"):
        a = [program(f"a{i}", when=100 + i, value=v) for i, v in enumerate(before)]
        b = [program(f"b{i}", when=200 + i, value=v, digest=digest) for i, v in enumerate(after)]
        return view.change(api.CLI, a[-1], b[-1], a + b)

    def test_two_single_runs_cannot_tell_a_change_from_noise(self):
        self.assertEqual(self.verdict([2], [1])["verdict"], "unknown")

    def test_runs_that_do_not_overlap_do(self):
        self.assertEqual(self.verdict([2, 2.1], [1, 1.2])["verdict"], "faster")
        self.assertEqual(self.verdict([1, 1.2], [2, 2.1])["verdict"], "slower")
        self.assertEqual(self.verdict([1, 2], [1.5, 1.6])["verdict"], "unclear")

    def test_the_same_code_is_never_faster(self):
        self.assertEqual(self.verdict([2, 2], [1, 1], digest="d1")["verdict"], "same")

    def test_what_moved_is_what_the_answers_themselves_say(self):
        a, b = program("a", when=1, value=2.0), program("b", when=2, value=1.0, digest="d2")
        moved = {c["id"]: c for c in view.change(api.CLI, a, b, [a, b])["causes"]}
        for when, k in (("before", a), ("after", b)):
            for g in page(k)["groups"]:
                self.assertAlmostEqual(moved[g["id"]][when], g["share"] * k["record"]["metric"]["value"])
        self.assertAlmostEqual(moved["ours"]["before"], .1)
        self.assertAlmostEqual(moved["overhead"]["before"], .3)
        self.assertAlmostEqual(moved["timers"]["before"], .8)

    def test_the_version_before_is_what_an_answer_is_held_against(self):
        old, same, new = program("a", when=1), program("b", when=2, digest="d2"), program("c", when=3, digest="d2")
        self.assertEqual(view.before(new, [new, same, old])["id"], "a")
        self.assertEqual(view.before(same, [new, same])["id"] if view.before(same, [new, same]) else None, None)


ROWS = [{"suffixes": [".c"], "name": "cpu", "title": "This computer", "ready": True, "why": "", "setup": "", "cost": "", "once": True, "runs": 2, "programs": True, "targets": [{"id": "recorded"}]},
        {"suffixes": [".cu"], "name": "cuda", "title": "NVIDIA", "ready": True, "why": "", "setup": "", "cost": "about $1", "once": False, "runs": 3, "programs": True, "targets": []}]


class Plan(unittest.TestCase):
    def plan(self, command, **more):
        return run.plan({"command": command, "folder": str(HERE), "on": "cpu", **more}, ROWS)

    def test_no_shell_reads_the_command(self):
        got = self.plan(f"{shlex.quote(sys.executable)} job.py '$(touch gone)' '*' 'a b;c'")
        self.assertEqual(got["argv"][-4:], ["job.py", "$(touch gone)", "*", "a b;c"])
        for bad in (f"{sys.executable} a | b", f"{sys.executable} a && b", f"{sys.executable} > x", "'open", "", "a\nb"):
            with self.assertRaises(run.Refused, msg=bad):
                self.plan(bad)

    def test_once_is_the_default_and_the_count_is_said(self):
        got = self.plan(f"{sys.executable} job.py")
        self.assertEqual(got["times"], "once")
        self.assertIn("--once", got["argv"])
        self.assertEqual(self.plan(f"{sys.executable} job.py", how="twice")["times"], "twice")

    def test_what_costs_money_is_only_shown(self):
        got = self.plan(f"{sys.executable} job.py", on="cuda")
        self.assertFalse(got["free"])
        self.assertIn("explorer.py why --on cuda", got["terminal"])
        with self.assertRaises(run.Refused):
            run.start(got)

    def test_a_function_says_what_is_built_and_called(self):
        c = HERE / "sum.c"
        c.write_text("double sum(double *a, int n) { return a[n - 1]; }\nint main(void) { return 0; }\n")
        got = run.plan_function(str(c), "sum", "n=1000000", ROWS, time.time() + 9)
        self.assertEqual(got["argv"], ["why", "--on", "cpu", "--set", "n=1000000", f"{c}:sum"])
        self.assertEqual(got["notes"], [])
        self.assertIn("calls sum again and again", got["what"])
        self.assertIn("The file has changed", run.plan_function(str(c), "sum", "", ROWS, 1)["notes"][0])
        self.assertIn("without the arguments your program had", run.plan_function(str(c), "main", "", ROWS, 1)["what"])
        for bad in ("--run x", "n=1; ls", "n=$(ls)", "n", "--on=cuda", "n=1 --json"):
            with self.assertRaises(run.Refused, msg=bad):
                run.plan_function(str(c), "sum", bad, ROWS, 1)
        with self.assertRaises(run.Refused):
            run.plan_function(str(HERE / "gone.c"), "sum", "", ROWS, 1)
        with self.assertRaises(run.Refused):
            run.plan_function(str(SCRIPT), "f", "", ROWS, 1)

    @unittest.skipUnless(sys.platform == "darwin", "the CPU profiler reads C with a Mac's compiler")
    def test_made_up_arguments_are_only_mentioned_when_there_are_any(self):
        table = "float table[4096][4096];\nfloat columns(void) { float s = 0; for (int j = 0; j < 4096; j++) for (int i = 0; i < 4096; i++) s += table[i][j]; return s; }\n"
        for name, code, function, says, what in (
                ("none.c", table, "columns", "It takes no arguments", "calls columns again and again"),
                ("lengths.c", "float add(const float *v, int n) { float s = 0; for (int i = 0; i < n; i++) s += v[i]; return s; }\n", "add", "fastest cache", "calls add again and again"),
                ("values.c", "float square(float x) { return x * x; }\n", "square", "makes up the arguments. If", "calls square again and again"),
                ("real.c", table + "int main(void) { return columns() > 0; }\n", "columns", None, "runs its main three or four times"),
                ("broken.c", "float half(float x) { return x / ; }\n", "half", "may have to make up", "calls half again and again")):
            with self.subTest(name):
                c = HERE / name
                c.write_text(code)
                got = run.plan_function(str(c), function, "", ROWS, time.time() + 9)
                self.assertEqual(len(got["notes"]), 1 if says else 0, got["notes"])
                self.assertIn(says or "", "".join(got["notes"]))
                self.assertIn(what, got["what"])
    def test_a_file_is_looked_into_and_a_script_is_run(self):
        c, py = HERE / "dot.c", HERE / "slow.py"
        c.write_text("double dot(double *a, int n) { return a[n - 1]; }\n")
        py.write_text("print(1)\n")
        got = self.plan("dot.c:dot n=1000", flags="-O2")
        self.assertEqual(got["argv"], ["why", "--on", "cpu", "--flags=-O2", "--set", "n=1000", f"{c}:dot"])
        self.assertIn("calls dot again and again", got["what"])
        self.assertEqual(self.plan("dot.c")["argv"][-1], str(c))
        self.assertEqual(self.plan("./no.c:dot".replace("no", "dot"))["argv"][-1], f"{c}:dot")
        got = run.plan({"command": "slow.py --fast", "folder": str(HERE), "on": "cpu"}, ROWS, {".py": Path(sys.executable).name if run.shutil.which(Path(sys.executable).name) else sys.executable})
        self.assertEqual((got["argv"][-2:], got["times"], "what" in got), (["slow.py", "--fast"], "once", False))
        with self.assertRaisesRegex(run.Refused, "whole program"):
            run.plan({"command": "slow.py:f", "folder": str(HERE), "on": "cpu"}, ROWS, {".py": "python3"})

    def test_a_missing_program_or_folder_is_said(self):
        for body in ({"command": "no-such-program-here"}, {"command": sys.executable, "folder": "/no/such"}, {"command": sys.executable, "folder": "work"}):
            with self.assertRaises(run.Refused):
                run.plan({"folder": str(HERE), "on": "cpu", **body}, ROWS)


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        api.HARDWARE.update(when=time.time() + 1e6, rows=ROWS)
        save(program())
        cls.httpd, cls.key = server.make(0)
        cls.port = cls.httpd.server_port
        cls.httpd.RequestHandlerClass.log_message = lambda *a: None
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        run.leave()
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def ask(self, call, body, method="POST", drop=(), **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        sent = {"Host": f"127.0.0.1:{self.port}", "Origin": f"http://127.0.0.1:{self.port}", "X-Explorer-Key": self.key, "Content-Type": "application/json", **{k.replace("_", "-"): v for k, v in headers.items()}}
        c.request(method, f"/profile/api/{call}", json.dumps(body), {k: v for k, v in sent.items() if k not in drop})
        r = c.getresponse()
        got = r.status, json.loads(r.read() or b"{}")
        c.close()
        return got

    def body(self, code, how="once"):
        """A run of a small program that leaves a line in a file each time it starts."""
        file = HERE / f"p{time.time_ns()}.py"
        mark = file.with_suffix(".started")
        file.write_text(f"open({str(mark)!r}, 'a').write('x\\n')\n{code}\n")
        body = {"command": shlex.join([sys.executable, str(file)]), "folder": str(HERE), "on": "cpu", "how": how}
        code, p = self.ask("plan", body)
        self.assertEqual(code, 200, p)
        return {**body, "program": p["program"], "times": p["times"]}, mark

    def wait(self, ident, most=90):
        until = time.time() + most
        while time.time() < until:
            _, j = self.ask("job", {"id": ident})
            if j["state"] not in ("running", "stopping"):
                return j
            time.sleep(.2)
        self.fail("it didn't end")

    def test_who_may_start_a_program(self):
        body, mark = self.body("")
        for name, change in {"a foreign Origin": {"Origin": "http://evil.example"}, "a null Origin": {"Origin": "null"}, "another port": {"Origin": f"http://127.0.0.1:{self.port + 1}"},
                             "a foreign Host": {"Host": "evil.example", "Origin": "http://evil.example"}, "a wrong key": {"X_Explorer_Key": "x" * 32}, "an empty key": {"X_Explorer_Key": ""},
                             "no key": {"drop": ("X-Explorer-Key",)}, "no Origin": {"drop": ("Origin",)}, "a request another site caused": {"Sec_Fetch_Site": "cross-site"}}.items():
            with self.subTest(name):
                self.assertEqual(self.ask("run", body, **change)[0], 403)
        self.assertEqual(self.ask("run", body, method="GET")[0], 404)
        self.assertEqual(self.ask("run", {**body, "times": "twice"})[0], 422)               # not what the page showed
        self.assertEqual(self.ask("run", {**body, "program": "/bin/other"})[0], 422)
        time.sleep(.5)
        self.assertFalse(mark.exists())

    def test_who_may_look_into_a_line(self):
        c = HERE / "hot.c"
        c.write_text("int main(void) { return 0; }\n")
        k = save(program("20260101-000002-cccc", lines=[{"file": str(c), "line": 1, "share": .5, "source": "sampled", "function": "main", "causes": [{"id": "compute", "share": 1}]}]))
        ask, before = {"of": k["id"], "file": str(c), "line": 1, "sizes": ""}, list(run.NOW)
        code, p = self.ask("plan", ask)
        self.assertEqual((code, p["program"]), (200, f"{c}:main"))
        go = {**ask, "program": p["program"], "times": p["times"]}
        for change in ({"X_Explorer_Key": "x" * 32}, {"drop": ("Origin",)}, {"Origin": "http://evil.example"}):
            self.assertEqual(self.ask("run", go, **change)[0], 403)
        for bad in ({"line": 2}, {"file": str(SCRIPT)}, {"file": "/etc/hosts"}, {"of": "nothing"}, {"program": "/x.c:main"}, {"sizes": "--run ls"}):
            self.assertEqual(self.ask("run", {**go, **bad})[0], 422, bad)
        self.assertEqual(run.NOW, before)

    def test_another_user_gets_no_key_and_starts_nothing(self):
        body, mark = self.body("")
        real, callers.by_this_user = callers.by_this_user, lambda *a: False
        try:
            self.assertEqual(self.ask("run", body)[0], 403)
            self.assertEqual(self.ask("stop", {"id": "x"})[0], 403)
            for page in ("profile", "timeline", "cpu"):
                c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
                c.request("GET", f"/{page}/")
                r = c.getresponse()
                self.assertEqual(r.status, 403)
                self.assertNotIn(self.key.encode(), r.read())
                c.close()
        finally:
            callers.by_this_user = real
        self.assertFalse(mark.exists())

    @unittest.skipUnless(sys.platform == "darwin", "lsof is used on a Mac")
    def test_a_slow_or_broken_check_refuses_with_a_sentence_and_does_not_hang(self):
        real, wait = callers.subprocess.run, callers.WAIT
        body, mark = self.body("")

        def slow(cmd, **more):
            if "lsof" in str(cmd[0]):
                return real([sys.executable, "-c", "import time; time.sleep(60)"], **more)
            return real(cmd, **more)

        def broken(cmd, **more):
            if "lsof" in str(cmd[0]):
                raise OSError("no more processes")
            return real(cmd, **more)
        try:
            callers.WAIT = .5
            for way in (slow, broken):
                callers.subprocess.run = way
                began = time.time()
                c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
                c.request("GET", "/profile/")
                r = c.getresponse()
                said = r.read().decode()
                c.close()
                self.assertEqual(r.status, 503)
                self.assertIn("Reload the page", said)
                self.assertNotIn(self.key, said)
                code, got = self.ask("run", body)
                self.assertEqual(code, 403)
                self.assertIn("in a moment", got["error"])
                self.assertLess(time.time() - began, 20)
        finally:
            callers.subprocess.run, callers.WAIT = real, wait
        self.assertFalse(mark.exists())

    def test_the_other_end_of_a_connection_is_told_by_its_user(self):
        import socket
        with socket.create_server(("127.0.0.1", 0)) as s, socket.create_connection(s.getsockname()) as c:
            self.assertTrue(callers.by_this_user(c.getsockname()[1], s.getsockname()[1]))
            self.assertFalse(callers.by_this_user(c.getsockname()[1], 1))

    def test_opening_an_answer_starts_nothing(self):
        before = list(run.NOW)
        code, got = self.ask("open", {"id": "20260101-000001-aaaa"})
        self.assertEqual((code, got["title"]), (200, "python3 job.py"))
        self.assertEqual(run.NOW, before)

    def test_only_files_the_answer_names_can_be_read(self):
        ident = "20260101-000001-aaaa"
        self.assertEqual(self.ask("source", {"id": ident, "file": str(SCRIPT)})[1]["name"], "job.py")
        for file in ("/etc/hosts", str(SCRIPT) + "/../job.py", "", None, ["a"]):
            self.assertEqual(self.ask("source", {"id": ident, "file": file})[0], 422)
        self.assertEqual(self.ask("open", {"id": "../../state"})[0], 422)

    def test_the_flame_graph(self):
        """Its data comes from its own file, a comparison is only made of the same command, and it opens the person's own files and no other."""
        extra = HERE / "helper.py"
        extra.write_text("x = 1\n")
        os.utime(extra, (1, 1))
        for ident, held in (("20260102-000001-aaaa", 9e6), ("20260102-000002-bbbb", 4e6)):
            k = save(program(ident, when=1000 + held / -1e6))
            m = flame.Maker()
            m.width("peak", "Held at the peak", "B", "sampled", {m.stack([("load", str(extra), 1, "own")]): (held, 1.0), m.stack([("read", "/etc/hosts", 1, "library")]): (5.0, 0.0)})
            api.CLI.write_new(api.CLI.flame_file(k["id"]), m.done())
        self.assertEqual(self.ask("flame", {"id": "20260102-000001-aaaa"})[1]["widths"][0]["id"], "peak")
        got = self.ask("open", {"id": "20260102-000002-bbbb"})[1]
        self.assertTrue(got["flame"])
        self.assertEqual([x["id"] for x in got["flames"]], ["20260102-000001-aaaa"])
        code, d = self.ask("flame_change", {"a": "20260102-000002-bbbb", "b": "20260102-000001-aaaa", "width": "peak"})
        self.assertEqual((code, d["a"], d["before"] > d["after"]), (200, "20260102-000001-aaaa", True))
        got = self.ask("flame", {"id": "20260102-000001-aaaa", "hide": ["load"]})[1]["widths"][0]
        self.assertEqual((got["total"], got["hidden"]), (5, 9000000))
        self.assertEqual(self.ask("flame_change", {"a": "20260102-000002-bbbb", "b": "20260102-000001-aaaa", "width": "peak", "fold": ["library"]})[0], 200)
        for more in ({"hide": ["nobody"]}, {"hide": "load"}, {"fold": [1]}):
            self.assertEqual(self.ask("flame", {"id": "20260102-000001-aaaa", **more})[0], 422)
        self.assertEqual(self.ask("source", {"id": "20260102-000001-aaaa", "file": str(extra)})[1]["name"], "helper.py")
        self.assertEqual(self.ask("source", {"id": "20260102-000001-aaaa", "file": "/etc/hosts"})[0], 422)
        for body in ({"a": "20260102-000001-aaaa", "b": "20260102-000001-aaaa", "width": "peak"}, {"a": "20260102-000001-aaaa", "b": "20260102-000002-bbbb", "width": "joy"}, {"a": "20260102-000001-aaaa", "b": "20260102-000002-bbbb"}):
            self.assertEqual(self.ask("flame_change", body)[0], 422, body)
        save(program("20260102-000003-cccc", when=999))
        self.assertFalse(self.ask("open", {"id": "20260102-000003-cccc"})[1]["flame"])
        self.assertEqual(self.ask("flame", {"id": "20260102-000003-cccc"})[0], 422)

    def test_what_a_recording_holds_reaches_the_page(self):
        """Counters, readings over time and what the accelerator did, all of them; a reading's points stay behind, since the page draws none."""
        counter = {"name": "L2 hit rate", "of": "scale", "value": 40.0, "unit": "%", "said": "lts__hit", "source": "recorded"}
        row = {"name": "power", "unit": "W", "source": "recorded", "said": "a sensor", "least": 1, "most": 3, "mean": 2, "count": 2}
        did = [{"name": "kernels", "share": 1.0, "cause": None, "source": "recorded"}]
        k = save(program("20260102-000004-dddd", when=998, counters=[counter], series=[{**row, "points": [[0, 1], [1, 3]]}], device_time=did))
        got = self.ask("open", {"id": k["id"]})[1]
        self.assertEqual((got["counters"], got["series"], got["device_time"]), ([counter], [row], did))
        self.assertEqual(got["advice"], k["record"]["advice"])

    def test_a_reader_that_never_saw_a_real_file_says_so_everywhere(self):
        """In the command, on both pages, in the agent tools and in the docs' table. Readers that did read real files don't say it."""
        import mcp
        sys.path.insert(0, str(ROOT / "timeline"))
        import timeline_view
        cli, planted = api.CLI, ROOT / "perf/backends/trace/planted"
        docs = (ROOT / "docs/PERF_TRACE.md").read_text()
        for n, (name, tool, row) in enumerate((("nsys_host.sqlite", "Nsight Systems", "| Nsight Systems' SQLite export | **none: only made-up files.**"), ("mem_pieces.pickle", "PyTorch's own viewer", "| PyTorch's memory snapshot | **none: only made-up files.**"),
                                               ("torch_loader.json.gz", "", "| PyTorch's profiler | 7,"), ("nsight_full.csv", "", "| Nsight Compute's CSV | 9,"), ("rocprof_wide.csv", "", "| rocprof's counter files | 4,"))):
            with self.subTest(name):
                self.assertIn(row, docs)
                rec = cli.backends.why(cli.backends.Request(path=planted / name), "trace")
                drawn = rec.pop("flame", None)
                k = save({**program(f"20260102-00001{n}-eeee", when=900 + n), "record": rec, "request": {"file": str(planted / name)}})
                line = record.untried_in(rec["caveats"])
                self.assertEqual(bool(line), bool(tool))
                shown = {"command": " ".join(cli.answer_text(k).split()), "page": " ".join(self.ask("open", {"id": k["id"]})[1]["flags"]), "agent": " ".join(mcp.summary(k)["caveats"])}
                if name.startswith("nsys"):
                    for way, v in (("timeline", timeline_view.open_file(planted / name)), ("timeline of a saved answer", timeline_view.open_record(k))):
                        shown[way] = v.page()["untried"]
                if drawn:
                    cli.write_new(cli.flame_file(k["id"]), drawn)
                    shown["graph"] = api.FLAMES.answer(k)["said"]
                for where, text in shown.items():
                    self.assertEqual("only been tried on made-up files" in text and line in text, bool(tool), where)
                if tool:
                    self.assertIn(f"compare its totals with {tool}", line)
                    self.assertLess(len(line), 140)
                    self.assertEqual(shown["command"].count(line), 1)

    def test_a_changed_file_is_said(self):
        k = save(program("20260101-000000-bbbb", when=1))
        self.assertTrue(self.ask("source", {"id": k["id"], "file": str(SCRIPT)})[1]["changed"])

    @unittest.skipUnless(sys.platform == "darwin", "whole programs are explained on a Mac")
    def test_a_run_starts_it_once_and_opens_its_answer(self):
        body, mark = self.body("import time\nprint('hello there', flush=True)\ntime.sleep(.3)")
        code, j = self.ask("run", body)
        self.assertEqual(code, 200, j)
        self.assertEqual(self.ask("run", body)[0], 422)                                     # one at a time
        j = self.wait(j["id"])
        self.assertEqual(j["state"], "done", j)
        self.assertIn("hello there", j["lines"])
        self.assertEqual(mark.read_text().count("x"), 1)
        self.assertTrue(self.ask("open", {"id": j["record"]})[1]["program"])

    @unittest.skipUnless(sys.platform == "darwin", "whole programs are explained on a Mac")
    def test_stop_ends_the_program_and_its_children(self):
        child = "import time; time.sleep(300)"
        body, mark = self.body(f"import subprocess, sys, time\np = subprocess.Popen([sys.executable, '-c', {child!r}], start_new_session=True)\nprint('child', p.pid, flush=True)\ntime.sleep(300)")
        j = self.ask("run", body)[1]
        until, pid = time.time() + 60, None
        while time.time() < until and not pid:
            pid = next((int(x.split()[1]) for x in self.ask("job", {"id": j["id"]})[1]["lines"] if x.startswith("child ")), None)
            time.sleep(.2)
        self.assertTrue(pid)
        self.assertEqual(self.ask("stop", {"id": j["id"]})[1]["state"], "stopped")
        self.assertNotIn(pid, run.processes())
        self.assertEqual(self.ask("stop", {"id": "another"})[0], 422)


class Page(unittest.TestCase):
    JS = (ROOT / "profiler/web/profile.js").read_text()

    def test_only_a_click_can_start_a_program(self):
        self.assertEqual(len(re.findall(r'call\("run"', self.JS)), 1)
        self.assertEqual(self.JS.count("go.onclick"), 1)
        click = self.JS[self.JS.index("go.onclick"):self.JS.index('call("run"')]
        self.assertIn("!e.isTrusted", click)
        self.assertNotIn("go.click", self.JS)
        forms = re.findall(r'id: "go"', self.JS)
        self.assertEqual(len(re.findall(r"^    starts\(go, exact, asks\);", self.JS, re.M)), len(forms))      # a form that forgets this has a dead Run button
        self.assertEqual(len(forms), 2)
        self.assertNotRegex(self.JS, r"typed\.\w+ = (asked|new URL|A\.|store)")              # nothing fills the form in but the person

    def test_it_opens_on_the_form_and_not_on_somebody_elses_answer(self):
        self.assertIn("if (asked()) await open(asked(), true); else { await start();", self.JS)
        self.assertNotIn("S.answers[0]", self.JS)

    def test_a_page_names_our_commands_in_full(self):
        shell = (ROOT / "cpu/web/shell.js").read_text()
        self.assertIn("dataset.me", shell)
        self.assertIn(".map(pasteable)", shell)

    def test_the_command_stays_out_of_the_browsers_storage(self):
        self.assertEqual(set(re.findall(r'store\.set\("([\w.]+)"', self.JS)), {"profile.w"})

    def test_every_cause_has_a_name(self):
        self.assertEqual(set(view.LABELS), set(record.CAUSES))


if __name__ == "__main__":
    unittest.main()
