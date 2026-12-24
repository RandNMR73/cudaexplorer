"""The Tenstorrent backend, from small logs: real ones cut down (saved/README.md), and ones written here with a known answer.

No card, no network, no TT-NN. The made logs show that evidence leads to the right cause; whether a card gives that evidence is what
`remote.py grade` is for, and it has not been run.
"""
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PERF = HERE.parents[2]
sys.path[:0] = [str(PERF), str(HERE)]
import backends  # noqa: E402
import check  # noqa: E402
import made  # noqa: E402
import record  # noqa: E402

tt = backends.load("tt")
from perf_backend_tt import chips, explain, logs, noc, run  # noqa: E402

SAVED = HERE / "saved"
CORES = [(x, y) for x in range(1, 9) for y in range(1, 6)]
WH, BH = chips.CHIPS["wormhole_b0"], chips.CHIPS["blackhole"]


def causes(rec):
    return {c["id"]: c for c in rec["causes"]}


class Made(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def ask(self, fill, function="1", events=None, **k):
        log = made.Log(self.dir, **k)
        fill(log)
        log.save()
        if events:
            made.trace(self.dir, events)
        return self.why(self.dir / "profile_log_device.csv", function)

    def why(self, path, function=None):
        rec = backends.why(backends.Request(path=Path(path), function=function), "tt")
        self.assertEqual(record.problems(rec), [])
        self.assertNotIn("measured", json.dumps([rec["causes"], rec["units"], rec["metric"]]), "a saved report was measured elsewhere")
        return rec


class Real(Made):
    def test_blackhole_matmul_and_the_other_clock(self):
        path = SAVED / "blackhole_matmul" / "ops_perf_results.csv"
        log = logs.load(path)
        self.assertEqual((log.arch, log.clock, log.grid), ("blackhole", 1.35e9, 120))
        rows = {r["GLOBAL CALL COUNT"]: r for r in csv.DictReader(path.read_text(encoding="utf-8").splitlines())}
        for r in log.runs:
            told = float(rows[str(r.id)]["DEVICE FW DURATION [ns]"])
            self.assertGreater(told, 1e12, "tt-metal's own number mixes two clocks: three hours for a program")
            self.assertLess((r.end - r.start) / log.clock, 1e-3)
        self.assertTrue(any("different start" in n for n in log.notes))
        rec = self.why(path, "Matmul")
        self.assertEqual(record.main_cause(rec), "compute")
        self.assertEqual(causes(rec)["compute"]["source"], "modelled")
        self.assertGreater(rec["unexplained"], 0.1, "zones alone can't explain everything, and it says so")
        self.assertTrue(any("TT_METAL_PROFILER_SUM" in c for c in rec["caveats"]))
        self.assertFalse([a for a in rec["advice"] if a["cause"] == "compute"], "it is at LoFi already")

    def test_wormhole_durations_are_tt_metals(self):
        path = SAVED / "wormhole_n300" / "ops_perf_results.csv"
        log = logs.load(path)
        seen = 0
        for r in log.runs:
            if r.op == "Embeddings":
                self.assertAlmostEqual((r.end - r.start) / log.clock * 1e9, float(r.row["DEVICE FW DURATION [ns]"]), delta=1)
                seen += 1
        self.assertTrue(seen)
        rec = self.why(path, "AllGather")
        self.assertEqual(record.main_cause(rec), "transfer")

    def test_trace_with_barriers(self):
        ev = logs.noc_trace(SAVED / "noc_allgather.json")
        self.assertTrue(all(e["type"] for e in ev))
        t = noc.traffic(ev, WH, {})
        self.assertTrue(t.fabric)
        f = next(iter(t.flows.values()))
        self.assertTrue(f.exact)
        self.assertGreater(sum(x.waiting for x in t.flows.values()), 0)


class Causes(Made):
    """One log a cause: 40 of 64 cores, 100 us."""

    def even(self, **k):
        return lambda log: [log.core(c, 1000, 101_000, **k) for c in CORES]

    def test_math(self):
        rec = self.ask(self.even(front=5000, back=0, counters={"MATH_COUNTER": 90_000}))
        self.assertEqual(record.main_cause(rec), "compute")
        self.assertAlmostEqual(causes(rec)["compute"]["share"], 0.9, delta=0.01)
        self.assertLess(rec["unexplained"], 0.06)

    def test_a_wait_under_math_is_free(self):
        rec = self.ask(self.even(front=60_000, back=20_000, counters={"MATH_COUNTER": 90_000}))
        self.assertAlmostEqual(causes(rec)["compute"]["share"], 0.9, delta=0.01)
        self.assertAlmostEqual(causes(rec)["dependency"]["share"], 0.1, delta=0.01)

    def test_unpack_and_pack(self):
        rec = self.ask(self.even(front=0, back=0, counters={"MATH_COUNTER": 20_000, "WAITING_FOR_SRCA_VALID": 70_000, "WAITING_FOR_SRCB_VALID": 60_000}))
        self.assertEqual((record.main_cause(rec), causes(rec)["dependency"]["detail"]), ("dependency", "unpack-bound"))
        self.assertAlmostEqual(causes(rec)["dependency"]["share"], 0.7, delta=0.01, msg="waits that overlap are not added")
        rec = self.ask(self.even(front=0, back=0, counters={"MATH_COUNTER": 20_000, "WAITING_FOR_NONFULL_SEM_1": 70_000}))
        self.assertEqual(causes(rec)["dependency"]["detail"], "pack-bound")

    def test_instructions_late(self):
        rec = self.ask(self.even(front=0, back=0, counters={"MATH_COUNTER": 20_000, "MATH_INSTRN_AVAILABLE_1": 20_000, "THREAD_STALLS_1": 5000}))
        self.assertEqual(record.main_cause(rec), "frontend")

    def test_a_buffer_wait_without_a_trace(self):
        rec = self.ask(self.even(front=80_000, back=0, counters={"MATH_COUNTER": 15_000}))
        self.assertEqual((record.main_cause(rec), causes(rec)["dependency"]["detail"]), ("dependency", "waiting on a circular buffer (input)"))
        self.assertTrue(any(s["name"] == "kernel" for s in rec["spans"]))

    def starved(self, events):
        return self.ask(self.even(front=80_000, back=0, counters={"MATH_COUNTER": 15_000}), events=events)

    def test_dram_bandwidth(self):
        dram = [c[n] for n in (0, 1) for c in WH.channels]
        # 40 cores x 98 reads x 6 KB in 100 us is 240 GB/s of 288
        rec = self.starved([made.event("READ", c, 1000 * k, dram[(k + i) % 12], 6144, noc=(i + k) % 2) for i, c in enumerate(CORES) for k in range(1, 99)])
        self.assertEqual((record.main_cause(rec), causes(rec)["memory"]["detail"]), ("memory", "DRAM bandwidth"))
        self.assertEqual(causes(rec)["memory"]["source"], "modelled")
        self.assertTrue(rec["moves"])
        self.assertAlmostEqual(sum(m["bytes"] for m in rec["moves"]), 40 * 98 * 6144)
        self.assertIn("GDDR6", rec["limit"]["reason"])

    def test_one_channel(self):
        rec = self.starved([made.event("READ", c, 2000 * k, WH.channels[3][k % 3], 1024) for c in CORES for k in range(1, 50)])
        self.assertEqual(causes(rec)["memory"]["detail"], "one DRAM channel")

    def test_small_reads(self):
        rec = self.starved([made.event("READ", c, 500 * k, WH.channels[(k + i) % 6][0], 64) for i, c in enumerate(CORES) for k in range(1, 200)])
        self.assertEqual((record.main_cause(rec), causes(rec)["memory"]["detail"]), ("memory", "small NoC transfers"))

    def test_waiting_for_another_core(self):
        ev = []
        for i, c in enumerate(CORES):
            ev += [made.event("READ", c, 90_000 + 1000 * k, WH.channels[k][0], 2048) for k in range(4)] + [made.event("SEMAPHORE_INC", c, 95_000, CORES[(i + 1) % 40], 0)]
        self.assertEqual(record.main_cause(self.starved(ev)), "sync")

    def test_a_risc_v_core_doing_the_work(self):
        """No compute kernel: both data cores are there the whole time, with long gaps nothing on the NoC explains."""
        ev = [made.event("READ", c, 20_000 * k, WH.channels[k][0], 4096) for c in CORES for k in range(5)]
        rec = self.ask(self.even(compute=False), events=ev)
        self.assertEqual(record.main_cause(rec), "scalar")
        self.assertEqual(causes(rec)["scalar"]["source"], "modelled")

    def test_uneven(self):
        rec = self.ask(lambda log: [log.core(c, 1000, 101_000 if c == (1, 1) else 21_000, free=101_000, front=0, back=0, counters={"MATH_COUNTER": 100_000 if c == (1, 1) else 20_000}) for c in CORES])
        self.assertEqual(record.main_cause(rec), "imbalance")
        self.assertAlmostEqual(causes(rec)["imbalance"]["share"], 0.78, delta=0.01)
        self.assertAlmostEqual(rec["limit"]["value"], (100_000 + 39 * 20_000) / 64 * 1e-9, delta=1e-9)

    def test_few_cores(self):
        rec = self.ask(lambda log: [log.core(c, 1000, 101_000, front=0, back=0, counters={"MATH_COUNTER": 95_000}) for c in CORES[:4]])
        self.assertEqual(record.main_cause(rec), "occupancy")
        self.assertAlmostEqual(causes(rec)["occupancy"]["share"], 60 / 64, delta=0.001)

    def test_many_small_programs(self):
        def fill(log):
            for i in range(10):
                for c in CORES[:20] if i == 0 else CORES:
                    log.core(c, 1000 + 50_000 * i, 6000 + 50_000 * i, run=i + 1)
        rec = self.ask(fill, function=None)
        self.assertEqual((record.main_cause(rec), causes(rec)["launch"]["detail"]), ("launch", "gaps between operations"))
        self.assertTrue(any("first time" in c for c in rec["caveats"]))

    def test_nothing_known_stays_unexplained(self):
        rec = self.ask(self.even())
        self.assertIsNone(record.main_cause(rec))
        self.assertGreater(rec["unexplained"], 0.95)
        self.assertIn("can't say why", rec["answer"])

    def test_reading_counters_is_not_the_programs_time(self):
        rec = self.ask(lambda log: [log.core(c, 1000, 101_000, free=161_000, front=0, back=0, counters={"MATH_COUNTER": 95_000}) for c in CORES])
        self.assertLess(rec["metric"]["value"], 101e-6)

    def test_streaming_waits(self):
        def fill(log):
            for c in CORES:
                log.core(c, 1000, 101_000)
                log.zone(c, "TRISC_0", "SYNC-CB-WAIT", 2000, 82_000, 1)
                log.zone(c, "NCRISC", "SYNC-SEM-WAIT", 2000, 80_000, 1)
        rec = self.ask(fill)
        self.assertEqual((record.main_cause(rec), causes(rec)["sync"]["source"]), ("sync", "recorded"))

    def test_passes_join_only_the_same_programs(self):
        for name, cores in (("a", CORES), ("b", CORES), ("c", CORES[:3])):
            log = made.Log(self.dir / name)
            for c in cores:
                log.core(c, 1000, 101_000, front=80_000)
            log.save()
            made.trace(self.dir / name, [made.event("READ", c, 500 * k, (0, 0), 64) for c in cores for k in range(200)])
        first, same, other = (logs.device_log(self.dir / n / "profile_log_device.csv") if n == "a" else logs.load(self.dir / n) for n in "abc")
        self.assertIn("not used", logs.join(first, other, "noc")[0])
        self.assertEqual(logs.join(first, same, "noc"), [])
        self.assertEqual(record.main_cause(explain.record(first, "1")), "memory")

    def test_lines_from_the_calls(self):
        def fill(log):
            for i in range(3):
                log.core((1, 1), 1000 + 50_000 * i, 41_000 + 50_000 * i, run=i + 1)
        (self.dir / "calls.json").write_text(json.dumps([["ttnn.from_torch", "a.py", 3], ["ttnn.add", "a.py", 9], ["ttnn.add", "a.py", 9], ["ttnn.sum", "a.py", 12]]))
        rec = self.ask(fill, function=None)
        self.assertEqual({(l["file"], l["line"]) for l in rec["lines"]}, {("a.py", 9), ("a.py", 12)})
        (self.dir / "calls.json").write_text(json.dumps([["ttnn.add", "a.py", 9]]))
        rec = self.why(self.dir / "profile_log_device.csv")
        self.assertEqual(rec["lines"], [])
        self.assertTrue(any("can't be matched" in c for c in rec["caveats"]))


class Broken(Made):
    def test_files_that_are_not_logs(self):
        for text in ("", "a,b\n1,2\n", "ARCH: blackhole, CHIP_FREQ[MHz]: 0\nx\n", "ARCH: blackhole, CHIP_FREQ[MHz]: 1350\nfoo, bar\n", "\n".join(made.Log(self.dir).rows)):
            (self.dir / "profile_log_device.csv").write_text(text)
            with self.assertRaises(logs.BadLog):
                logs.load(self.dir / "profile_log_device.csv")

    def test_cut_off_log(self):
        log = made.Log(self.dir)
        for c in CORES:
            log.core(c, 1000, 101_000)
        log.rows = log.rows[:-3] + ["0,1", "0,x,1,BRISC,1,2,3,4,,,z,ZONE_START,0,,"]
        log.save()
        rec = self.why(self.dir / "profile_log_device.csv", "1")
        self.assertTrue(any("left out" in c for c in rec["caveats"]))

    def test_unknown_operation(self):
        with self.assertRaisesRegex(LookupError, "Matmul"):
            tt.why(backends.Request(path=SAVED / "blackhole_matmul" / "ops_perf_results.csv", function="nope"))


class Routes(unittest.TestCase):
    def test_both_nocs(self):
        self.assertEqual(WH.hops((1, 1), (3, 4), 0), 5)
        self.assertEqual(WH.hops((1, 1), (3, 4), 1), 8 + 9)
        for chip in (WH, BH):
            for a, b in (((1, 1), (3, 4)), ((9, 11), (0, 0)), ((2, 2), (2, 2))):
                for n in (0, 1):
                    self.assertEqual(len(list(chip.path(a, b, n))), chip.hops(a, b, n))

    def test_channels(self):
        self.assertEqual((len(WH.channels), len(BH.channels)), (6, 8))
        self.assertEqual(WH.dram_channel((5, 9)), 3)
        self.assertIsNone(WH.dram_channel((1, 1)))


class Ways(Made):
    def test_complete(self):
        self.assertEqual(check.missing("tt"), [])

    def test_no_card_no_grade(self):
        if run.cards():
            self.skipTest("there is a card here")
        got = check.grade("tt", say=lambda *_: None)
        self.assertFalse(any(c["ok"] for c in got["checks"].values()))
        self.assertTrue(all("no Tenstorrent card" in r["error"] for r in got["rows"]))

    def test_the_command_and_mcp_give_the_same_record(self):
        file = str(SAVED / "blackhole_matmul" / "ops_perf_results.csv")
        env = {**os.environ, "KERNEL_EXPLORER_HOME": str(self.dir / "home")}
        r = subprocess.run([sys.executable, str(PERF / "cli.py"), "why", f"{file}:Matmul", "--json"], capture_output=True, text=True, env=env, timeout=60)
        said = json.loads(r.stdout)
        ask = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
               {"jsonrpc": "2.0", "method": "notifications/initialized"},
               {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "explain", "arguments": {"file": file, "function": "Matmul"}}}]
        with subprocess.Popen([sys.executable, str(PERF / "mcp.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env) as p:
            p.stdin.write("".join(json.dumps(m) + "\n" for m in ask))
            p.stdin.flush()
            while json.loads(line := p.stdout.readline()).get("id") != 2:
                pass
            p.stdin.close()
        self.assertFalse(json.loads(line)["result"].get("isError"), line)
        kept = sorted((self.dir / "home" / "records").glob("*.json"), key=lambda f: json.loads(f.read_text())["when"])
        self.assertEqual(len(kept), 2)
        self.assertEqual(json.loads(kept[1].read_text())["record"], said)

    def test_the_planted_programs_say_they_have_not_run_on_a_card(self):
        # Change this with the logs of a real run beside it, not before.
        cases = json.loads((PERF / "backends/tt/planted/cases.json").read_text())
        self.assertEqual([c["run_on_card"] for c in cases], [False] * 16)

    def test_source_code_is_refused(self):
        (self.dir / "k.cpp").write_text("int main() {}")
        with self.assertRaisesRegex(run.NoCard, "can't time"):
            backends.why(backends.Request(path=self.dir / "k.cpp"), "tt")

    def test_host_names(self):
        for bad in ("-oProxyCommand=x", "a b", "a;b", ""):
            with self.assertRaises(ValueError):
                run.Place(bad)

    def remote(self, *args, ssh=True):
        """remote.py with an `ssh` that runs the command here, and a TT-NN that pretends."""
        fake = self.dir / "bin"
        fake.mkdir(exist_ok=True)
        (fake / "ssh").write_text(f'#!/bin/sh\necho "$@" >> "{self.dir}/said"\nwhile [ "$1" = "-o" ]; do shift 2; done\nshift\nexec /bin/sh -c "$1"\n')
        (fake / "ssh").chmod(0o755)
        (self.dir / "tmp").mkdir(exist_ok=True)
        env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", "PYTHONPATH": str(HERE / "fake"), "TMPDIR": str(self.dir / "tmp"), "KERNEL_EXPLORER_HOME": str(self.dir / "home")}
        return subprocess.run([sys.executable, str(HERE.parent / "remote.py"), *args], capture_output=True, text=True, env=env, cwd=self.dir, timeout=120)

    def test_a_machine_without_a_card_is_refused(self):
        r = self.remote("grade", "box")
        self.assertEqual(r.returncode, 2)
        self.assertIn("no Tenstorrent card in box", r.stderr)

    def test_a_stand_in_runs_everything_and_grades_nothing(self):
        r = self.remote("grade", "box", "--stand-in", "--keep", "kept", "--only", "summary.py")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("STAND-IN", r.stdout)
        self.assertNotIn("pass  ", r.stdout)
        self.assertIn("got occupancy", r.stdout)
        got = json.loads((self.dir / "kept" / "stand-in.json").read_text())
        self.assertTrue(got["stand_in"])
        self.assertTrue(got["rows"][0]["proof"]["stand_in"])
        self.assertFalse((self.dir / "kept" / "grade.json").exists())
        self.assertEqual(list((self.dir / "tmp").iterdir()), [], "nothing is left behind")
        r = self.remote("run", "box", f"{HERE.parent / 'planted' / 'summary.py'}:Generic", "--stand-in", "--json")
        rec = json.loads(r.stdout)
        self.assertEqual(rec["metric"]["source"], "simulated")
        self.assertIn("STAND-IN", rec["caveats"][0])
        r = self.remote("again", "kept")
        self.assertIn("got occupancy", r.stdout)
        self.assertIn("not a grade", r.stderr)

    def test_a_program_that_fails_says_what_it_said(self):
        (self.dir / "bad.py").write_text("raise SystemExit('the weights are missing')")
        r = self.remote("run", "box", "bad.py", "--stand-in")
        self.assertEqual(r.returncode, 2)
        self.assertIn("the weights are missing", r.stderr)
        self.assertEqual(list((self.dir / "tmp").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
