"""The AMD backend, on saved files: python3 -m unittest perf/backends/amd/tests/test_amd.py   (about ten seconds, no card)

saved/ holds samples that AMD recorded on its own cards and publishes in ROCm/rocm-systems, projects/rocprofiler-sdk/source/docs/data
(MIT licence, commit d116b53), unchanged. AMD publishes no thread trace, so the one here is made up in the layout its documentation gives.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PERF = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(PERF), str(PERF.parent / "amd")]
import backends  # noqa: E402
import record  # noqa: E402

SAVED = Path(__file__).resolve().parent / "saved"
HEAD = "CodeObj,Vaddr,Instruction,Hitcount,Latency,Stall,Idle,Source\n"
ROWS = [('1', 4096, '; tile', 0, 0, 0, 0, ''), ('1', 4096, 's_load_dwordx4 s[0:3], s[0:1], 0x0', 10, 80, 40, 0, 'k.cl:3'), ('1', 4104, 's_waitcnt lgkmcnt(0)', 10, 2000, 1960, 0, 'k.cl:3'),
        ('1', 4108, 'global_load_dword v1, v[2:3], off', 10, 400, 360, 0, 'k.cl:4'), ('1', 4116, 'ds_read_b32 v4, v5', 10, 100, 60, 0, 'k.cl:5'),
        ('1', 4124, 's_waitcnt lgkmcnt(0)', 10, 1500, 1460, 0, 'k.cl:5'), ('1', 4128, 's_waitcnt vmcnt(0)', 10, 5000, 4960, 0, 'lib.h:9 -> k.cl:4'),
        ('1', 4132, 'v_rcp_f32_e32 v1, v1', 10, 200, 160, 20, 'k.cl:6'), ('1', 4136, 'v_add_f32_e32 v1, v1, v4', 10, 40, 0, 100, 'k.cl:6'),
        ('1', 4140, 's_barrier', 10, 300, 260, 0, 'k.cl:7'), ('1', 4144, 's_waitcnt vmcnt(1)', 10, 200, 160, 0, 'k.cl:7'), ('1', 4148, 's_endpgm', 10, 40, 0, 20, 'k.cl:8')]


def ask(path, function=None):
    return backends.why(backends.Request(path=Path(path), function=function), "amd")


def share(rec, cause):
    return next((c["share"] for c in rec["causes"] if c["id"] == cause), 0)


class Amd(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.tmp = Path(self.dir.name)

    def stats(self, rows=ROWS):
        f = self.tmp / "stats_ui_output_agent_1_dispatch_2.csv"
        f.write_text(HEAD + "".join(",".join(f'"{x}"' for x in r) + "\n" for r in rows))
        return f

    def test_real_samples_with_reasons(self):
        rec = ask(SAVED / "amd_pc_sampling_stochastic.csv")
        self.assertEqual(record.main_cause(rec), "memory")
        self.assertAlmostEqual(share(rec, "memory"), 71 / 97)                    # counted by hand with sort and uniq: 71 of 97 rows say WAITCNT
        self.assertAlmostEqual(share(rec, "frontend"), 1 / 97)
        self.assertEqual({c["source"] for c in rec["causes"]}, {"recorded"})
        self.assertEqual(rec["metric"]["unit"], "samples")                      # no time is made up when there is none

    def test_samples_without_reasons_leave_the_rest_unexplained(self):
        rec = ask(SAVED / "transpose_pc_sampling_host_trap.csv")
        self.assertEqual({c["id"] for c in rec["causes"]}, {"memory"})
        self.assertAlmostEqual(rec["unexplained"], 7 / 21)

    def test_times_of_dispatches_explain_nothing(self):
        rec = ask(SAVED / "vectors_kernel_trace.csv", "divide_kernel")
        self.assertEqual((rec["causes"], rec["unexplained"], rec["metric"]["samples"]), ([], 1.0, 2))
        self.assertAlmostEqual(rec["metric"]["low"], 11.2e-6)

    def test_a_thread_trace(self):
        rec = ask(self.stats())
        total = sum(r[4] + r[6] for r in ROWS)
        self.assertEqual((rec["subject"]["function"], rec["metric"]["value"]), ("tile", total))
        memory = 40 + 2000 + 360 + 60 + 1500 + 5000 + 20                         # stalls of the loads, the long waits, and stores draining at the end
        self.assertAlmostEqual(share(rec, "memory"), memory / total)
        self.assertAlmostEqual(share(rec, "divide"), 160 / total)
        self.assertAlmostEqual(share(rec, "sync"), 300 / total)
        self.assertAlmostEqual(rec["unexplained"], (20 + 100 + 200) / total)      # gaps, and a wait of 20 cycles a time
        said = next(c["evidence"] for c in rec["causes"] if c["id"] == "memory")
        self.assertIn("local memory", said)                                    # lgkmcnt after a ds_read, told apart from the one after s_load
        self.assertIn("scalar loads", said)
        self.assertEqual((rec["lines"][0]["file"], rec["lines"][0]["line"]), ("k.cl", 4))      # the call in the kernel, not the inlined header

    def test_a_trace_folder_has_its_waves(self):
        head = ["ISA", "_", "LineNumber", "Source", "Codeobj", "Vaddr", "Hit", "Latency", "Stall", "Idle"]
        code = [[r[2], 0, i, r[7], 1, r[1], *r[3:7]] for i, r in enumerate(ROWS)]
        (self.tmp / "code.json").write_text(json.dumps({"code": code, "header": ", ".join(head)}))
        for simd, end in ((0, 100), (1, 50)):
            (self.tmp / f"se0_sm{simd}_sl0_wv0.json").write_text(json.dumps({"wave": {"instructions": [[0, 1, 0, 10, 1], [end - 10, 2, 5, 10, 2]]}}))
        rec = ask(self.tmp / "code.json")
        self.assertEqual([(u["id"], u["busy"]) for u in rec["units"]], [("se0.simd0", 1.0), ("se0.simd1", 0.5)])
        self.assertEqual(rec["causes"], ask(self.stats())["causes"])

    def test_files_it_must_refuse(self):
        bad = self.stats([('1', 0, 'v_mov_b32_e32 v0, v1', 1, 4, 9, 0, 'k.cl:1')])
        other = self.tmp / "ops.csv"
        other.write_text("a,b\n1,2\n")
        for f, why in ((bad, "can't be"), (other, "none of the columns"), (SAVED / "vectors_counter_collection.csv", "holds counters")):
            with self.assertRaisesRegex(Exception, why):
                ask(f)
        with self.assertRaisesRegex(Exception, "There is: .*divide_kernel"):
            ask(SAVED / "vectors_kernel_trace.csv", "nothing")

    def test_a_kernel_without_the_emulator(self):
        import amdemu
        with mock.patch.object(amdemu, "driver", lambda: self.tmp / "none"), self.assertRaisesRegex(Exception, "needs an AMD card.*amd-setup"):
            ask(PERF / "backends/amd/planted/escape.cl")

    def test_a_kernel_in_the_emulator_explains_no_time(self):
        import amdemu
        if amdemu.missing():
            self.skipTest("the emulator isn't set up: python3 explorer.py amd-setup")
        for f, sign in (("escape.cl", "divergence"), ("rounds.cl", "sync"), ("triangle.cl", "imbalance"), ("ratios.cl", "divide"), ("gather.cl", "memory"),
                        ("spread.mlir", "memory"), ("scale.cpp", "divide")):
            rec = ask(PERF / "backends/amd/planted" / f)
            self.assertEqual((rec["causes"], rec["unexplained"], record.main_cause(rec)), ([], 1.0, None))
            self.assertEqual((rec["metric"]["unit"], rec["metric"]["source"], rec["units"]), ("instructions", "simulated", []))
            self.assertIn(sign, [a["cause"] for a in rec["advice"]], f)
            self.assertEqual({a["predicted"] for a in rec["advice"]}, {None})
            self.assertAlmostEqual(sum(l["share"] for l in rec["lines"]), 1, delta=0.05)
            self.assertIn("can't say", rec["answer"])

    def test_other_languages(self):
        import amdemu
        import amdobj
        if amdemu.missing():
            self.skipTest("the emulator isn't set up: python3 explorer.py amd-setup")
        folder = PERF / "backends/amd/planted"
        for name, end, sign in (("uneven", "rs", "divergence"), ("spread", "mlir", "memory"), ("scale", "cpp", "divide")):
            if end == "rs" and not amdobj.rust():
                continue
            after = []
            for f in (f"{name}.{end}", f"{name}_fixed.{end}"):
                part, kernel = amdobj.pick(amdobj.load(folder / f), name)
                got = amdemu.run_object(part, kernel, keep=True)
                self.assertTrue(got["ok"] and not got["strays"], f)
                self.assertEqual(sign in [s["cause"] for s in amdemu.signs(got)], "fixed" not in f, f)
                self.assertGreater(sum(x["share"] for x in amdemu.by_line(got) if x["file"] and x["file"].endswith("/" + f)), 0.95)
                after.append(next(a["after"] for a in got["args"] if a.get("changed")))
            self.assertEqual(*after)                     # the fix gives the same results, byte for byte

    def test_whole_programs_are_refused(self):
        with self.assertRaisesRegex(LookupError, "whole running program"):
            backends.why(backends.Request(path=None, command=("python3", "train.py")), "amd")
        self.assertNotIn("proven", {r["state"] for r in backends.languages(backends.load("amd"))})      # nothing was graded on a card

    def test_planted_kernels_build(self):
        import amdcore
        if not amdcore.status()["ready"]:
            self.skipTest("Homebrew's llvm isn't here")
        folder = PERF / "backends/amd/planted"
        files = [f for c in json.loads((folder / "cases.json").read_text()) for f in (c["file"], c.get("fixed")) if f]
        self.assertEqual(sorted(files), sorted(p.name for p in folder.iterdir() if p.name != "cases.json"))
        for f in files:
            if not f.endswith(".cl"):
                continue                                 # test_other_languages builds those
            got = amdcore.compile_kernel((folder / f).read_text())
            self.assertTrue(got["ok"] and got["kernels"] and not got["missing"], f)


if __name__ == "__main__":
    unittest.main()
