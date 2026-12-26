"""The command, the agent server and the editor view, with a toy kind of hardware in a temporary folder. No network."""
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PERF = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PERF))
import backends  # noqa: E402
import cli  # noqa: E402
import mcp  # noqa: E402
import record  # noqa: E402

TOY = '''
import hashlib, os, pathlib, sys, time
from backends import Ready
TITLE, SUFFIXES = "Toy chip", (".toy",)
def ready(): return Ready(%(ok)s, "The board is not plugged in." if not %(ok)s else "", "Plug it in." if not %(ok)s else "", %(cost)r)
def targets(): return [{"id": "t1", "name": "Toy One", "source": "simulated"}]
def why(request):
    pathlib.Path(__file__).with_name("ran").touch()
    print("noise from a backend")
    os.system("echo noise from a program")
    source = request.path.read_text()
    function = request.function or "sum"
    if "sleep" in source: time.sleep(30 if "sleep long" in source else 0.7)
    if function == "crash": raise KeyError("oops")
    if function not in source: raise LookupError(f"There is no function {function} in {request.path.name}. It has: sum.")
    n = request.inputs.get("n", 4096)
    wait = 8.0 if "slow" in source else 0.5
    cost = 2.0 + wait
    units = [{"id": "chip", "kind": "chip", "parent": None, "busy": 1, "share": 1, "causes": [], "source": "simulated"}]
    units += [{"id": f"core {i}", "kind": "core", "parent": "chip", "busy": 1 - i / 100, "share": 1 / (request.threads or 2), "causes": [{"id": "dependency", "share": 1}],
               "source": "simulated"} for i in range(request.threads or 2)]
    return {"format": 1, "backend": "toy", "target": {"name": "Toy One", "detail": "built with -O2"},
        "subject": {"file": str(request.path), "function": function, "digest": hashlib.sha256(source.encode()).hexdigest()},
        "workload": {"inputs": {"n": n}, "generated": "n" not in request.inputs},
        "metric": {"name": "time per element", "unit": "cycles", "value": cost, "low": cost - 0.1, "high": cost + 0.2, "samples": 9, "source": "simulated"},
        "limit": {"value": 2.0, "unit": "cycles", "reason": "one adder", "source": "modelled"},
        "causes": [{"id": "compute", "share": 1.9 / cost, "source": "simulated", "evidence": "one addition for each element"},
                   {"id": "dependency", "share": wait / cost, "source": "simulated", "evidence": "each addition waits 4 cycles for the one before it, and nothing else can start in the meantime on this chip", "detail": "adder stall"}],
        "unexplained": 0.1 / cost, "units": units,
        "moves": [{"from": "chip", "to": "core 0", "bytes": 64, "busy": None, "limit": None, "source": "simulated"}],
        "spans": [{"unit": f"core {i %% 2}", "name": "sum", "start": i, "end": i + 1, "cause": None, "source": "simulated"} for i in range(120)],
        "lines": [{"file": str(request.path), "line": 2, "share": 0.15, "causes": [{"id": "compute", "share": 1}], "source": "simulated"},
                  {"file": str(request.path), "line": 3, "share": 0.8, "causes": [{"id": "compute", "share": 0.1}, {"id": "dependency", "share": 0.7}], "source": "simulated"}],
        "advice": [{"cause": "dependency", "try": "Keep four running totals and add them at the end.", "predicted": {"low": 0.25, "high": 0.4},
                    "why": "Four chains can wait at the same time."}],
        "caveats": ["The toy has no memory, so its misses are not counted."],
        "answer": "Each addition waits for the one before it, which is most of the time." if wait > 2 else "It is close to what this chip can do."}
'''
PROGRAM = '''
PROGRAMS, LANGUAGES = True, [{"name": "C", "state": "proven"}, {"name": "Rust", "state": "no", "note": "nobody wrote it"}]
_file = why
def why(request):
    if not request.command: return _file(request)
    import dataclasses
    p = pathlib.Path(__file__).with_name("p.toy"); p.write_text("sum")
    return _file(dataclasses.replace(request, path=p, function="sum", inputs={"command": " ".join(request.command)}))
'''
SOURCE = "int sum(int *a) {\n  for (;;)\n    total += a[i];  // slow\n}\n"
WRAP = '''import sys
from pathlib import Path
sys.path.insert(0, %r)
import backends
backends.HERE = Path(%r)
import %s as front
%s
raise SystemExit(front.main())
'''


class Front(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir)
        self.hw = self.dir / "backends"
        self.toy()
        was = backends.HERE, os.environ.get("KERNEL_EXPLORER_HOME")
        backends.HERE = self.hw
        os.environ["KERNEL_EXPLORER_HOME"] = str(self.dir / "state")

        def back():
            backends.HERE = was[0]
            os.environ.pop("KERNEL_EXPLORER_HOME")
            if was[1] is not None:
                os.environ["KERNEL_EXPLORER_HOME"] = was[1]
            self.forget()
        self.addCleanup(back)
        self.file = self.dir / "sum.toy"
        self.file.write_text(SOURCE)
        self.cli = self.dir / "run_cli.py"
        self.cli.write_text(WRAP % (str(PERF), str(self.hw), "cli", ""))

    def forget(self):
        for k in [k for k in sys.modules if k.startswith("perf_backend_")]:
            del sys.modules[k]

    def toy(self, name="toy", ok=True, cost="", text=None):
        (self.hw / name).mkdir(parents=True, exist_ok=True)
        (self.hw / name / "backend.py").write_text(text or TOY % {"ok": ok, "cost": cost})
        self.forget()

    def ran(self):
        return (self.hw / "toy" / "ran").exists()

    def run_cli(self, *args):
        """(code, stdout, stderr) of the command in this process."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(map(str, args)))
        return code, out.getvalue(), err.getvalue()


class CommandTest(Front):
    def test_a_whole_program(self):
        self.assertIn("can't explain a whole running program", self.run_cli("why", "--on", "toy", "--run", sys.executable, "-V")[2])
        self.assertFalse(self.ran())
        self.toy(text=TOY % {"ok": True, "cost": ""} + PROGRAM)
        self.toy("other")
        code, out, err = self.run_cli("why", "--json", "--run", sys.executable, "--last", "it's")        # its own options stay its own
        self.assertEqual(code, 0, err)
        self.assertEqual(record.problems(json.loads(out)), [])
        self.assertEqual(cli.find("last")["request"]["command"], [sys.executable, "--last", "it's"])
        script = self.dir / "slow.py"
        script.write_text("print(1)")
        self.toy(text=TOY % {"ok": True, "cost": ""} + PROGRAM + "DEFAULT = True\n")
        self.toy("other", text=TOY % {"ok": True, "cost": ""} + PROGRAM)
        self.assertEqual(self.run_cli("why", "--run", sys.executable)[0], 0)                       # with two that could, the one for this computer
        code, _, err = self.run_cli("why", script)
        self.assertEqual((code, cli.find("last")["request"]["command"]), (0, ["python3", str(script)]), err)
        for args, said in (([f"{script}:f"], "explained as a whole program"), (["--set", "n=1", script], "--set goes with a function")):
            code, _, err = self.run_cli("why", *args)
            self.assertEqual(code, 1)
            self.assertIn(said, " ".join(err.split()))
        plain = self.dir / "plain"
        plain.write_text("x")
        os.chdir(self.dir)
        self.addCleanup(os.chdir, PERF.parent)
        self.assertIn("why --run python3 slow.py -v", " ".join(self.run_cli("why", "--run", "slow.py", "-v")[2].split()))
        self.toy(text=TOY % {"ok": True, "cost": ""} + PROGRAM)
        self.assertIn("Say which hardware", " ".join(self.run_cli("why", "--run", sys.executable)[2].split()))
        self.toy("other")
        for args, said in ((["--run"], "Give --run last"), (["--set", "n=1", "--run", "x"], "Give --run last"), (["--run", "no-such-program"], "no program no-such-program"),
                           (["--on", "other", "--run", sys.executable], "These can: toy")):
            code, _, err = self.run_cli("why", *args)
            self.assertEqual(code, 1)
            self.assertIn(said, " ".join(err.split()))
        self.assertIn("any program with --run", self.run_cli("hardware")[1])

    def test_flags_reach_the_backend_or_are_refused(self):
        code, _, err = self.run_cli("why", "--flags=-O2", f"{self.file}:sum")
        self.assertEqual((code, self.ran()), (1, False))
        self.assertIn("takes no --flags", err)
        self.toy(text=TOY % {"ok": True, "cost": ""} + PROGRAM + "FLAGS = True\n_all = why\ndef why(r):\n    pathlib.Path(__file__).with_name('got').write_text(repr(r.options))\n    return _all(r)\n")
        self.assertEqual(self.run_cli("why", "--flags=-O2 -std=c++17", "--record", f"{self.file}:sum")[0], 0)
        self.assertEqual((self.hw / "toy/got").read_text(), "{'flags': '-O2 -std=c++17', 'record': True}")
        self.assertEqual(cli.find("last")["request"]["flags"], "-O2 -std=c++17")
        self.assertIn("run as it was built", " ".join(self.run_cli("why", "--on", "toy", "--flags=-O2", "--run", sys.executable)[2].split()))
        seen, server = [], mcp.Server.__new__(mcp.Server)
        server.run = lambda argv, folder=None: seen.append(argv) or cli.find("last")
        server.do_explain({"file": str(self.file), "function": "sum", "flags": "-O2 -std=c++17"})
        self.assertIn("--flags=-O2 -std=c++17", seen[0])
        with self.assertRaisesRegex(cli.Refused, "flags"):
            server.do_explain({"on": "toy", "command": ["x"], "folder": str(self.dir), "flags": "-O2"})

    def test_a_program_that_failed_is_not_a_success(self):
        self.toy(text=TOY % {"ok": True, "cost": ""} + PROGRAM + "_all = why\ndef why(r):\n    return {**_all(r), 'failed': {'code': 3, 'said': 'no data'}, 'answer': 'x failed: it ended with an error, code 3.'}\n")
        code, out, _ = self.run_cli("why", "--on", "toy", "--run", sys.executable)
        self.assertEqual((code, out.splitlines()[0]), (1, "x failed: it ended with an error, code 3."))
        self.assertEqual(self.run_cli("why", "--on", "toy", "--json", "--run", sys.executable)[0], 1)
        self.assertEqual(self.run_cli("why", "--last")[0], 0)              # reading it again works
        self.assertEqual(self.run_cli("why", "--kept", "--on", "toy", "--run", sys.executable)[0], 0)      # for the page and the agent, which read `failed`
        self.assertEqual(mcp.summary(cli.find("last"))["failed"], {"code": 3, "said": "no data"})
        self.assertTrue(record.problems({**cli.find("last")["record"], "failed": {"code": "3"}}))

    @unittest.skipIf(sys.version_info < (3, 11), "query needs Python 3.11")
    def test_a_question_in_sql_only_reads(self):
        import query
        ident = cli.explain(cli.choose(self.file), self.file)["id"]
        before = cli.find(ident)
        code, out, err = self.run_cli("query", "--json", "SELECT cause, count(*) n, round(sum(share), 2) FROM line_causes GROUP BY 1 ORDER BY 1")
        self.assertEqual((code, json.loads(out)["rows"]), (0, [["compute", 2, 1.1], ["dependency", 1, 0.7]]), err)
        self.assertEqual(json.loads(self.run_cli("query", "--json", "SELECT value FROM facts WHERE name = 'metric.value'")[1])["rows"], [[before["record"]["metric"]["value"]]])
        tables = {t["table"]: t for t in json.loads(self.run_cli("query", "--json")[1])["tables"]}
        self.assertEqual((tables["spans"]["rows"], tables["operations"]["rows"]), (120, 0))
        self.assertIn("spans: 120 rows", self.run_cli("query")[1])
        got = query.answer("SELECT start FROM spans ORDER BY start", ident, most=5)
        self.assertEqual((len(got["rows"]), got["more"]), (5, True))
        self.assertIn("Only the first 5", got["note"])
        self.assertEqual(query.answer("SELECT replace(hex(zeroblob(1000)), '0', 'a')", ident)["cut"], 1)
        aside = self.dir / "x.db"
        for sql, said in (("DELETE FROM spans", "only reads"), ("INSERT INTO causes(id) VALUES (1)", "only reads"), ("DROP TABLE spans", "only reads"), (f"ATTACH '{aside}' AS x", "only reads"),
                          ("CREATE TABLE x(a)", "only reads"), (f"VACUUM INTO '{aside}'", "only reads"), ("PRAGMA query_only = 0", "only reads"), ("SELECT * FROM pragma_table_info('spans')", "SQL|only reads"),
                          ("SELECT load_extension('x')", "SQL|only reads"), ("BEGIN", "only reads"), ("SELECT 1; SELECT 2", "SQL"), ("", "no question"), ("-- nothing", "no question"), ("SELECT nope FROM spans", "The tables: "),
                          ("SELECT zeroblob(900000000)", "SQL"), ("WITH RECURSIVE t(a) AS (SELECT 'aaaaaaaa' UNION ALL SELECT a || a FROM t) SELECT max(length(a)) FROM t", "SQL")):
            t = query.of_record(cli.find(ident))
            with self.subTest(sql), self.assertRaisesRegex(cli.Refused, said):
                t.ask(sql)
        t0 = time.monotonic()
        with self.assertRaisesRegex(cli.Refused, "stopped after"):
            query.of_record(cli.find(ident)).ask("WITH RECURSIVE t(a) AS (SELECT 1 UNION ALL SELECT a + 1 FROM t) SELECT count(*) FROM t", seconds=0.2)
        self.assertLess(time.monotonic() - t0, 2)
        self.assertFalse(aside.exists())
        self.assertEqual(cli.find(ident), before)

    def test_a_question_about_a_timeline(self):
        import query
        if sys.version_info < (3, 11):
            return self.assertRaises(cli.Refused, query.Tables)
        backends.HERE = PERF / "backends"
        f = self.dir / "t.json"
        f.write_text(json.dumps({"traceEvents": [{"ph": "X", "name": n, "pid": 1, "tid": t, "ts": a, "dur": d} for n, t, a, d in (("load", 1, 0, 4e6), ("wait", 2, 0, 3e6), ("mul", 2, 3e6, 1e6))]}))
        self.assertEqual(query.answer("SELECT state, sum(seconds) FROM spans GROUP BY 1 ORDER BY 1", trace=f)["rows"], [["wait", 3.0], ["work", 5.0]])
        self.assertIn("overlap", query.answer("SELECT 'overlap', count(*) FROM spans a JOIN spans b ON a.unit < b.unit AND a.start < b.end AND b.start < a.end", trace=f)["rows"][0])
        for bad in (self.dir / "none.json", self.file):
            with self.assertRaises(cli.Refused):
                query.answer("SELECT 1", trace=bad)

    def test_a_command_in_a_text_can_be_pasted(self):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.dir)                                              # in the project's own folder the short form works, and is shown
        full = f"python3 {shlex.quote(str(cli.ROOT / 'explorer.py'))} why '/a folder/x.c:f' --flags='{'-O2 ' * 40}'"
        lines = cli.wrap(f"Look closer: `{full.replace(str(cli.ROOT) + '/', '')}`. Then go on.", "  - ")
        self.assertIn("        " + full, lines)                        # whole, on one line, however long
        self.assertEqual((lines[0], lines[-1]), ("  - Look closer:", "    Then go on."))
        for t in ("python3 explorer.py why x", "python3 perf/cli.py why x"):
            self.assertIn(str(cli.ROOT), cli.pasteable(t))
        for t in ("python3 mine.py", "python3 other/mine.py", "python3 -X importtime", "Python3 explorer.py", f"python3 {cli.ROOT}/explorer.py why"):
            self.assertEqual(cli.pasteable(t), t)
        self.assertEqual(cli.pasteable({"a": ["python3 explorer.py", 1]}), {"a": [f"python3 {shlex.quote(str(cli.ROOT / 'explorer.py'))}", 1]})

    def test_a_program_that_must_start_only_once(self):
        self.toy(text=TOY % {"ok": True, "cost": ""} + PROGRAM)
        code, _, err = self.run_cli("why", "--on", "toy", "--once", "--run", sys.executable)
        self.assertEqual((code, self.ran()), (1, False))
        self.assertIn("Nothing was run", " ".join(err.split()))
        self.toy(text=TOY % {"ok": True, "cost": ""} + PROGRAM + "ONCE, RUNS = True, 2\n")
        self.assertEqual(self.run_cli("why", "--on", "toy", "--once", "--run", sys.executable)[0], 0)
        self.assertTrue(cli.find("last")["request"]["once"])
        self.assertIn("runs it twice", self.run_cli("hardware")[1])
        self.assertIn("before --run", " ".join(self.run_cli("why", "--once", "x.toy:sum")[2].split()))
        self.assertIn("proven", self.run_cli("hardware")[1])

    def test_a_program_from_an_agent(self):
        self.toy(text=TOY % {"ok": True, "cost": ""} + PROGRAM)
        server, seen = mcp.Server.__new__(mcp.Server), []
        server.run = lambda argv, folder=None: seen.append((argv, folder)) or cli.explain(cli.choose_for_program("toy"), sys.executable, command=["x"])
        got = server.do_explain({"on": "toy", "command": ["x", "--on=y"], "folder": str(self.dir)})
        self.assertEqual(seen, [(["why", "--kept", "--on=toy", "--run", "x", "--on=y"], str(self.dir))])
        self.assertIn("answer", got)
        for bad in ({}, {"file": "/x", "command": ["x"]}, {"command": ["x"]}, {"on": "toy", "command": ["x"]}, {"on": "toy", "command": [1], "folder": "/"},
                    {"on": "toy", "command": ["x"], "folder": "here"}):
            with self.assertRaises(cli.Refused):
                server.do_explain(bad)
        self.assertEqual(len(seen), 1)

    def test_the_answer_comes_first(self):
        code, out, _ = self.run_cli("why", f"{self.file}:sum")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("Each addition waits for the one before it"))
        self.assertTrue(all(len(x) <= 100 for x in out.splitlines()), out)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("noise", out)
        for want in ("5x the least possible: 2 cycles, set by one adder (modelled)", "simulated", "unexplained", "adder stall", "total += a[i];", "core 1",
                     "0.25x to 0.4x", "made up by the tool", "no memory", "1 move and 120 spans"):
            self.assertIn(want, out)
        order = [out.index(x) for x in ("Cost", "Limit", "Where the time went", "Costliest lines", "Units", "What to try", "Keep in mind")]
        self.assertEqual(order, sorted(order))
        self.assertLess(out.index("sum.toy:3"), out.index("sum.toy:2"))

    def test_options_reach_the_backend(self):
        _, out, _ = self.run_cli("why", f"{self.file}:sum", "--threads", 40, "--set", "n=64", "--target", "t1", "--on", "toy", "--json")
        rec = json.loads(out)
        self.assertEqual((rec["workload"], len(rec["units"])), ({"inputs": {"n": 64}, "generated": False}, 41))
        _, out, _ = self.run_cli("why", "--last")
        self.assertIn("40 x core", out)
        self.assertNotIn("core 17", out)

    def test_json_is_alone_on_stdout(self):
        got = subprocess.run([sys.executable, self.cli, "why", f"{self.file}:sum", "--json"], capture_output=True, text=True)
        self.assertEqual(json.loads(got.stdout)["backend"], "toy")
        self.assertIn("noise from a program", got.stderr)

    def test_errors_say_what_to_do(self):
        odd = self.dir / "a.odd"
        odd.write_text("x")
        for args, want in ((["why"], "Name a file"), (["why", "none.toy:f"], "There is no file none.toy"), (["why", self.dir], "is a folder"),
                           (["why", f"{self.file}:nope"], "It has: sum"), (["why", f"{self.file}:crash"], "python3 perf/check.py toy"),
                           (["why", self.file, "--on", "moon"], "one of: toy"), (["why", self.file, "--target", "x"], "one of: t1"),
                           (["why", self.file, "--threads", "0"], "from 1"), (["why", odd], "toy takes .toy"), (["why", self.cli], "can explain a whole running program yet"),
                           (["why", "--last"], "Nothing is saved yet"), (["compare", "a"], "Name two"), (["compare", "a", "b"], "No saved record")):
            code, out, err = self.run_cli(*args)
            self.assertEqual((code, out), (1, ""), args)
            self.assertIn(want, " ".join(err.split()))
            self.assertNotIn("Traceback", err)

    def test_hardware_that_is_not_ready_or_broken(self):
        self.toy("broken", text="import nothing_like_this")
        self.assertEqual(self.run_cli("why", self.file)[0], 0)
        _, out, _ = self.run_cli("hardware")
        self.assertIn("toy: Toy chip. Ready.", out)
        self.assertIn("nothing_like_this", out)
        self.toy(ok=False)
        code, _, err = self.run_cli("why", self.file)
        self.assertEqual(code, 1)
        self.assertIn("Plug it in.", err)

    def test_two_that_take_the_file(self):
        self.toy("other")
        code, _, err = self.run_cli("why", self.file)
        self.assertEqual(code, 1)
        self.assertIn("--on: other, toy", " ".join(err.split()))
        self.toy("other", cost="a dollar")      # the free one is taken
        self.assertEqual(self.run_cli("why", self.file)[0], 0)

    def test_it_never_spends_without_a_person(self):
        self.toy(cost="a dollar an hour")
        code, _, err = self.run_cli("why", self.file)
        self.assertEqual(code, 1)
        self.assertIn("a dollar an hour", err)
        self.assertFalse(self.ran())
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(["why", str(self.file), "--yes"])

    def test_history_and_last(self):
        self.run_cli("why", f"{self.file}:sum")
        other = self.dir / "other.toy"
        other.write_text("sum")
        self.run_cli("why", other)
        rows = json.loads(self.run_cli("history", "--json")[1])
        self.assertEqual([Path(r["file"]).name for r in rows], ["other.toy", "sum.toy"])
        self.assertEqual(rows[1]["main_cause"], "dependency")
        self.assertEqual(len(self.run_cli("history", self.file)[1].splitlines()), 1)
        self.assertIn("close to what", self.run_cli("why", "--last")[1])
        self.assertIn("Each addition", self.run_cli("why", "--last", self.file)[1])
        self.assertIn("Each addition", self.run_cli("why", "--id", rows[1]["id"])[1])
        for f in cli.folder().iterdir():
            self.assertEqual(f.stat().st_mode & 0o777, 0o600)
        (cli.folder() / "20990101-000000-dead.json").write_text("{")      # half a file hides nothing
        self.assertEqual(len(json.loads(self.run_cli("history", "--json")[1])), 2)
        self.file.write_text("changed")
        out = self.run_cli("why", "--last", self.file)[1]
        self.assertIn("The file has changed", out)
        self.assertNotIn("total +=", out)

    def test_compare(self):
        self.run_cli("why", f"{self.file}:sum")
        self.assertIn("only one record", " ".join(self.run_cli("compare")[2].split()))
        self.file.write_text(SOURCE.replace("slow", "quick"))
        self.run_cli("why", f"{self.file}:sum")
        code, out, _ = self.run_cli("compare")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"sum.toy:sum is faster: 0\.25x the cost, between 0\.\d+x and 0\.\d+x")
        self.assertRegex(out, r"dependency +8 +0\.5 +-7\.5")
        a, b = [r["id"] for r in reversed(json.loads(self.run_cli("history", "--json")[1]))]
        self.assertEqual(json.loads(self.run_cli("compare", b, a, "--json")[1])["verdict"], "slower")
        self.assertEqual(json.loads(self.run_cli("compare", a, a, "--json")[1])["verdict"], "unclear")

    def test_a_count_of_instructions_is_never_faster(self):
        self.run_cli("why", f"{self.file}:sum")
        k = cli.find("last")
        k["record"]["metric"].update(unit="instructions")
        less = json.loads(json.dumps(k))
        less["record"]["metric"].update(value=1, low=1, high=1)
        d = cli.compare(k, less)
        self.assertEqual(d["verdict"], "unclear")
        self.assertIn("isn't known", cli.compare_text(d, k, less))

    def test_compare_keeps_the_profilers_own_work_apart(self):
        self.run_cli("why", f"{self.file}:sum")
        k = cli.find("last")
        k["record"].update(causes=[{"id": "overhead", "share": .6, "source": "sampled", "evidence": "", "parts": [{"name": record.OURS, "share": .2, "source": "sampled", "file": None, "line": None}]}], unexplained=.4)
        k["record"]["metric"].update(value=100)
        d = cli.compare(k, k)
        self.assertEqual({c["id"]: round(c["before"]) for c in d["causes"]}, {"overhead": 40, "profiler": 20, "unexplained": 40})
        self.assertIn("this profiler", cli.compare_text(d, k, k))

    def test_compare_refuses_what_differs(self):
        self.run_cli("why", f"{self.file}:sum")
        k = cli.find("last")

        def refused(change):
            other = json.loads(json.dumps(k))
            change(other["record"], other["request"])
            with self.assertRaises(cli.Refused) as got:
                cli.compare(k, other)
            return str(got.exception)
        self.assertIn("different machines", refused(lambda r, _: r["target"].update(name="Toy Two")))
        self.assertIn("different hardware", refused(lambda r, _: r.update(backend="other")))
        self.assertIn("different functions", refused(lambda r, _: r["subject"].update(function="g")))
        self.assertIn("different inputs", refused(lambda r, _: r["workload"].update(inputs={"n": 1})))
        self.assertIn("different metrics", refused(lambda r, _: r["metric"].update(unit="seconds")))
        self.assertIn("different sources", refused(lambda r, _: r["metric"].update(source="measured")))
        self.assertIn("different files", refused(lambda r, q: (r["subject"].update(digest="x"), q.update(file="/b.toy"))))

    def test_words_and_values(self):
        self.assertEqual([cli.setting(s)[1] for s in ("n=4", "x=0.5", "a=true", "w=row")], [4, 0.5, True, "row"])
        self.assertEqual(cli.split(f"{self.file}:ns::f"), (self.file, "ns::f"))
        self.assertEqual(cli.text("a\x1b[31mb\n c\x07"), "ab c ")
        self.assertEqual(cli.names_of([{"id": "tlb", "share": 0.1}, {"id": "sync", "share": 0.4}]), ["sync", "tlb"])

    def test_the_explorer_has_it(self):
        got = subprocess.run([sys.executable, PERF.parent / "explorer.py", "why", "none.toy"], capture_output=True, text=True, cwd=self.dir)
        self.assertEqual(got.returncode, 1)
        self.assertRegex(got.stderr, "no file none.toy")
        explorer = f"python3 {shlex.quote(str(PERF.parent / 'explorer.py'))}"
        got = subprocess.run([sys.executable, PERF.parent / "explorer.py", "--help"], capture_output=True, text=True, cwd=self.dir)
        self.assertLess(got.stdout.index(f"{explorer} why train.py"), 700)                 # the commonest task first, and it works from here
        self.assertNotIn("python3 explorer.py", got.stdout)
        for word in ("launch", "forensics", "isa", "compare", "optimize"):
            self.assertIn(f"{explorer} {word}", got.stdout.replace("history | compare", f"history\n{explorer} compare"))
        self.assertIn("bench", got.stdout)
        self.assertIn("why FILE", got.stdout)


    def test_a_command_there_is_not(self):
        def ask(*words):
            got = subprocess.run([sys.executable, PERF.parent / "explorer.py", *words], capture_output=True, text=True, cwd=self.dir)
            self.assertEqual(got.returncode, 1)
            return got.stderr
        self.assertRegex(ask("wyh"), r"no command wyh. Did you mean: python3 .*/explorer\.py'? why\n")
        self.assertIn("why sum.toy:sum", ask("sum.toy:sum"))

    def test_every_command_is_in_the_help(self):
        got = subprocess.run([sys.executable, "-c", "import sys; sys.path[:0] = ['.', 'cpu']; import argparse, explorer, cli\n"
                              "def names(self, a=None): print(' '.join(self._subparsers._group_actions[0].choices)); raise SystemExit\n"
                              "argparse.ArgumentParser.parse_args = names\nprint(' '.join(explorer.commands()), flush=True)\ncli.main([])"],
                             capture_output=True, text=True, cwd=PERF.parent, timeout=60)
        self.assertEqual(got.returncode, 0, got.stderr)
        named, there = (set(x.split()) for x in got.stdout.splitlines())
        self.assertEqual(there - named, set())


class Client:
    """A client of the server over real pipes, as an agent's program is."""

    def __init__(self, test, modern=False):
        run = test.dir / "run_mcp.py"
        run.write_text(WRAP % (str(PERF), str(test.hw), "mcp", f"front.RUN = [sys.executable, {str(test.cli)!r}]"))
        self.proc = subprocess.Popen([sys.executable, run], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.n, self.meta = 0, {"_meta": {mcp.META + "protocolVersion": "2026-07-28", mcp.META + "clientCapabilities": {}}} if modern else {}
        test.addCleanup(self.close)

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(10)
        self.proc.stdout.close()

    def put(self, msg):
        self.proc.stdin.write((msg if isinstance(msg, str) else json.dumps(msg)) + "\n")
        self.proc.stdin.flush()

    def get(self):
        return json.loads(self.proc.stdout.readline())

    def send(self, method, **params):
        self.n += 1
        self.put({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params | self.meta})
        return self.n

    def ask(self, method, **params):
        n, got = self.send(method, **params), self.get()
        assert got["id"] == n, got
        return got

    def greet(self, version="2025-11-25"):
        got = self.ask("initialize", protocolVersion=version, capabilities={}, clientInfo={"name": "test", "version": "1"})
        self.put({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return got["result"]

    def tool(self, name, **args):
        got = self.ask("tools/call", name=name, arguments=args)["result"]
        said = got["content"][0]["text"]
        return said if got["isError"] else json.loads(said)


class AgentTest(Front):
    def test_what_an_agent_is_told_names_its_tools(self):
        c = Client(self)
        c.greet()
        for said, tool in ((c.tool("goal"), "start_goal"), (c.tool("try_change", note="x"), "start_goal"), (c.tool("finish_goal"), "start_goal"),
                           (c.tool("goal", goal="zz"), "list=true"), (c.tool("start_goal", file=str(self.file), check=["true"]), "safe_to_repeat=true")):
            self.assertIn(tool, said)
            self.assertNotIn("optimize", said)
            self.assertNotIn("explorer.py", said)

    def test_a_whole_visit(self):
        c = Client(self)
        self.assertEqual(c.greet()["protocolVersion"], "2025-11-25")
        tools = c.ask("tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["hardware", "explain", "read_record", "look", "compare", "flame", "query", "history", "next_steps", "start_goal", "try_change", "goal", "finish_goal", "job", "state_limit", "close_up", "what_if", "sweep", "forms", "instruction", "find_instructions", "chip", "ask_chip",
                                                   "designs", "run_stage", "stage_job", "stage_result", "compare_runs", "change_design"])
        self.assertEqual(c.ask("ping")["result"], {})
        self.assertEqual(c.tool("hardware")["hardware"][0]["title"], "Toy chip")
        a = c.tool("explain", file=str(self.file), function="sum", threads=3, inputs={"n": 64, "fast": True})
        self.assertEqual((a["main_cause"], a["workload"]["inputs"], a["in_record"]["units"]), ("dependency", {"n": 64}, 4))
        self.assertNotIn("spans", a)
        same = json.loads(self.run_cli("why", "--id", a["id"], "--json")[1])
        self.assertEqual(c.tool("read_record", id=a["id"], part="causes")["value"], same["causes"])
        page = c.tool("read_record", id="last", part="spans", unit="core 1", limit=40)
        self.assertEqual((page["total"], len(page["value"]), page["next_offset"]), (60, 40, 40))
        self.assertNotIn("next_offset", c.tool("read_record", id="last", part="spans", unit="core 1", offset=40))
        self.assertEqual(c.tool("look", id="last", what="longest"), "Toy chip doesn't keep single cycles.")
        self.file.write_text(SOURCE.replace("slow", "quick"))
        b = c.tool("explain", file=str(self.file), function="sum", inputs={"n": 64})
        self.assertEqual(c.tool("compare", a=a["id"], b=b["id"])["verdict"], "faster")
        self.assertEqual(len(c.tool("history", file=str(self.file))["records"]), 2)

    def test_paths_of_calls(self):
        """The command and the tool give the same rows, from a file beside the record, and a difference only for the same command."""
        FLAME = """import flame as F
def paths(big):
    m = F.Maker()
    a, b = m.stack([("main", "/x/a.toy", 9, "own"), ("load", "/x/a.toy", 3, "own")]), m.stack([("main", "/x/a.toy", 9, "own"), ("save", "/x/a.toy", 7, "own")])
    m.width("peak", "Held at the peak", "B", "simulated", {a: (big, 1e6), b: (2e6, 0.0)})
    m.width("time", "Time", "s", "simulated", {a: (1.0, 0.0), b: (3.0, 0.0)})
    return m.done()
"""
        self.toy(text=(FLAME + TOY % {"ok": True, "cost": ""}).replace('return {"format": 1,', 'return {"flame": paths(4e6 if "quick" in source else 9e6), "format": 1,'))
        c = Client(self)
        c.greet()
        a = c.tool("explain", file=str(self.file), function="sum")
        self.assertNotIn("flame", json.loads(self.run_cli("why", "--id", a["id"], "--json")[1]))
        got = c.tool("flame", id=a["id"], width="peak", by="line")
        self.assertEqual([(r["line"], r["amount"], r["error"]) for r in got["rows"]], [(3, 9e6, 1960), (7, 2e6, 0)])
        self.assertEqual(c.tool("flame", id=a["id"], width="time", by="line", limit=1)["rows"][0]["line"], 7)
        self.assertIn("load", self.run_cli("flame", a["id"], "--width", "peak")[1])
        self.assertIn("This answer has no busy. It has: peak", c.tool("flame", id=a["id"], width="busy"))
        self.file.write_text(SOURCE.replace("slow", "quick"))
        b = c.tool("explain", file=str(self.file), function="sum")
        told = json.dumps(c.tool("flame", id=b["id"], width="peak", against=a["id"]))
        self.assertIn("load", told)
        self.assertNotIn("save", told)                                      # it didn't change

    def test_each_tool_runs_its_own_program(self):
        """run() takes the program by name only: once it was passed by place, and became the folder to run in."""
        import mcp
        s, ran = mcp.Server.__new__(mcp.Server), []
        s.run = lambda argv, *, folder=None, program=None: ran.append((folder, program)) or {}
        s.do_instruction({"what": "add"})
        s.do_find_instructions({"query": "add"})
        s.do_forms({"file": str(self.file)})
        s.do_chip({"id": "toy", "unit": "core"})
        s.do_ask_chip({"code": "nop"})
        self.assertEqual(ran, [(None, mcp.ATLAS), (None, mcp.ATLAS), (None, mcp.FORMS), (None, mcp.CHIPS), (None, mcp.CHIPS)])

    def test_the_chip_suite_runs_beside_the_rest(self):
        """A stage left going holds nothing up, is stopped when its call is cancelled, and ends with the server."""
        (self.dir / "stages/slow").mkdir(parents=True)
        (self.dir / "stages/slow/stage.py").write_text("""from chipsuite.stages import Tool
TITLE, ORDER, TOOL, SHOWS, PROVES, PROVES_NOT = "Slow", 1, "sh", "A thing.", "One.", "Two."
def tools(): return [Tool("sh", "/bin/sh")]
def run(job):
    job.say("Asleep")
    job.call(["/bin/sh", "-c", "echo $$ >> %s; exec sleep 60"])
""" % (self.dir / "pids"))
        (self.dir / "chip").mkdir()
        (self.dir / "chip/a.sv").write_text("module a; endmodule")
        env = mock.patch.dict(os.environ, {"CHIP_STAGES": str(self.dir / "stages"), "KERNEL_EXPLORER_HOME": str(self.dir / "home")})
        env.start()
        self.addCleanup(env.stop)

        def asleep(n):
            t0 = time.monotonic()
            while time.monotonic() - t0 < 20:
                if (self.dir / "pids").exists() and len((self.dir / "pids").read_text().split()) == n:
                    return int((self.dir / "pids").read_text().split()[-1])
                time.sleep(0.05)
            raise AssertionError("it never began")

        def ended(pid):
            t0 = time.monotonic()
            while time.monotonic() - t0 < 10:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    return True
                time.sleep(0.05)
            return False
        c, ask = Client(self), {"design": str(self.dir / "chip"), "stage": "slow"}
        c.greet()
        self.assertEqual([s["id"] for s in c.tool("designs")["stages"]], ["slow"])
        self.assertIn("no argument speed", c.tool("designs", speed=1))
        self.assertIn("There is no stage fast", c.tool("run_stage", design=ask["design"], stage="fast"))
        first = c.send("tools/call", name="run_stage", arguments={**ask, "wait": 50})
        pid = asleep(1)
        self.assertEqual(c.tool("hardware")["hardware"][0]["name"], "toy")       # answered while the stage goes on
        c.put({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": first}})
        self.assertTrue(ended(pid))
        t0 = time.monotonic()
        while isinstance(got := c.tool("run_stage", **ask, wait=1), str) and time.monotonic() - t0 < 10:      # the one before is still clearing up
            time.sleep(0.1)
        self.assertEqual(got["state"], "running")
        pid = asleep(2)
        self.assertEqual(c.tool("stage_job", job=got["job"], wait=0)["doing"], "Asleep")
        c.close()
        self.assertTrue(ended(pid))

    def test_the_revision_without_a_handshake(self):
        c = Client(self, modern=True)
        got = c.ask("server/discover")["result"]
        self.assertEqual((got["resultType"], got["supportedVersions"]), ("complete", ["2026-07-28"]))
        self.assertLessEqual({"capabilities", "ttlMs", "cacheScope"}, set(got))
        self.assertEqual(c.ask("tools/list")["result"]["cacheScope"], "public")
        got = c.ask("tools/call", name="history", arguments={})["result"]
        self.assertEqual((got["resultType"], got["_meta"][mcp.META + "serverInfo"]["name"]), ("complete", "perf-explorer"))
        c.meta["_meta"][mcp.META + "protocolVersion"] = "1900-01-01"
        got = c.ask("tools/list")["error"]
        self.assertEqual((got["code"], got["data"]), (-32022, {"supported": ["2026-07-28"], "requested": "1900-01-01"}))
        c.meta["_meta"] = {mcp.META + "protocolVersion": "2026-07-28"}
        self.assertEqual(c.ask("tools/list")["error"]["code"], -32602)

    def test_mistakes(self):
        c = Client(self)
        self.assertEqual(c.ask("tools/list")["error"]["code"], -32602)      # neither greeted nor modern
        self.assertEqual(c.greet("2000-01-01")["protocolVersion"], "2025-11-25")
        c.put("{nonsense")
        got = c.get()
        self.assertEqual((got["error"]["code"], "id" in got), (-32700, False))
        c.put({"jsonrpc": "2.0", "id": None, "method": "ping"})
        self.assertEqual(c.get()["error"]["code"], -32600)
        c.put({"jsonrpc": "2.0", "method": "notifications/unheard_of"})
        self.assertEqual(c.ask("no/such")["error"]["code"], -32601)
        self.assertEqual(c.ask("tools/call", name="nope")["error"]["code"], -32602)
        self.assertIn("no argument speed", c.tool("explain", file=str(self.file), speed=1))
        self.assertIn("either file or command", c.tool("explain"))
        self.assertIn("one of: summary", c.tool("read_record", id="last", part="x"))
        self.assertIn("absolute path", c.tool("explain", file="none.toy"))
        self.assertIn("It has: sum", c.tool("explain", file=str(self.file), function="nope"))

    def test_spending_is_refused_and_cannot_be_approved(self):
        self.toy(cost="a dollar an hour")
        c = Client(self)
        c.greet()
        said = c.tool("explain", file=str(self.file))
        self.assertIn("a dollar an hour", said)
        for word in ("may_spend", "approve", "yes"):
            self.assertIn(f"no argument {word}", c.tool("explain", file=str(self.file), **{word: True}))
        self.assertIn("a dollar", c.tool("explain", file=str(self.file), inputs={"may_spend": True}))
        self.assertFalse(self.ran())
        for t in mcp.TOOLS:
            self.assertFalse([p for p in t["inputSchema"]["properties"] if re.search("spend|cost|pay|approv|yes|confirm", p)])

    def test_it_answers_while_working_and_can_be_stopped(self):
        self.file.write_text("sum sleep long")
        c = Client(self)
        c.greet()
        first, second = (c.send("tools/call", name="explain", arguments={"file": str(self.file)}) for _ in range(2))
        t0 = time.monotonic()
        while not self.ran() and time.monotonic() - t0 < 10:
            time.sleep(0.02)
        self.assertEqual(c.ask("ping")["result"], {})
        for n in (second, first):
            c.put({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": n}})
        self.assertEqual(c.tool("hardware")["hardware"][0]["name"], "toy")     # the next answer is this one's: nothing is said of the stopped
        self.assertLess(time.monotonic() - t0, 15)
        self.send_and_leave()

    def send_and_leave(self):
        c = Client(self)
        c.greet()
        c.send("tools/call", name="explain", arguments={"file": str(self.file)})
        t0 = time.monotonic()
        c.close()
        self.assertLess(time.monotonic() - t0, 6)


LUA = '''
vim.opt.rtp:prepend(%(plugin)r)
vim.cmd('runtime plugin/perfwhy.lua')
local out = {}
local function ok(name, v) out[name] = v end
local function wins()
  local t = {}
  for _, w in ipairs(vim.api.nvim_list_wins()) do
    if vim.api.nvim_win_get_config(w).relative ~= '' then
      t[#t + 1] = table.concat(vim.api.nvim_buf_get_lines(vim.api.nvim_win_get_buf(w), 0, -1, false), ' ')
    end
  end
  return t
end
local function marks()
  local t = {}
  for name, ns in pairs(vim.api.nvim_get_namespaces()) do
    if name == 'perfwhy' then
      for _, m in ipairs(vim.api.nvim_buf_get_extmarks(0, ns, 0, -1, { details = true })) do
        t[#t + 1] = (m[2] + 1) .. ':' .. m[4].virt_text[1][1]
      end
    end
  end
  return t
end
local function wait(text)
  return vim.wait(10000, function() return (wins()[1] or ''):find(text, 1, true) ~= nil end, 10)
end
local done, err = pcall(function()
  vim.cmd.edit(%(file)r)
  local main = vim.api.nvim_get_current_win()
  ok('loaded_early', package.loaded.perfwhy ~= nil)
  require('perfwhy').setup({ cmd = { %(python)r, %(cli)r } })
  vim.api.nvim_win_set_cursor(0, { 3, 4 })
  local t0 = vim.uv.hrtime()
  vim.cmd('PerfWhy')
  ok('start_ms', (vim.uv.hrtime() - t0) / 1e6)
  ok('running', wins())
  local beats, worst, last = 0, 0, vim.uv.hrtime()
  local timer = vim.uv.new_timer()
  timer:start(5, 5, vim.schedule_wrap(function()
    beats, worst, last = beats + 1, math.max(worst, vim.uv.hrtime() - last), vim.uv.hrtime()
  end))
  ok('finished', wait('Each addition'))
  timer:stop()
  ok('beats', beats)
  ok('worst_ms', worst / 1e6)
  ok('marks', marks())
  ok('window', wins())
  ok('kept_cursor', vim.api.nvim_get_current_win() == main)
  vim.api.nvim_buf_set_lines(0, 0, 0, false, { '// new' })
  vim.api.nvim_exec_autocmds('TextChanged', { buffer = 0 })
  ok('after_edit', marks())
  ok('after_edit_window', wins())
  vim.cmd('PerfWhy')
  ok('unsaved', wins())
  vim.cmd('PerfWhy! nope')
  ok('missing', wait('It has: sum'))
  vim.cmd('PerfClear')
  ok('cleared', { marks(), wins() })
  vim.cmd('silent write')
  ok('no_refresh', wins())
  require('perfwhy').setup({ on_save = true })
  vim.cmd('PerfWhy sum')
  ok('named', wait('Each addition'))
  vim.api.nvim_buf_set_lines(0, 0, 1, false, {})
  vim.cmd('silent write')
  ok('refresh', wait('Running sum') and wait('Each addition'))
  ok('refreshed', marks())
  vim.cmd('PerfWhy sum')
  vim.api.nvim_buf_set_lines(0, 0, 0, false, { '' })
  ok('edited_meanwhile', wait('You edited'))
  vim.cmd('PerfClear')
  local names = {}
  for text, row in pairs({
    ['def f(x):\\n    for i in x:\\n        g(i)\\n\\ny = 1'] = 3,
    ['static float dot(const float *a, int n)\\n{\\n  if (n) {\\n    s += a[i];\\n  }\\n}'] = 4,
    ['void a() {\\n}\\nint b(int x) {\\n  c(x);\\n}'] = 4,
    ['x = 1\\nprint(x)'] = 2,
  }) do
    vim.cmd('enew!')
    vim.api.nvim_buf_set_lines(0, 0, -1, false, vim.split(text, '\\n'))
    vim.api.nvim_buf_set_name(0, %(dir)r .. '/t' .. row .. #text .. '.toy')
    vim.cmd('silent write')
    vim.api.nvim_win_set_cursor(0, { row, 1 })
    vim.cmd('PerfWhy')
    names[#names + 1] = wins()[1]
    vim.cmd('PerfClear')
  end
  table.sort(names)
  ok('names', names)
end)
ok('error', not done and tostring(err) or '')
local f = io.open(%(out)r, 'w')
f:write(vim.json.encode(out))
f:close()
vim.cmd('qa!')
'''


@unittest.skipUnless(shutil.which("nvim"), "Neovim is not installed")
class EditorTest(Front):
    def test_the_editor_view(self):
        self.file.write_text(SOURCE + "// sleep\n")
        script, out = self.dir / "view.lua", self.dir / "out.json"
        script.write_text(LUA % {"plugin": str(PERF / "nvim"), "file": str(self.file), "python": sys.executable, "cli": str(self.cli), "out": str(out), "dir": str(self.dir)})
        ran = subprocess.run(["nvim", "--headless", "--clean", "-l", str(script)], capture_output=True, text=True, timeout=50)
        self.assertTrue(out.exists(), ran.stderr)
        got = json.loads(out.read_text())
        self.assertEqual(got["error"], "")
        self.assertFalse(got["loaded_early"])
        self.assertLess(got["start_ms"], 150)
        self.assertIn("Running sum", got["running"][0])
        self.assertTrue(got["finished"])
        self.assertGreater(got["beats"], 20)        # the editor went on while it ran
        self.assertLess(got["worst_ms"], 250)
        self.assertEqual(got["marks"], ["2:  15% compute, simulated", "3:  80% dependency, simulated"])
        self.assertIn("5x the limit (modelled)", got["window"][0])
        self.assertIn("unexplained 1%", got["window"][0])
        self.assertTrue(got["kept_cursor"])
        self.assertEqual(got["after_edit"], ["3:  15% compute, simulated (before your edit)", "4:  80% dependency, simulated (before your edit)"])
        self.assertFalse(got["after_edit_window"])
        self.assertIn("Save it", got["unsaved"][0])
        self.assertTrue(got["missing"])
        self.assertEqual(list(map(len, got["cleared"])), [0, 0])
        self.assertFalse(got["no_refresh"])
        self.assertTrue(got["named"] and got["refresh"] and got["edited_meanwhile"])
        self.assertEqual(got["refreshed"][1], "3:  80% dependency, simulated")
        self.assertEqual([re.match(r"Running (\S+)\. ", n)[1] for n in got["names"][:3]], ["b", "dot", "f"])
        self.assertRegex(got["names"][3], r"^Running t\S+\.toy\. ")       # no function there, so the file


class NeutralTest(unittest.TestCase):
    def test_the_front_names_no_hardware(self):
        for f in (PERF / "cli.py", PERF / "attempts.py", PERF / "reach.py", PERF / "closeups.py", PERF / "mcp.py", *(PERF / "nvim").rglob("*.lua")):
            for n in backends.names() + ["cuda", "nvidia", "tenstorrent", "arm64", "cpu", "gpu"]:
                self.assertNotRegex(f.read_text().lower(), rf"\b{n}\b", f)


if __name__ == "__main__":
    unittest.main()
