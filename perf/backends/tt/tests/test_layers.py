"""Programs written in other layers than TT-NN Python: what each leaves in the logs, and a whole command.

The real logs here are TT-NN's. What tt-metal, tt-lang and tt-mlir add to them is written by these tests as their source code says they do
(tt-metal v0.84.0, tt-lang 424f099, tt-mlir 7dfb858); none of it was recorded on a card.
"""
import json
import os
import sys
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE)]
import backends  # noqa: E402
import made  # noqa: E402
import record  # noqa: E402
from test_tt import SAVED, Made, causes  # noqa: E402

from perf_backend_tt import explain, inspector, logs, run  # noqa: E402

KERNELS = "ttnn/cpp/ttnn/operations/x/device/kernels"


def inspect(folder, programs, ops=()):
    """What the Inspector writes: programs as {id: (time, [source])}, ops as [(time, workload, run, name)]."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "kernels.yaml").write_text("", encoding="utf-8")
    (folder / "programs_log.yaml").write_text("".join(
        f"- program_created:\n    id: {i}\n    timestamp_ns: {t}\n" + "".join(
            f"- program_kernel_compile_finished:\n    id: {i}\n    timestamp_ns: {t + n}\n    duration_ns: 5\n    watcher_kernel_id: {n}\n    name: k\n    path: /b/\n    source: {s}\n"
            for n, s in enumerate(files)) for i, (t, files) in programs.items()), encoding="utf-8")
    (folder / "mesh_workloads_log.yaml").write_text("".join(
        f"- runtime_entry:\n    mesh_workload_id: {w}\n    runtime_id: {r}\n    name: {n}\n    parameters: 'a: b'\n    trace_id: 4294967295\n    timestamp_ns: {t}\n" for t, w, r, n in ops), encoding="utf-8")


class Metal(Made):
    """A tt-metal program that sets no run id, as none of its examples does: every program it runs is logged with id 0."""

    def test_real_programs_are_found_again_without_their_ids(self):
        for name in ("blackhole_matmul", "wormhole_n300"):
            source = SAVED / name / "profile_log_device.csv"
            rows = source.read_text(encoding="utf-8").splitlines()
            wiped = [",".join([*r.split(",")[:7], "0", *r.split(",")[8:]]) for r in rows[2:]]
            (self.dir / source.name).write_text("\n".join(rows[:2] + wiped) + "\n", encoding="utf-8")
            a, b = logs.device_log(source), logs.device_log(self.dir / source.name)
            seen = [[(r.start, r.end, {xy: (c.fw, c.kernel, dict(c.waits)) for xy, c in r.cores.items()}) for r in x.runs] for x in (a, b)]
            self.assertGreater(len(seen[0]), 1)
            self.assertEqual(seen[0], seen[1], name)
            self.assertEqual([r.nth for r in b.runs], list(range(1, len(b.runs) + 1)))

    def three(self, log):
        for i, (cores, front) in enumerate((([1, 2], 10_000), ([1, 2], 30_000), ([3], 0))):
            t = 100_000 * i + 1000
            for x in cores:
                log.core((x, 1), t, t + 50_000, run=0, front=front, back=0, counters={"MATH_COUNTER": 5000 * (i + 1)})

    def test_each_program_keeps_its_own_readings(self):
        log = made.Log(self.dir)
        self.three(log)
        log.save()
        # A total is stamped with its program's first firmware mark, not with when it was written
        text = (self.dir / "profile_log_device.csv").read_text()
        for i in range(3):
            text = text.replace(f",200,{100_000 * i + 51_000},", f",200,{100_000 * i + 950},").replace(f",201,{100_000 * i + 51_000},", f",201,{100_000 * i + 950},")
        (self.dir / "profile_log_device.csv").write_text(text)
        got = logs.load(self.dir / "profile_log_device.csv").runs
        self.assertEqual([sorted(r.cores) for r in got], [[(1, 1), (2, 1)], [(1, 1), (2, 1)], [(3, 1)]])
        self.assertEqual([next(iter(r.cores.values())).waits["TRISC_0", "front"] for r in got], [10_000, 30_000, 0])
        self.assertEqual([next(iter(r.cores.values())).counters["MATH_COUNTER"][0] for r in got], [5000, 10_000, 15_000])
        self.assertEqual([r.op for r in got], ["program 1", "program 2", "program 3"])
        rec = self.why(self.dir / "profile_log_device.csv", "2")
        self.assertAlmostEqual(rec["metric"]["value"], 50_050e-9, 9, "from its firmware's start to its last kernel's end")
        self.assertTrue(rec["answer"].startswith("Program 2 "), rec["answer"])

    def test_one_trace_file_is_shared_out(self):
        log = made.Log(self.dir)
        self.three(log)
        log.save()
        made.trace(self.dir, [made.event("READ", (1, 1), t, (0, 0), 64, run=0) for t in (2000, 3000, 102_000)] + [made.event("READ", (3, 1), 202_000, (0, 0), 64, run=0)], run=0, op="")
        self.assertEqual([len(r.noc) for r in logs.load(self.dir).runs], [2, 1, 1])

    def test_kernels_are_named_only_when_it_is_certain(self):
        log = made.Log(self.dir)
        self.three(log)
        log.save()
        own = {1: (5, ["tt_metal/impl/dispatch/kernels/cq_prefetch.cpp"])}
        inspect(self.dir / "generated" / "inspector", own | {7: (10, ["kernels/reader.cpp", "kernels/mul.cpp", "void kernel_main() {\n- program_kernel_compile_finished:\n}"])})
        got = logs.load(self.dir)
        self.assertEqual(got.programs, 1, "tt-metal's own programs don't count")
        rec = self.why(self.dir)
        self.assertIn("program 1 (kernels: reader.cpp, mul.cpp, a kernel given as text)", [s["name"] for s in rec["stages"]])
        inspect(self.dir / "generated" / "inspector", own | {7: (10, ["kernels/reader.cpp"]), 8: (20, ["kernels/mul.cpp"])})
        rec = self.why(self.dir)
        self.assertEqual({s["name"] for s in rec["stages"]}, {"program 1", "program 2", "program 3"})
        self.assertTrue(any("doesn't say which run was which" in c and "mul.cpp" in c for c in rec["caveats"]))

    def test_a_gap_that_may_hold_compiling_is_not_blamed_on_the_host(self):
        log = made.Log(self.dir)
        for t in (0, 100_000, 90_000_000):
            log.core((1, 1), t, t + 50_000, run=0)
        log.save()
        self.assertTrue(any("may hold compiling" in c for c in self.why(self.dir)["caveats"]))
        inspect(self.dir, {1: (1, ["a.cpp"]), 2: (2, ["b.cpp"])})
        rec = self.why(self.dir)
        self.assertLess(rec["metric"]["value"], 1e-3, "the long gap was the second program's compile")
        self.assertTrue(any("longest gaps" in c for c in rec["caveats"]))


class Names(Made):
    def ops(self):
        log = made.Log(self.dir)
        for i, r in enumerate((1, 2, 3)):
            log.core((1, 1), 100_000 * i, 100_000 * i + 60_000, run=r << 10)
        log.save()

    def test_the_inspector_names_operation_and_kernels(self):
        self.ops()
        inspect(self.dir, {4: (110, [f"{KERNELS}/reader.cpp", f"{KERNELS}/bmm.cpp"]), 5: (210, [f"{KERNELS}/eltwise.cpp"])},
                [(100, 40, 1, "ttnn::prim::MatmulDeviceOperation"), (200, 41, 2, "ttnn::operations::unary::UnaryDeviceOperation"), (300, 40, 3, "ttnn::prim::MatmulDeviceOperation")])
        rec = self.why(self.dir)
        whole = 3 * 60_100 + 39_900         # and the gap before the matmul that ran again
        self.assertEqual({s["name"]: round(s["share"], 4) for s in rec["stages"]},
                         {"MatmulDeviceOperation (kernels: reader.cpp, bmm.cpp)": round(2 * 60_100 / whole, 4), "UnaryDeviceOperation (kernels: eltwise.cpp)": round(60_100 / whole, 4)})
        self.assertIn("MatmulDeviceOperation (kernels: reader.cpp, bmm.cpp)", rec["answer"])
        self.assertTrue(self.why(self.dir, "matmul")["answer"].startswith("MatmulDeviceOperation (kernels: "))

    def test_reports_name_kernels_and_the_models_line(self):
        self.ops()
        cell = f"\"['{KERNELS}/bmm.cpp']\",\"['{KERNELS}/r.cpp'; '{KERNELS}/w.cpp']\""
        locs = ('"loc(""/m/model.py"":31:9)"', '"loc(""/m/ops.py:74:id(0)"")"', "loc(unknown)")
        (self.dir / "ops_perf_results.csv").write_text("OP CODE,OP TYPE,GLOBAL CALL COUNT,DEVICE ID,COMPUTE KERNEL SOURCE,DATA MOVEMENT KERNEL SOURCE,LOC\n" + "".join(
            f"MatmulDeviceOperation,tt_dnn_device,{(i + 1) << 10},0,{cell},{loc}\n" for i, loc in enumerate(locs)), encoding="utf-8")
        rec = self.why(self.dir / "ops_perf_results.csv")
        self.assertEqual({(l["file"], l["line"]) for l in rec["lines"]}, {("/m/model.py", 31), ("/m/ops.py", 74)}, "an unknown place is left out")
        self.assertEqual([s["name"] for s in rec["stages"]], ["MatmulDeviceOperation (kernels: bmm.cpp, r.cpp, w.cpp)"])
        one = explain.record(logs.load(self.dir), str(1 << 10))
        self.assertEqual({s["name"] for s in one["spans"] if "TRISC" in s["unit"]}, {"kernel bmm.cpp"})
        self.assertEqual({s["name"] for s in one["spans"] if "TRISC" not in s["unit"]}, {"kernel"}, "the report doesn't say which core ran r.cpp")

    def test_names_as_reflection_writes_them(self):
        for full, want in (("ttnn::prim::MatmulDeviceOperation", "MatmulDeviceOperation"), ("GenericOpDeviceOperation", "GenericOpDeviceOperation"), ("a::Wrap<b::C>", "Wrap")):
            self.assertEqual(inspector.short(full), want)


class TTLang(Made):
    SOURCE = textwrap.dedent('''\
        import ttl

        def demo(a):
            @ttl.compute()
            def mul():
                x = a.wait()
                return x

            @ttl.datamovement()
            def read():
                pass
        ''')

    def log(self):
        log = made.Log(self.dir)
        log.core((1, 1), 1000, 11_000)
        cpp = "/tmp/me/ttlang_kernel_mul_0a1b2c3d.cpp"
        log.zone((1, 1), "TRISC_0", "mul_L6", 1000, 6000, 1, line=40, file=cpp)
        log.zone((1, 1), "TRISC_0", "mul_L6_cb_wait", 2000, 5000, 1, line=42, file=cpp)
        log.zone((1, 1), "TRISC_0", "mul_L90", 7000, 8000, 1, line=77, file=cpp)
        log.save()
        (self.dir / "demo.py").write_text(self.SOURCE, encoding="utf-8")
        return logs.load(self.dir), cpp

    def test_zones_go_back_to_the_program(self):
        log, cpp = self.log()
        self.assertTrue(logs.ttlang_lines(log, [self.dir / "demo.py"]))
        rec = explain.record(log, "1")
        self.assertEqual(record.problems(rec), [])
        rows = {(l["file"], l["line"]): l for l in rec["lines"]}
        self.assertEqual(set(rows), {(str(self.dir / "demo.py"), 6), (cpp, 77)}, "line 90 isn't in mul, so it stays where the log put it")
        mine = rows[str(self.dir / "demo.py"), 6]
        self.assertAlmostEqual(mine["share"], 5000 / 10_100, 3, "a zone inside another on the same line counts once")
        self.assertEqual([(c["id"], round(c["share"], 2)) for c in mine["causes"]], [("dependency", 0.6)])

    def test_another_program_is_not_taken_for_it(self):
        log, cpp = self.log()
        (self.dir / "other.py").write_text("def add():\n    pass\n" * 10, encoding="utf-8")
        self.assertFalse(logs.ttlang_lines(log, [self.dir / "other.py", self.dir / "gone.py"]))
        self.assertEqual({l["file"] for l in explain.record(log, "1")["lines"]}, {cpp})


# A program that is no Python and no TT-NN: a shell script that writes the logs a card would have left
PROGRAM = """#!/bin/sh
echo "$PWD|$*" >> "$SEEN"
[ "$1" = fail ] && exit 7
[ "$1" = crash ] && kill -SEGV $$
[ "$1" = quiet ] && exit 0
cp "$LOG" "$TT_METAL_PROFILER_DIR/.logs/profile_log_device.csv"
mkdir -p "$TT_METAL_LOGS_PATH/generated/inspector"
cp "$YAML"/*.yaml "$TT_METAL_LOGS_PATH/generated/inspector/"
"""


class Command(Made):
    def setUp(self):
        super().setUp()
        self.program = self.dir / "app"
        self.program.write_text(PROGRAM, encoding="utf-8")
        self.program.chmod(0o755)
        self.seen, self.temp = self.dir / "seen", self.dir / "tmp"
        self.temp.mkdir()
        log = made.Log(self.dir / "log")
        for t in (0, 100_000):
            log.core((1, 1), t, t + 60_000, run=0)
        inspect(self.dir / "yaml", {1: (1, ["app/kernels/copy.cpp"])})
        keep = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(keep)))
        os.environ.update(SEEN=str(self.seen), LOG=str(log.save()), YAML=str(self.dir / "yaml"))
        temp = run.tempfile.tempdir
        run.tempfile.tempdir = str(self.temp)
        self.addCleanup(setattr, run.tempfile, "tempdir", temp)

    def ask(self, *args, stand_in=True):
        run.use(run.Place(stand_in=True) if stand_in else None)
        self.addCleanup(run.use, None)
        return backends.why(backends.Request(path=self.program, command=(str(self.program), *args)), "tt")

    def test_it_runs_once_as_it_is_where_it_is(self):
        before = self.program.read_bytes()
        rec = self.ask("--size", "two words")
        self.assertEqual(self.seen.read_text(), f"{os.getcwd()}|--size two words\n", "one run, in the current folder, with its own arguments")
        self.assertEqual(self.program.read_bytes(), before)
        self.assertEqual(list(self.temp.iterdir()), [], "nothing is left behind")
        self.assertEqual(rec["metric"]["source"], "simulated", "a stand-in is never a measurement")
        self.assertIn("program 1 (kernels: copy.cpp)", {s["name"] for s in rec["stages"]})
        self.assertEqual(rec["lines"], [])
        for words in ("started once", "of that", "No source line is shown"):
            self.assertTrue(any(words in c for c in rec["caveats"]), words)

    def test_a_program_not_found_on_the_path_still_works(self):
        run.use(run.Place(stand_in=True))
        self.addCleanup(run.use, None)
        rec = backends.why(backends.Request(path=None, command=("/bin/sh", str(self.program))), "tt")
        self.assertEqual(rec["subject"]["file"], "/bin/sh")

    def test_failures_are_passed_on(self):
        for how, words in (("fail", "exit code 7"), ("crash", "SIGSEGV"), ("quiet", "wrote no device log")):
            with self.assertRaisesRegex(run.Failed, words):
                self.ask(how)
        with self.assertRaisesRegex(run.Failed, "could not be started"):
            backends.why(backends.Request(path=None, command=("/no/such/program",)), "tt")
        self.assertEqual(list(self.temp.iterdir()), [])

    @unittest.skipIf(run.cards(), "there is a card here")
    def test_without_a_card_nothing_is_started(self):
        with self.assertRaisesRegex(run.NoCard, "was not started"):
            self.ask(stand_in=False)
        self.assertFalse(self.seen.exists())


class Languages(unittest.TestCase):
    def test_nothing_is_called_proven_before_a_card_graded_it(self):
        rows = backends.languages(backends.load("tt"))
        self.assertEqual({r["state"] for r in rows}, {"untested", "no"})
        self.assertFalse((HERE.parent / "planted" / "grade.json").exists())
        self.assertTrue(all(r["note"] for r in rows), json.dumps(rows))


del Made, causes        # their own file runs them

if __name__ == "__main__":
    unittest.main()
