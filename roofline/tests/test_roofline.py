"""The roofline: its counts against answers worked out by hand before the first run, and what it says against points whose place is known.

    python3 roofline/tests/test_roofline.py            everything; about 20 seconds on an Apple Mac
    python3 roofline/tests/test_roofline.py Reading    one class

Nothing here checks a speed: this computer may be busy. The hand-worked answers are in programs/expected.json. Needs no GPU, Modal or network.
"""
import json
import os
import platform
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "roofline"))
import ceilings  # noqa: E402
import cli  # noqa: E402
import reading  # noqa: E402
import roofline_api as api  # noqa: E402

PROGRAMS = ROOT / "roofline/tests/programs"
KNOWN = json.loads((PROGRAMS / "expected.json").read_text())
HOME = tempfile.TemporaryDirectory(prefix="roofline-test-")
os.environ["KERNEL_EXPLORER_HOME"] = HOME.name
APPLE = platform.system() == "Darwin" and platform.machine() == "arm64" and ceilings.here() in [x["id"] for x in ceilings.every()]


def arithmetic(type_, form, how, value, each=1, source="measured"):
    return {"kind": "arithmetic", "id": f"P1.{type_}.{form}.{how}", "cores": "P1", "type": type_, "form": form, "how": how, "value": value, "each": each, "source": source, "from": "made up", "name": "x"}


def data(level, mix, value, source="measured"):
    return {"kind": "bytes", "id": f"P1.{level}.{mix}", "cores": "P1", "level": level, "mix": mix, "value": value, "source": source, "from": "made up"}


# A made-up core with round numbers: 100 G fused operations a second, 1000 GB/s from L1, 100 from L2 and 10 from memory.
CHIP = {"id": "made", "name": "Made up", "kind": "cpu", "page": None, "unknown": [], "scopes": [{"id": "P1", "name": "one core", "ghz": None, "cores": 1}], "levels": [{"id": "l1", "name": "L1"}, {"id": "l2", "name": "L2"}, {"id": "mem", "name": "memory"}],
        "ceilings": [arithmetic("f32", "vector", "fma", 100e9, 8), arithmetic("f32", "vector", "add", 50e9, 4), arithmetic("f32", "scalar", "fma", 25e9, 2), arithmetic("f32", "scalar", "add", 12.5e9, 1), arithmetic("f16", "vector", "fma", 200e9, 16),
                     *(data(level, mix, v) for level, v in (("l1", 1000e9), ("l2", 100e9), ("mem", 10e9)) for mix in ("read", "copy", "write"))]}


def point(seconds, ops, l1=0, l2=0, mem=0, each=8, **more):
    b = lambda n, s: {"read": n, "written": 0, "source": s}  # noqa: E731
    return {"id": "whole", "name": "p", "line": None, "seconds": seconds, "ops": ops, "turns": {k: v / each for k, v in ops.items()}, "ops_source": "counted", "bytes": {"l1": b(l1, "counted"), "l2": b(l2, "modelled"), "mem": b(mem, "modelled")}, **more}


class Reading(unittest.TestCase):
    def read(self, p):
        return reading.read(p, CHIP, "P1")

    def ids(self, r):
        return [s["id"] for s in r["steps"]]

    def test_memory_holds_it(self):
        r = self.read(point(1.0, {"f32.vector.fma": 10e9}, l1=9e9, l2=9e9, mem=9e9))
        self.assertEqual(r["state"], "memory")
        self.assertEqual([(x["id"], round(x["share"], 4)) for x in r["limits"]], [("mem", 0.9), ("arithmetic", 0.1), ("l2", 0.09), ("l1", 0.009)])
        self.assertAlmostEqual(r["most"], 1 / 0.9)
        step = next(s for s in r["steps"] if s["id"] == "block.mem")
        self.assertAlmostEqual(step["most"], 10)            # without memory, arithmetic's 0.1 s is the longest
        self.assertNotIn("block.l2", self.ids(r))           # that ceiling isn't near, so lifting it gives nothing

    def test_arithmetic_holds_it(self):
        r = self.read(point(1.0, {"f32.vector.fma": 95e9}, l1=1e9))
        self.assertEqual((r["state"], round(r["limits"][0]["share"], 3)), ("arithmetic", 0.95))
        self.assertAlmostEqual(next(s for s in r["steps"] if s["id"] == "smaller")["most"], 1 / 0.475)

    def test_scalar_code_should_be_vectorised(self):
        r = self.read(point(1.0, {"f32.scalar.add": 12.5e9}, l1=1e9, each=1))
        self.assertEqual((r["state"], self.ids(r)[0]), ("arithmetic", "vectorise"))
        self.assertAlmostEqual(r["steps"][0]["most"], 4)

    def test_two_kinds_take_the_sum_of_their_times(self):
        r = self.read(point(1.0, {"f32.vector.fma": 50e9, "f32.vector.add": 20e9}, each=1) | {"turns": {"f32.vector.fma": 50e9 / 8, "f32.vector.add": 5e9}})
        self.assertAlmostEqual(r["limits"][0]["share"], 0.9)

    def test_nothing_is_near(self):
        r = self.read(point(1.0, {"f32.vector.fma": 1e9}, l1=1e9))
        self.assertEqual((r["state"], r["next"]["id"]), ("waits", "wait"))
        self.assertIn("No ceiling is near", r["says"])

    def test_no_arithmetic(self):
        r = self.read(point(1.0, {}, l1=1e9, l2=1e9, mem=1e9))
        self.assertEqual(r["state"], "waits")
        self.assertIn("says little about this one", r["says"])

    def test_a_copy_at_memorys_speed_is_held_by_it(self):
        self.assertEqual(self.read(point(1.0, {}, mem=9.5e9))["state"], "memory")

    def test_past_a_ceiling_is_said_and_gives_no_number(self):
        r = self.read(point(1.0, {"f32.vector.fma": 50e9}, mem=20e9))
        self.assertEqual((r["state"], r["most"]), ("past", None))
        self.assertTrue(any("which can't be" in x for x in r["uncertain"]))

    def test_without_a_time_there_is_no_share(self):
        r = self.read(point(None, {"f32.vector.fma": 1e9}, mem=1e9))
        self.assertEqual((r["state"], r["limits"], r["most"]), ("untimed", [], None))
        self.assertIn("memory would limit it", r["says"])
        self.assertIn("arithmetic would limit it", self.read(point(None, {"f32.vector.fma": 100e9}, mem=1e9))["says"])

    def test_unknown_operations_are_not_taken_for_none(self):
        r = self.read(point(1.0, {}, mem=1e9) | {"ops_source": "unknown"})
        self.assertIn("isn't known, so arithmetic may be its limit", r["says"])
        self.assertNotIn("does no arithmetic", r["says"])

    def test_nothing_known(self):
        p = point(1.0, {}) | {"ops_source": "unknown", "bytes": {}}
        self.assertEqual(self.read(p)["state"], "unknown")

    def test_a_modelled_count_is_never_certain(self):
        r = self.read(point(1.0, {"f32.vector.fma": 10e9}, l1=9e9, l2=9e9, mem=9e9))
        self.assertFalse(r["limits"][0]["certain"])
        self.assertTrue(any("rests on a modelled count" in x for x in r["uncertain"]))

    def test_compare(self):
        a, b = point(2.0, {"f32.vector.fma": 10e9}, mem=18e9), point(1.0, {"f32.vector.fma": 10e9}, mem=4e9)
        got = reading.compare({"point": a, "reading": self.read(a)}, {"point": b, "reading": self.read(b)})
        self.assertEqual((got["faster"], got["says"]), (2.0, "2.0x faster."))
        self.assertTrue(any("18,000,000,000 before, 4,000,000,000 now" in x for x in got["changes"]))


    def test_a_faster_clock_is_no_gain(self):
        a, b = (point(s, {"f32.vector.fma": 10e9}, l1=1e9) | {"cycles": 3e9} for s in (2.0, 1.0))
        got = reading.compare({"point": a, "reading": self.read(a)}, {"point": b, "reading": self.read(b)})
        self.assertEqual((got["faster"], got["says"]), (1.0, "The same number of cycles, within 3%."))
        self.assertIn("clock differed: 1.50 GHz before, 3.00 GHz now", got["changes"][0])

    def test_shuffles_are_named_when_they_are_many(self):
        p = point(1.0, {"f32.vector.fma": 50e9}, l1=1e9)
        self.assertIn("shuffles", self.ids(self.read(p | {"beside": 50e9 / 8})))
        self.assertNotIn("shuffles", self.ids(self.read(p | {"beside": 10})))


class Ceilings(unittest.TestCase):
    def test_every_ceiling_says_where_it_is_from(self):
        for x in ceilings.every():
            chip = ceilings.load(x["id"])
            self.assertTrue(chip["ceilings"], x)
            self.assertEqual(len({c["id"] for c in chip["ceilings"]}), len(chip["ceilings"]), x)
            for c in chip["ceilings"]:
                self.assertIn(c["source"], ("measured", "published", "modelled"))
                self.assertTrue(c["from"] and c["value"] > 0, c)
                self.assertIn(c["cores"], [s["id"] for s in chip["scopes"]])
                if c["kind"] == "bytes":
                    self.assertIn(c["level"], [y["id"] for y in chip["levels"]])

    def test_they_are_the_facts_of_the_chips(self):
        for chip, unit, name, level in (("l4", "memory", "Read bandwidth from device memory", "mem"), ("gfx942", "hbm", "Peak memory bandwidth", "mem")):
            fact = next(f for f in json.loads((ROOT / f"chips/{chip}.json").read_text())["facts"] if f["unit"] == unit and f["name"] == name)
            self.assertIn(fact["value"] * ceilings.SCALE[fact["unit_of"]], [c["value"] for c in ceilings.load(chip)["ceilings"] if c.get("level") == level])

    def test_a_card_that_is_not_here_is_not_called_measured(self):
        for ident in ("gfx942", "gfx950", "wormhole", "blackhole"):
            self.assertNotIn("measured", {c["source"] for c in ceilings.load(ident)["ceilings"]})

    def test_a_chip_without_them_is_refused_with_the_reason(self):
        with self.assertRaisesRegex(ceilings.Refused, "doesn't say how much arithmetic"):
            ceilings.load("zen4")
        with self.assertRaises(ceilings.Refused):
            ceilings.load("../ceilings")

    def test_a_mix_lies_between_the_two_beside_it(self):
        chip = {**CHIP, "ceilings": [data("mem", "read", 10e9), data("mem", "copy", 20e9)]}
        got = ceilings.bandwidth(chip, "P1", "mem", 3, 1)
        self.assertAlmostEqual(got["value"], 1 / (0.5 / 10e9 + 0.5 / 20e9))
        apart = {**CHIP, "ceilings": [data("mem", "read", 10e9), data("mem", "write", 10e9)]}
        self.assertEqual(ceilings.bandwidth(apart, "P1", "mem", 1, 1)["source"], "modelled")


class Sources(unittest.TestCase):
    def test_arm_instructions(self):
        ops = api.source("cpu").arm_ops.ops
        for text, want in (("fmla.4s\tv0, v1, v2", ("f32", "vector", "fma", 8)), ("fmadd\td0, d1, d2, d3", ("f64", "scalar", "fma", 2)), ("fadd.2d\tv0, v1, v2", ("f64", "vector", "add", 2)), ("fadd\ts0, s1, s2", ("f32", "scalar", "add", 1)),
                           ("fmla.8h\tv0, v1, v2", ("f16", "vector", "fma", 16)), ("sdot.4s\tv0, v1, v2", ("i8", "vector", "dot", 32)), ("smmla.4s\tv0, v1, v2", ("i8", "vector", "matrix", 64)), ("bfmmla.4s\tv0, v1, v2", ("bf16", "vector", "matrix", 32)),
                           ("add.4s\tv0, v1, v2", ("i32", "vector", "add", 4)), ("add\tx0, x1, x2", None), ("ldr\tq0, [x0]", None), ("mov.16b\tv0, v1", None), ("fcvtl\tv0.2d, v1.2s", None)):
            self.assertEqual(ops(text), want, text)

    def test_amd_instructions(self):
        counted = api.source("amd").counted
        for text, want in (("v_fmac_f32_e32 v1, v2", [("f32", "vector", "fma", 2)]), ("v_dual_fmac_f32 v0 :: v_dual_mul_f32 v1", [("f32", "vector", "fma", 2), ("f32", "vector", "add", 1)]), ("v_pk_mul_f16 v0", [("f16", "vector", "add", 2)]),
                           ("v_dot4_i32_iu8 v0", [("i8", "vector", "dot", 8)]), ("v_mfma_f32_32x32x1_2b_f32 v0", [("f32", "matrix", "matrix", 64)]), ("v_cvt_f32_f16 v0", []), ("v_mov_b32_e32 v0", []), ("v_mfma_f64_4x4x4f64 v0", [])):
            self.assertEqual(counted(text), want, text)

    def test_a_recorded_launch(self):
        """particles.cu reads one 4-byte field of 32-byte records, 4,194,304 of them: 128 MiB come from memory, and a 4-byte result each goes back."""
        d = api.make({"launch": "particles"})
        p = d["points"][0]
        self.assertEqual((sum(p["ops"].values()), p["bytes"]["mem"]["read"], p["bytes"]["mem"]["written"]), (4194304, 4194304 * 32, 4194304 * 4))
        self.assertEqual((p["reading"]["limits"][0]["id"], p["bytes"]["mem"]["source"]), ("mem", "modelled"))

    def test_a_recording_that_was_cut_says_at_least(self):
        r = api.make({"launch": "blend"})["points"][0]["reading"]
        self.assertIsNone(r["most"])
        self.assertTrue(any("cut" in x for x in r["uncertain"]))

    def test_a_tenstorrent_report(self):
        """8 x 512 x 1024 by 1024 x 3072. The second matrix and a row to add are in DRAM as BFLOAT8_B, 1,088 bytes a tile: 32 x 96 and 96 tiles."""
        d = api.make({"file": str(ROOT / "perf/backends/tt/tests/saved/blackhole_matmul")})
        p = next(x for x in d["points"] if "Matmul" in x["name"])
        self.assertEqual(sum(p["ops"].values()), 2 * 8 * 512 * 1024 * 3072)
        self.assertEqual(p["bytes"]["mem"]["read"], (32 * 96 + 96) * 1088)
        # tt-metal's own model of the same operation, which nothing here reads: PM IDEAL, 42,368 ns
        self.assertAlmostEqual(p["reading"]["limits"][0]["seconds"] * 1e9 / 42368, 1, delta=0.002)
        self.assertEqual(next(x for x in d["points"] if x is not p)["ops_source"], "unknown")

    def test_an_answer_is_counted_with_its_own_flags(self):
        file, seen, was = PROGRAMS / "triad.c", {}, api._code
        kept = {"id": "x", "file_sha256": None, "request": {"file": str(file), "function": "kernel", "flags": "-O2", "inputs": {"n": 64}}, "record": {"backend": "cpu"}}
        asked = api.asked
        try:
            api.asked = lambda name, what, *a, **k: kept if (name, what) == ("answer", "find") else asked(name, what, *a, **k)
            api._code = lambda text, name, r: seen.update(r)
            api.make({"answer": "x"})
        finally:
            api._code, api.asked = was, asked
        self.assertEqual((seen["flags"], seen["n"], seen["function"]), ("-O2", 64, "kernel"))

    def test_an_answer_in_cycles(self):
        rec = {"backend": "rtl", "metric": {"unit": "cycles", "value": 500, "source": "simulated"}, "limit": {"value": 200, "unit": "cycles", "reason": "issue", "source": "modelled"}, "moves": [{"from": "memory", "to": "core", "bytes": 64, "busy": 0.9, "limit": 1.0, "source": "simulated"}], "subject": {}}
        p = api.source("answer").points({"record": rec})["points"][0]
        r = reading.read(p, {**CHIP, "scopes": [], "levels": [], "ceilings": [], "kind": "rtl"}, None)
        self.assertEqual((r["state"], [round(x["share"], 2) for x in r["limits"]]), ("limited", [0.9, 0.4]))

    def test_points_counted_elsewhere(self):
        good = {"chip": "gfx942", "title": "mine", "points": [{"id": "k", "name": "k", "seconds": 0.001, "ops": {"f32.vector.fma": 1e9}, "ops_source": "measured", "bytes": {"mem": {"read": 5e9, "written": 0, "source": "measured"}}}]}
        self.assertEqual(api.checked(good), [])
        r = api.make({"points": good})["points"][0]["reading"]
        self.assertAlmostEqual(r["limits"][0]["share"], 5 / 5.3, places=2)
        for bad in ({}, {"chip": "l4", "points": [{"id": "a"}]}, {"chip": "l4", "points": [{"id": "a", "name": "a", "seconds": 0}]}, {"chip": "l4", "points": [{"id": "a", "name": "a", "ops": {"f32": 1}, "ops_source": "counted"}]},
                    {"chip": "l4", "points": [{"id": "a", "name": "a", "bytes": {"mem": {"read": -1, "written": 0, "source": "measured"}}}]}):
            self.assertTrue(api.checked(bad), bad)

    def test_refusals_say_what_to_do(self):
        with self.assertRaisesRegex(api.Refused, "launch take"):
            api.make({"source": "x", "name": "x.cu"})
        with self.assertRaisesRegex(api.Refused, "takes C and C"):
            api.make({"source": "x", "name": "x.zig"})
        with self.assertRaises(api.Refused):
            api.make({"file": "/none/x.c"})
        with self.assertRaises(api.Refused):
            api.make({})

    def test_an_opencl_kernel_has_counts_and_no_time(self):
        """saxpy over 1,024 items: one multiply-add each, two loads of 4 bytes and one store."""
        if api.source("amd").amdemu.missing():
            self.skipTest("AMD's emulator isn't here")
        p = api.make({"file": str(ROOT / "amd/examples/saxpy.cl")})["points"][0]
        self.assertEqual((p["seconds"], p["rate"], p["reading"]["state"]), (None, None, "untimed"))
        self.assertEqual((p["ops"], p["ops_source"], p["bytes"]["l1"]), ({"f32.vector.fma": 2048}, "simulated", {"read": 8192, "written": 4096, "source": "simulated"}))


class Repeats(unittest.TestCase):
    """A roof whose runs disagree carries their range, and so does every limit that rests on it."""

    def made(self, runs):
        a = {"kind": "bytes", "cores": "P", "threads": 4, "level": "mem", "mix": "read", "size": 1, "tries": len(runs),
             "runs": [{"second": v, "middle": v, "cycle": 10.0, "cycle_middle": 10.0, "cycle_low": 10.0, "cycle_high": 10.0, "ghz": 3.6, "samples": 9, "of": 9, "nj": None, "when": "2026-12-25", "load": 1.0} for v in runs]}
        was = ceilings.MEASURED
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "apple_m3.json").write_text(json.dumps({"p_cores": 4, "e_cores": 4, "answers": {"P4.mem.read": a}}))
            ceilings.MEASURED = Path(tmp)
            try:
                return ceilings.load("apple_m3")
            finally:
                ceilings.MEASURED = was

    def test_runs_that_agree(self):
        c = next(x for x in self.made([99e9, 100e9])["ceilings"] if x["id"] == "P4.mem.read")
        self.assertEqual((c["value"], c["runs"], "range" in c), (100e9, 2, False))

    def test_runs_that_do_not(self):
        chip = self.made([100e9, 80e9, 90e9])
        c = next(x for x in chip["ceilings"] if x["id"] == "P4.mem.read")
        self.assertEqual((c["value"], c["range"]), (100e9, [80e9, 100e9]))
        x = next(x for x in reading.limits(point(1.0, {}, mem=40e9), chip, "P4") if x["id"] == "mem")
        self.assertAlmostEqual(x["seconds"], 0.4)
        self.assertEqual([round(v, 6) for v in x["range"]], [0.4, 0.5])
        self.assertIn("differ by 25%", x["notes"][0])


class Floors(unittest.TestCase):
    """What the rest of the profiler calls: roofline_api.floors."""

    def test_a_launch(self):
        d = api.make({"launch": "particles"})
        got = api.floors(d)
        self.assertEqual((got["unit"], got["least_by"], got["certain_by"]), ("s", "mem", "l1"))
        mem = got["limits"][0]
        self.assertEqual((mem["count"], mem["count_source"], mem["rate_source"], mem["certain"], mem["possible"]), (4194304 * 36, "modelled", ["measured"], False, True))
        self.assertAlmostEqual(mem["count"] / mem["rate"], got["least"])
        self.assertLess(got["least"], got["time"])
        self.assertIn("latency", [x["id"] for x in got["unknown"]])
        self.assertTrue(all(x["why"] for x in got["unknown"]))
        self.assertFalse(any(x["nothing"] for x in got["unknown"]))

    def test_an_impossible_limit_is_never_the_target(self):
        p = point(1.0, {"f32.vector.fma": 50e9}, mem=20e9)
        d = {"id": "x", "on": "x", "cores": "P1", "notes": [], "chip": CHIP, "points": [{**p, "reading": reading.read(p, CHIP, "P1")}]}
        got = api.floors(d)
        self.assertEqual(([x["possible"] for x in got["limits"]], got["least_by"], got["least"]), ([False, True], "arithmetic", 0.5))

    def test_an_efficiency_core_has_no_latencies(self):
        p = point(1.0, {"f32.scalar.add": 1e9}, l1=1e9) | {"also": {"latency": {"cycles": 1e9, "turns": 1e8, "most": 1.0, "loops": [{"chain": 10.0, "line": 3}], "from": "x"}, "whole": {"cycles": 1e8, "count": 7e8, "from": "x"}}}
        chip = ceilings.load("apple_m3")
        for cores, there in (("P1", True), ("E1", False)):
            got = api.floors({"id": "x", "on": "x", "cores": cores, "notes": [], "chip": chip, "points": [{**p, "reading": reading.read(p, chip, cores)}]})
            self.assertEqual(("latency" in {x["id"] for x in got["limits"]}, "whole_number" in {x["id"] for x in got["limits"]}), (there, there), cores)
            self.assertEqual([x["nothing"] for x in got["unknown"] if x["id"] == "latency"], [] if there else [False], cores)

    def test_what_is_not_known_is_not_a_zero(self):
        p = point(1.0, {}, mem=5e9) | {"ops_source": "unknown"}
        d = {"id": "x", "on": "x", "cores": "P1", "notes": [], "chip": CHIP, "points": [{**p, "reading": reading.read(p, CHIP, "P1")}]}
        got = api.floors(d)
        self.assertEqual({x["id"]: x["why"] for x in got["unknown"]}["arithmetic"], "How many operations it does isn't known.")
        with self.assertRaises(api.Refused):
            api.floors(d, "line9")


class Kept(unittest.TestCase):
    def test_kept_found_and_compared(self):
        a = api.make({"launch": "particles"})
        self.assertEqual(api.find(a["id"])["points"], json.loads(json.dumps(a["points"])))
        self.assertEqual(api.make({"launch": "particles"})["id"], a["id"])                   # the same result twice is kept once
        got = api.compare(a, a)
        self.assertEqual(got["points"][0]["says"], "The same time, within 3%.")
        for bad in ("nothing-like-it", "../state", ""):
            with self.assertRaises(api.Refused):
                api.find(bad)

    def test_reports_are_compared_operation_by_operation(self):
        d = api.make({"file": str(ROOT / "perf/backends/tt/tests/saved/blackhole_matmul")})
        less = {**d, "points": d["points"][1:]}
        got = api.compare(d, less)
        self.assertEqual(([p["name"] for p in got["points"]], [p["faster"] for p in got["points"]]), (["MatmulDeviceOperation"], [1.0]))

    def test_text_and_data(self):
        a = api.make({"launch": "particles"})
        text = cli.show(a)
        self.assertIn("the bandwidth of device memory", text)
        self.assertLess(len(json.dumps(api.brief(a))), 9000)                                 # what one answer of the agent tool holds
        self.assertIn("Kept as " + a["id"], text)

    def test_the_agent_tool_takes_it(self):
        sys.path.append(str(ROOT / "perf"))
        import closeups
        self.assertEqual(closeups.problems(json.loads((ROOT / "roofline/closeups.json").read_text())), [])
        words = closeups.argv("roofline/limits", {"file": str(PROGRAMS / "triad.c"), "function": "kernel", "options": {"n": 1024}})
        self.assertEqual(words[1:4], ["roofline", str(PROGRAMS / "triad.c") + ":kernel", "--n=1024"])


@unittest.skipUnless(APPLE, "counts and times this computer's own cores, and it isn't an Apple Mac whose ceilings are here")
class HandWorked(unittest.TestCase):
    """The programs of expected.json. Counting is exact however busy the computer is; no time is checked."""

    def counted(self, file, n, flags="-O3", timed=False):
        return api.source("cpu").points((PROGRAMS / f"{file}.c").read_text(), flags=flags, n=n, timed=timed)

    def check(self, p, want):
        self.assertEqual(sum(p["ops"].values()), want["ops"])
        for level, n in want["bytes"].items():
            b, room = p["bytes"][level], want.get("within", {}).get(level, 0)
            self.assertAlmostEqual(b["read"] + b["written"], n, delta=room * n, msg=level)

    def test_triads(self):
        for name in ("triad", "triad_small"):
            want = KNOWN["programs"][name]
            self.check(self.counted("triad", want["n"])["points"][0], want)

    def test_a_matrix_multiply(self):
        for name in ("matmul_naive",):
            want = KNOWN["programs"][name]
            self.check(self.counted(name, want["n"])["points"][0], want)

    def test_the_same_in_blocks(self):
        first, fixed, most = KNOWN["programs"]["matmul_blocked"], KNOWN["corrections"]["matmul_blocked"], KNOWN["corrections"]["matmul_blocked_l1"]
        p = self.counted("matmul_blocked", first["n"])["points"][0]
        self.check(p, {"ops": first["ops"], "bytes": {**fixed["bytes"], "mem": 0}, "within": fixed["within"]})
        self.assertLessEqual(p["bytes"]["l1"]["read"] + p["bytes"]["l1"]["written"], most["l1_at_most"])

    def test_a_polynomial(self):
        want = KNOWN["programs"]["polynomial"]
        for file, set_ in (("polynomial", True), ("polynomial_wide", True), ("polynomial_held", False), ("sums", False)):
            p = self.counted(file, want["n"])["points"][0]
            self.check(p, want)
            if not set_:
                self.assertLess(p["beside"], 0.07 * sum(p["turns"].values()), file)          # at most the starting value, once for 16 multiply-adds; a constant that stays in a register takes no unit. Whether clang sets it afresh is clang's choice

    def test_a_sum_in_order_waits_for_itself(self):
        want = KNOWN["corrections"]["ordered"]
        d = api.make({"file": str(PROGRAMS / "ordered.c"), "n": want["n"]})
        self.check(d["points"][0], want)
        got = {x["id"]: x for x in api.floors(d)["limits"]}
        clock = d["ghz"] * 1e9
        if d["cores"] == "E1":                              # a busy Mac timed it there: half as many units, and no latencies are known
            self.assertNotIn("latency", got)
            self.assertAlmostEqual(got["arithmetic"]["least"] * clock, 2 * want["arithmetic_cycles"], delta=0.1 * want["arithmetic_cycles"])
            self.skipTest("The Mac was busy and timed this on an efficiency core, so the chain wasn't checked.")
        self.assertEqual(got["latency"]["kind"], "latency")
        self.assertGreater(got["latency"]["least"] * clock, want["latency_cycles"][0])
        self.assertLess(got["latency"]["least"] * clock, want["latency_cycles"][1])
        self.assertAlmostEqual(got["latency"]["count"] / got["latency"]["rate"], got["latency"]["least"])
        self.assertAlmostEqual(got["arithmetic"]["least"] * clock, want["arithmetic_cycles"], delta=0.05 * want["arithmetic_cycles"])
        self.assertAlmostEqual(got["arithmetic"]["widest"] * clock, want["widest_cycles"], delta=0.05 * want["widest_cycles"])

    def test_a_loop_that_branches_has_no_latency(self):
        text = """#include <stddef.h>
void kernel(size_t n, const int *restrict x, float *restrict out) {
  float s = 1.0f;
  for (size_t i = 0; i < n; i++) { if (x[i] & 1) { s = s * 1.5f + 1.0f; __asm__ volatile("" : "+w"(s)); } else { s = s / 3.0f; __asm__ volatile("nop" : "+w"(s)); } }
  out[0] = s;
}"""
        got = api.floors(api.make({"source": text, "name": "branch.c", "n": 4096}))
        self.assertNotIn("latency", [x["id"] for x in got["limits"]])
        gone = {x["id"]: x for x in got["unknown"]}
        self.assertIn("without branches", gone["latency"]["why"])
        self.assertFalse(gone["latency"]["nothing"])
        self.assertTrue(gone["mem"]["nothing"])

    def test_none_and_not_known_are_told_apart(self):
        got = api.floors(api.make({"source": "#include <stddef.h>\nvoid kernel(size_t n, const float *restrict x, float *restrict y) { for (size_t i = 0; i < n; i++) y[i] = x[i] * x[i] + 3.0f; }\n", "name": "square.c", "n": 4096}))
        self.assertEqual({x["id"]: x["nothing"] for x in got["unknown"]}, {"l2": True, "mem": True} | ({} if "latency" in {x["id"] for x in got["limits"]} else {"latency": True}))
        self.assertIsNone(next(x["widest"] for x in got["limits"] if x["id"] == "whole_number"))

    def test_three_loops(self):
        want = KNOWN["programs"]["three_loops"]
        got = {p["line"]: p for p in self.counted("three_loops", want["n"])["points"] if p["id"].startswith("line")}
        self.assertEqual(sorted(got), [x["line"] for x in want["loops"]])
        for x in want["loops"]:
            self.check(got[x["line"]], x)

    def test_a_pointer_chase(self):
        want = KNOWN["programs"]["chase"]
        d = api.make({"file": str(PROGRAMS / "chase.c"), "n": want["n"]})
        p = d["points"][0]
        self.check(p, want)
        self.assertIn("says little about this one", p["reading"]["says"])


if __name__ == "__main__":
    unittest.main()
