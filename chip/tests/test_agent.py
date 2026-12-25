"""The suite's agent tools: what they list, runs that are left going and stopped, results in parts, one run against another, and writing. About a minute, no network.
Without Verilator, only what needs no tool runs.

    python3 chip/tests/test_agent.py
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "chip"))
from chipsuite import Refused, agent, folder, jobs, past, stages, verilator  # noqa: E402

HEAD = '''import subprocess, sys, time, json
from chipsuite import Refused
from chipsuite.stages import Tool
TITLE, ORDER, TOOL, SHOWS, PROVES, PROVES_NOT = "Try", 1, "a tool", "A thing.", "One thing.", "Another."
OPTIONS = {"n": {"default": 2, "about": "how many"}, "how": {"default": "", "about": "what to do"}}
def tools(): return [Tool("sh", "/bin/sh", "1")]
'''
TRIED = HEAD + '''
def run(job):
    how, note = job.options["how"], job.settings.get("pids", "")
    keep = lambda pid: open(note, "a").write(f"{pid}\\n")
    if how == "call":
        job.say("Sleeping in a tool")
        job.call(["/bin/sh", "-c", f"echo $$ >> {note}; (sleep 77 & echo $! >> {note}; wait)"])
    if how == "beside":
        job.say("Sleeping beside it")
        subprocess.run(["/bin/sh", "-c", f"echo $$ >> {note}; sleep 77 & echo $! >> {note}; wait"])
    if how == "python":
        job.say("Counting in Python")
        while True:
            sum(range(1000))
    if how == "deaf":
        job.say("Not listening")
        while True:
            try:
                time.sleep(60)
            except Exception:
                pass
    if how == "bug":
        raise KeyError("oops")
    if how == "refuse":
        raise Refused("No clock.")
    text = (job.design.path / "a.sv").read_text()
    wide = text.count("reg")
    (job.out / "cells.csv").write_text("name,block,um\\n" + "".join(f"c{i},{'left' if i % 2 else 'right'},{i * 1.5}\\n" for i in range(400)))
    (job.out / "log.txt").write_text("".join(f"line {i}{' slack here' if i % 100 == 0 else ''}\\n" for i in range(1, 1001)))
    (job.out / "deep.json").write_text(json.dumps({"paths": [{"n": i, "steps": list(range(40))} for i in range(300)]}))
    (job.out / "raw.gds").write_bytes(b"\\0\\1" * 50)
    (job.out / "secret.txt").write_text("not named")
    return {"status": "pass", "answer": f"{wide} registers.", "messages": [{"level": "warning", "file": "a.sv", "line": 1, "text": f"width {wide}"}, {"level": "info", "text": "always here"}],
            "numbers": [{"name": "Registers", "value": wide, "source": "counted"}, {"name": "Power", "value": 900 * wide, "unit": "nW", "source": "estimated", "basis": "toy"} if wide < 2 else
                        {"name": "Power", "value": 0.9 * wide, "unit": "µW", "source": "estimated", "basis": "toy"},
                        {"name": "Slack", "value": 1.0, "unit": "ns", "source": "estimated", "basis": f"corner {job.options['n']}"}],
            "tables": [{"title": "All", "columns": ["i"], "rows": [[i] for i in range(200)], "source": "counted"}],
            "outputs": [{"file": f, "about": "a file"} for f in ("cells.csv", "log.txt", "deep.json", "raw.gds")], "data": {"run": {"clock": {"period_ns": job.options["n"]}}}}
'''


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="suite-agent-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"KERNEL_EXPLORER_HOME": str(self.tmp / "home")})
        env.start()
        self.addCleanup(env.stop)
        self.at = self.tmp / "design"
        self.at.mkdir()
        self.pids = self.tmp / "pids"
        (self.at / "a.sv").write_text("module a(input clk);\n  reg x;\nendmodule\n")
        (self.at / "chip.json").write_text(json.dumps({"top": "a", "stages": {"tried": {"pids": str(self.pids)}}}))

    def tried(self):
        for name, text in (("tried", TRIED), ("runs", HEAD + "RUNS_CODE = True\ndef run(job): return {'status': 'pass', 'answer': 'Ran.'}\n"),
                           ("gone", HEAD.replace('Tool("sh", "/bin/sh", "1")', 'Tool("nothing", None, "", "buy one")') + "def run(job): pass\n")):
            (self.tmp / "stages" / name).mkdir(parents=True)
            (self.tmp / "stages" / name / "stage.py").write_text(text)
        os.environ["CHIP_STAGES"] = str(self.tmp / "stages")
        where = mock.patch.object(stages, "STAGES", self.tmp / "stages")
        where.start()
        self.addCleanup(where.stop)
        for d in (stages._loaded, stages._tools):
            d.clear()
            self.addCleanup(d.clear)

    def call(self, name, **args):
        return agent.call(name, args)

    def go(self, stage="tried", wait=30, **more):
        return self.call("run_stage", design=str(self.at), stage=stage, wait=wait, **more)

    def refused(self, words, name, **args):
        with self.assertRaisesRegex(Refused, words):
            self.call(name, **args)

    def leftovers(self):
        """The processes the stage wrote down that are still there, once they had a moment to go."""
        ends = time.monotonic() + 5
        while True:
            there = [p for p in self.pids.read_text().split() if subprocess.run(["ps", "-o", "stat=", "-p", p], capture_output=True, text=True).stdout.strip()[:1] not in ("", "Z")]
            if not there or time.monotonic() > ends:
                return there
            time.sleep(0.1)


class Listing(Case):
    def test_what_there_is(self):
        self.tried()
        got = self.call("designs")
        by = {s["id"]: s for s in got["stages"]}
        self.assertEqual((by["tried"]["ready"], by["tried"]["runs_code"], by["runs"]["runs_code"], by["gone"]["ready"], by["gone"]["get"]), (True, False, True, False, ["buy one"]))
        self.assertIn("nothing", by["gone"]["why"])
        self.assertIn("FIFO", [d["title"] for d in got["designs"]])
        one = self.call("designs", design=str(self.at))
        self.assertEqual((one["top"], one["can_be_changed_here"], {s["id"]: s["status"] for s in one["stages"]}), ("a", False, {"tried": "not run yet", "runs": "not run yet", "gone": "can't run here"}))
        self.assertEqual(self.call("designs", design=str(self.at), file="a.sv", offset=1, limit=1), {"file": "a.sv", "text": "2:   reg x;", "next_offset": 2, "total_lines": 3})
        self.refused("not in the design", "designs", design=str(self.at), file="../pids")
        self.refused("absolute", "designs", design="some/where")
        self.refused("no argument", "designs", desing="x")
        self.refused("type integer", "designs", design=str(self.at), file="a.sv", offset=True)
        self.refused("buy|nothing", "run_stage", design=str(self.at), stage="gone")


class Running(Case):
    def setUp(self):
        super().setUp()
        self.tried()

    def test_the_designs_own_code_runs_only_when_asked_for(self):
        self.refused("without a sandbox. Nothing ran", "run_stage", design=str(self.at), stage="runs")
        self.refused("without a sandbox", "run_stage", design=str(self.at), stage="runs", run_code=False)
        self.assertIsNone(stages.kept(folder.Folder(self.at), "runs"))
        self.assertEqual(self.go("runs", run_code=True)["status"], "pass")
        self.assertIn("WITHOUT A SANDBOX", agent.TOOLS["run_stage"]["description"])

    def test_what_goes_wrong_is_said(self):
        with self.assertRaisesRegex(Refused, "No clock"):
            self.go(options={"how": "refuse"})
        with self.assertRaisesRegex(Refused, "KeyError.*oops"):
            self.go(options={"how": "bug"})
        with self.assertRaisesRegex(Refused, "no option m"):
            self.go(options={"m": 1})
        self.refused("isn't a job|is not a job", "stage_job", job="../../x")
        self.refused("There is no job", "stage_job", job="0123456789")

    def left(self, how, said):
        got = self.go(wait=0, options={"how": how})
        self.assertEqual(got["state"], "running")
        ends = time.monotonic() + 20
        while (now := self.call("stage_job", job=got["job"], wait=0))["doing"] != said and time.monotonic() < ends:
            time.sleep(0.05)
        self.assertEqual(now["doing"], said)
        return got["job"]

    def stops(self, how, said, within=6):
        before = self.go()["run"]
        job = self.left(how, said)
        if how in ("call", "beside"):
            ends = time.monotonic() + 10
            while (not self.pids.exists() or len(self.pids.read_text().split()) < 2) and time.monotonic() < ends:
                time.sleep(0.05)
            self.assertEqual(len(self.pids.read_text().split()), 2)
        with self.assertRaisesRegex(Refused, "already running"):
            self.go()
        t0 = time.monotonic()
        self.assertEqual(self.call("stage_job", job=job, stop=True)["state"], "stopped")
        self.assertLess(time.monotonic() - t0, within)
        self.assertFalse(jobs.alive(jobs.at(job)))
        self.assertEqual(self.call("stage_job", job=job, wait=0)["state"], "stopped")
        if self.pids.exists():
            self.assertEqual(self.leftovers(), [])
        d = folder.Folder(self.at)
        self.assertEqual(stages.kept(d, "tried")["run"], before)             # the last result is as it was
        self.assertEqual(self.go()["run"], before + 1)                        # and the next run can start, and clears what was left
        self.assertEqual([p.name for p in stages.place(d, "tried").parent.iterdir() if p.name.startswith(".tried-")], [])

    def test_a_tool_is_stopped_with_what_it_started(self):
        self.stops("call", "Sleeping in a tool")

    def test_a_program_started_without_the_job_is_stopped_too(self):
        self.stops("beside", "Sleeping beside it")

    def test_work_in_python_is_stopped(self):
        self.stops("python", "Counting in Python")

    def test_a_stage_that_doesnt_listen_is_ended(self):
        with mock.patch.object(jobs.stop, "__defaults__", (1,)):
            self.stops("deaf", "Not listening", 8)

    def test_a_run_ends_with_the_server_that_asked(self):
        server = subprocess.Popen(["/bin/sleep", "60"])
        self.addCleanup(server.wait)
        self.addCleanup(server.kill)
        with mock.patch.dict(os.environ, {"CHIP_JOB_UNTIL": str(server.pid)}):
            job = self.left("call", "Sleeping in a tool")
        server.kill()
        server.wait()
        self.assertEqual(jobs.wait(job, 15)["state"], "stopped")
        self.assertEqual(self.leftovers(), [])

    def test_whoever_waits_and_leaves_takes_the_run_along(self):
        p = subprocess.Popen([sys.executable, ROOT / "explorer.py", "chip", "agent", "run_stage", json.dumps({"design": str(self.at), "stage": "tried", "wait": 50, "options": {"how": "call"}})], stdout=subprocess.DEVNULL)
        ends = time.monotonic() + 20
        while (not self.pids.exists() or len(self.pids.read_text().split()) < 2) and time.monotonic() < ends:
            time.sleep(0.05)
        p.send_signal(signal.SIGTERM)
        p.wait(15)
        self.assertEqual(self.leftovers(), [])


class Results(Case):
    def setUp(self):
        super().setUp()
        self.tried()
        self.first = self.go(note="first")

    def read(self, **more):
        return self.call("stage_result", design=str(self.at), stage="tried", **more)

    def test_a_summary_and_its_parts(self):
        got = self.read()
        self.assertLess(len(json.dumps(got)), 6000)
        self.assertEqual((got["run"], got["status"], got["message_counts"], got["tables"][0]["rows"], got["files_changed_since"]), (1, "pass", {"warning": 1, "info": 1}, 200, False))
        self.assertEqual((got["proves"], got["proves_not"]), ("One thing.", "Another."))
        page = self.read(part=got["tables"][0]["part"], offset=190)
        self.assertEqual((len(page["items"]), page["total"], "next_offset" in page), (10, 200, False))
        self.assertEqual(self.read(part="data/run/clock/period_ns")["value"], 2)
        self.refused("There is no 'nope'", "stage_result", design=str(self.at), stage="tried", part="nope")

    def test_files_in_parts(self):
        got = self.read(file="log.txt", limit=3)
        self.assertEqual((got["text"], got["next_offset"]), ("1: line 1\n2: line 2\n3: line 3", 3))
        self.assertEqual(self.read(file="log.txt", offset=998)["text"], "999: line 999\n1000: line 1000 slack here")
        got = self.read(file="log.txt", find="SLACK", limit=2)
        self.assertEqual((got["text"], got["next_offset"]), ("100: line 100 slack here\n200: line 200 slack here", 2))
        self.assertEqual(self.read(file="log.txt", find="slack", offset=2, limit=1)["text"], "300: line 300 slack here")
        self.assertEqual(self.read(file="log.txt", find="slack", around=1, limit=5)["text"], "99: line 99\n100: line 100 slack here\n101: line 101\n…\n199: line 199")
        got = self.read(file="cells.csv", where="block=left; um>300", sort="-um", limit=2)
        self.assertEqual((got["columns"], got["rows"], got["total"], got["next_offset"]), (["name", "block", "um"], [["c399", "left", "598.5"], ["c397", "left", "595.5"]], len(range(201, 400, 2)), 2))
        seen, at = [], 0
        while at is not None:                                               # every row once, whatever the size of a page
            page = self.read(file="cells.csv", offset=at, limit=500)
            seen, at = seen + page["rows"], page.get("next_offset")
        self.assertEqual([r[0] for r in seen], [f"c{i}" for i in range(400)])
        self.refused("There is no column x", "stage_result", design=str(self.at), stage="tried", file="cells.csv", sort="x")
        self.assertEqual(self.read(file="deep.json", part="paths/7/n")["value"], 7)
        self.assertLess(len(json.dumps(self.read(file="deep.json"))), 10_000)
        got = self.read(file="raw.gds")
        self.assertEqual((got["bytes"], "text" in got), (100, False))

    def test_only_what_the_result_names(self):
        for name in ("secret.txt", "result.json", "../tried/log.txt", str(self.at / "a.sv"), "/etc/hosts", "."):
            self.refused("has no output", "stage_result", design=str(self.at), stage="tried", file=name)
        log = stages.place(folder.Folder(self.at), "tried") / "log.txt"
        log.unlink()
        log.symlink_to(self.at / "a.sv")
        self.refused("own files", "stage_result", design=str(self.at), stage="tried", file="log.txt")

    def test_a_change_against_the_run_before(self):
        self.assertIsNone(self.first["since_last"])
        (self.at / "a.sv").write_text("module a(input clk);\n  reg x;\n  reg y;\nendmodule\n")
        self.assertTrue(self.read()["files_changed_since"])
        since = self.go(note="one more register")["since_last"]
        self.assertEqual((since["before"], since["changed"]), ({"run": 1, "status": "pass", "note": "first"}, {"files": [{"file": "a.sv", "what": "changed", "places": 1, "added": 1, "removed": 0}]}))
        self.assertEqual({n["name"]: (n["before"], n["now"], n["change"], n["percent"], n["unit"]) for n in since["numbers"]},
                         {"Registers": (1, 2, 1, 100.0, ""), "Power": (0.9, 1.8, 0.9, 100.0, "µW")})                       # nW became µW
        self.assertEqual((since["same_numbers"], since["new_messages"], since["gone_messages"], since["notes"]), (1, 1, 1, []))
        got = self.call("compare_runs", design=str(self.at), stage="tried", diff=True)
        self.assertIn("+  reg y;", got["diff"])
        self.assertEqual((got["messages"]["new"][0]["text"], got["messages"]["gone"][0]["text"]), ("width 2", "width 1"))
        got = self.go(options={"n": 3})["since_last"]
        self.assertEqual((got["changed"]["options"], got["changed"]["aims"], got["not_compared"]), ({"n": [2, 3]}, {"run/clock/period_ns": [2, 3]}, 1))
        self.assertIn("like for like", got["notes"][0])
        got = self.call("compare_runs", design=str(self.at), stage="tried", before=1, now=3)
        self.assertIn("Both the files and the options", got["notes"][0])
        self.assertIn("corner 2; then estimated, corner 3", got["not_compared"][0]["why"])
        self.assertIn("Nothing changed", self.go(options={"n": 3})["since_last"]["notes"][0])
        runs = self.call("compare_runs", design=str(self.at), stage="tried", list=True)
        self.assertEqual([r["note"] for r in runs["runs"]], ["first", "one more register", "", ""])
        self.refused("no run 9. The runs kept are 1, 2, 3, 4", "compare_runs", design=str(self.at), stage="tried", before=1, now=9)

    def test_what_was_aimed_at_is_found_in_the_options_and_the_data(self):
        self.assertEqual(past.setup({"period": 2.0, "paths": [{"period": 1}], "a": {"b": {"process": "x", "c": {"corner": "too deep"}}}}), {"period": 2.0, "a/b/process": "x"})
        self.assertEqual(past.setup(None), {})

    def test_the_oldest_runs_go(self):
        with mock.patch.object(past, "KEEP", 3):
            for _ in range(4):
                stages.run("tried", folder.Folder(self.at))
        self.assertEqual(past.numbers_of(stages.place(folder.Folder(self.at), "tried")), [3, 4, 5])


class Writing(Case):
    def change(self, **args):
        return self.call("change_design", design=str(self.at), **args)

    def test_only_a_listed_designs_own_files(self):
        self.refused("isn't on the list", "change_design", design=str(self.at), file="a.sv", old="reg x", new="reg z")
        folder.add(str(self.at))
        self.assertEqual(self.change(file="a.sv", old="reg x", new="reg z"), {"saved": True, "file": "a.sv", "line": 2, "wrong_with_the_design": []})
        self.assertIn("reg z", (self.at / "a.sv").read_text())
        for old, words in (("reg q", "isn't in"), ("module", "2 times"), ("", "isn't in")):
            self.refused(words, "change_design", design=str(self.at), file="a.sv", old=old, new="")
        self.refused("is there already", "change_design", design=str(self.at), file="a.sv", new="x")
        self.assertTrue(self.change(file="b.sv", new="module b; endmodule\n")["saved"])
        (self.tmp / "out.sv").write_text("mine")
        (self.at / "link.sv").symlink_to(self.tmp / "out.sv")
        for name in ("../out.sv", str(self.tmp / "out.sv"), "link.sv"):
            self.refused("not in the design", "change_design", design=str(self.at), file=name, old="mine", new="yours")
        self.refused("not in the design", "change_design", design=str(self.at), file="../new.sv", new="x")
        for name in ("run.py", ".hidden.sv", "run.sh"):
            self.refused("can't be saved", "change_design", design=str(self.at), file=name, new="x")
        self.assertEqual((self.tmp / "out.sv").read_text(), "mine")
        self.refused("comes with the explorer", "change_design", design=str(ROOT / "chip/designs/fifo"), file="fifo.sv", old="endmodule", new="")


@unittest.skipUnless(verilator.tool().path, "needs Verilator")
class Simulating(Case):
    def test_a_real_simulation_is_stopped_halfway(self):
        (self.at / "a.sv").write_text("module a(input clk, output reg [31:0] n = 0); always @(posedge clk) n <= n + 1; endmodule\n")
        (self.at / "a_tb.sv").write_text("module a_tb; reg clk = 0; wire [31:0] n; a dut(.*); always #1 clk = ~clk;\n initial begin wait (n == 32'hffffffff); assert (n == 0); $finish; end endmodule\n")
        (self.at / "chip.json").write_text('{"top": "a"}')
        got = self.go("simulate", wait=0, run_code=True, options={"seconds": 600})
        ends = time.monotonic() + 300
        while got.get("doing") != "Running the testbench…" and time.monotonic() < ends:
            got = self.call("stage_job", job=got["job"], wait=1)
        place = stages.place(folder.Folder(self.at), "simulate").parent
        ends = time.monotonic() + 20
        while not [p for p in place.glob(".simulate-*/signals.vcd") if p.stat().st_size > 100_000] and time.monotonic() < ends:
            time.sleep(0.1)
        self.assertTrue(list(place.glob(".simulate-*/signals.vcd")), "it is under way, and recording")
        program = json.loads((jobs.at(got["job"]) / "state.json").read_text())["program"]
        self.assertIn("built", subprocess.run(["ps", "-o", "command=", "-p", str(program)], capture_output=True, text=True).stdout)
        t0 = time.monotonic()
        self.assertEqual(self.call("stage_job", job=got["job"], stop=True)["state"], "stopped")
        self.assertLess(time.monotonic() - t0, 5)
        self.pids.write_text(str(program))
        self.assertEqual((self.leftovers(), list(place.glob(".simulate-*")), stages.kept(folder.Folder(self.at), "simulate")), ([], [], None))
        self.assertEqual(self.go("simulate", run_code=True, options={"seconds": 1}, wait=50)["status"], "fail")            # and it can run again


if __name__ == "__main__":
    unittest.main()
