"""The views of one launch, and the chip's facts, from made-up runs. Needs no GPU, Modal or network. Run: python3 -m unittest gpu/tests/test_look.py"""
import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "gpu"))
import look  # noqa: E402
import measure  # noqa: E402
import units  # noqa: E402

ALL = 0xFFFFFFFF


def run(trace=(), **more):
    """Two SMs with two warps each, over 100 cycles, and whatever was traced."""
    sms = [{"sm": s, "warps": 2, "ctas": 2, "t_entry": 0, "t_exit": e, "live": 2} for s, e in ((0, 100), (1, 50))]
    starts = [{"sm": 0, "bin": 0, "n": 1, "at": 0}, {"sm": 0, "bin": 5, "n": 1, "at": 55}, {"sm": 1, "bin": 0, "n": 2, "at": 0}]
    ends = [{"sm": 0, "bin": 10, "n": 2, "at": 200}, {"sm": 1, "bin": 5, "n": 2, "at": 100}]
    close = {"0": {"warps": [{"warp": 0, "cta": 0, "a": 0, "b": 100}, {"warp": 1, "cta": 1, "a": 55, "b": 100}], "waits": [{"warp": 0, "point": 3, "t": 60, "wait": 40}]}}
    point = {"id": 3, "kind": "sb_wait", "row": 9, "text": "FADD R1, R2, R3", "classes": "memory", "producer": "LDG R2, [R4]", "producer_row": 7, "loop": None}
    return {"look": 1, "gpu": "L4", "file": "a.cu", "function": "f", "blocks": 4, "warps_a_block": 1, "notes": [], "rows": {"7": [12, "LDG R2, [R4]"], "9": [13, "FADD R1, R2, R3"]},
            "registers": {"used": 10, "live_peak": 5, "shared_bytes": 0},
            "time": {"each": 10, "end": 100, "warps": 4, "sms": sms, "starts": starts, "ends": ends, "close": close, "points": [point], "slowed": 1.0},
            "trace": [{"warp": w, "total": len(s), "lost": 0, "steps": s} for w, s in enumerate(trace)] or None, **more}


def access(addresses, how="r", size=4, mask=ALL, row=7):
    return [row, mask, ["global", how, size, list(addresses)]]


class Warps(unittest.TestCase):
    def test_the_picture_of_an_sm_adds_up_to_its_warps_lives(self):
        v = look.warps(run())
        self.assertEqual([round(sum(s["alive"][:-1]) * v["each"]) for s in v["sms"]], [145, 100])
        self.assertEqual(v["sms"][0]["alive"][:7], [1, 1, 1, 1, 1, 1.5, 2])

    def test_a_wait_names_the_instruction_it_waited_for(self):
        c = look.warps(run())["close"][0]
        self.assertEqual(c["most_alive"], 2)
        self.assertEqual([(w["from"], w["to"], w["for"], w["line"], w["text"]) for w in c["warps"][0]["waits"]], [(20, 60, 7, 12, "LDG R2, [R4]")])

    def test_an_sm_nobody_looked_at_is_refused(self):
        with self.assertRaisesRegex(look.Missing, "SM 1 was not looked at"):
            look.warps(run(), 1)


class Lanes(unittest.TestCase):
    def test_lanes_off_are_counted_by_instruction_and_line(self):
        v = look.lanes(run([[[7, ALL], [9, 0xFF]], [[7, ALL], [9, 0xFFFF]]]))
        self.assertEqual([(r["row"], r["runs"], r["on"], r["least"], r["most"]) for r in v["instructions"]], [(7, 2, 32, 32, 32), (9, 2, 12, 8, 16)])
        self.assertEqual(v["on"], 0.6875)
        self.assertEqual((v["lines"][0]["line"], v["lines"][0]["part_of_all_lost"]), (13, 1))

    def test_records_of_one_instruction_are_one_step(self):
        a = {"space": "global", "access": "read", "lanes": {"0": "0x100", "1": "0x104", "2": "0x108"}}
        got = look.steps([{"row": 7, "sass": "@P0 LDG.E.64 R2, [R4]", "dest": "R2", "mask": 3, "addr": a}, {"row": 7, "sass": "@P0 LDG.E.64 R2, [R4]", "dest": "R3", "mask": 3, "addr": a},
                          {"row": 7, "sass": "@P0 LDG.E.64 R2, [R4]", "dest": "R2", "mask": 1, "addr": a}])
        self.assertEqual(got, [[7, 3, ["global", "r", 8, [256, 260]]], [7, 1, ["global", "r", 8, [256]]]])


class Memory(unittest.TestCase):
    def test_stride_and_the_sectors_it_wastes(self):
        v = look.memory(run([[access(range(4096, 4096 + 128, 4)), access((4096 + 64 * i for i in range(32)), row=9)]]))
        near, far = v["instructions"]
        self.assertEqual((near["pattern"], near["lines"], near["sectors"], near["used"]), ("side by side", 1, 4, 1))
        self.assertEqual((far["pattern"], far["lines"], far["sectors"], far["sectors_needed"], far["used"]), ("every 64 bytes", 16, 32, 4, 0.125))

    def test_the_step_to_the_next_time_and_the_lines_warps_share(self):
        v = look.memory(run([[access([0x10000 + 128 * k]) for k in range(3)], [access([0x10000 + 128], "w")], [access([0x900000])]]))
        self.assertEqual(v["instructions"][0]["pattern"], "one lane")
        self.assertEqual([(p["lines"], p["shared"], p["written_and_shared"]) for p in v["places"]], [(3, 1, 1), (1, 0, 0)])
        one = look.memory(run([[access([0x10000 + 128 * k]) for k in range(3)]]))
        self.assertEqual(one["instructions"][0]["next"], 128)

    def test_lanes_at_one_address_need_one_sector(self):
        r = look.memory(run([[access([4096] * 32)]]))["instructions"][0]
        self.assertEqual((r["pattern"], r["sectors"], r["sectors_needed"]), ("the same address", 1, 1))

    def test_shared_memory_moves_no_sectors(self):
        steps = [[9, ALL, ["shared", "r", 4, [16 + 4 * i for i in range(32)]]], access(range(4096, 4096 + 128, 4))]
        v = look.memory(run([steps]))
        far, own = v["instructions"]
        self.assertEqual([own[k] for k in ("lines", "sectors", "sectors_needed", "used")], [None] * 4)
        self.assertEqual((own["pattern"], own["runs"], far["used"]), ("side by side", 1, 1))
        self.assertIn("Shared memory isn't a cache", v["notes"][-1])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            look.say_memory(v)
        self.assertEqual(out.getvalue().count("sectors"), 1)

    def test_nothing_traced_says_why(self):
        with self.assertRaisesRegex(look.Missing, "the studio's reason"):
            look.memory(run(notes=["the studio's reason"]))


class Caches(unittest.TestCase):
    def test_a_request_is_a_stretch_of_touched_sectors_in_a_line(self):
        whole = look.requests(run([[access(range(4096, 4096 + 128, 4))]]))
        self.assertEqual([r[2:5] for r in whole], [(4096, 128, "r")])
        apart = look.requests(run([[access(4096 + 64 * i for i in range(4))]]))
        self.assertEqual([r[2:4] for r in apart], [(4096, 4), (4160, 4), (4224, 4), (4288, 4)])
        self.assertEqual([r[2:4] for r in look.requests(run([[access([4096] * 32)]]))], [(4096, 4)])

    def test_warps_take_turns(self):
        self.assertEqual([(r[0], r[1]) for r in look.requests(run([[access([4096]), access([8192])], [access([4096])]]))], [(0, 0), (0, 1), (1, 0)])

    def test_l1_is_as_large_as_shared_memory_leaves_it(self):
        size = lambda b, used=10: next(m for m in look.levels(run(registers={"used": used, "live_peak": 5, "shared_bytes": b}, warps_a_block=8))[0] if m["id"] == "l1")["size"]["value"]  # noqa: E731
        self.assertEqual([size(0), size(1024), size(16384)], [91136, 58368, 21504])

    def test_without_the_simulator_it_says_so(self):
        real, look.MODEL = look.MODEL, ROOT / "cache" / "nothing.py"
        try:
            with self.assertRaisesRegex(look.Missing, "cache simulator"):
                look.caches(run([[access([4096])]]))
        finally:
            look.MODEL = real

    @unittest.skipUnless(look.MODEL.is_file(), "cache/model.py is in another change")
    def test_a_line_loaded_twice_hits_once_and_a_stored_one_does_not_stay(self):
        v = look.caches(run([[access([4096]), access([4100]), access([8192], "w", row=9), access([8192], row=9)]]))
        l1 = next(x for x in v["levels"] if x["id"] == "l1")
        self.assertEqual((l1["hits"], l1["misses"], l1["passed"]), (1, 2, 1))
        self.assertEqual(v["source"], "modelled")


class Registers(unittest.TestCase):
    def test_warps_that_fit(self):
        self.assertEqual([look.fit(n) for n in (1, 40, 41, 64, 148, 255)], [48, 48, 40, 32, 12, 8])
        v = look.registers(run(registers={"used": 148, "live_peak": 113, "shared_bytes": 0}, warps_a_block=8))
        self.assertEqual((v["source"], v["warps_fit"], v["warps_in_whole_blocks"]), ("modelled", 12, 8))

    def test_a_model_that_what_was_seen_contradicts_says_so(self):
        many = run(registers={"used": 255, "live_peak": 200, "shared_bytes": 0})
        many["time"]["close"]["0"]["warps"] = [{"warp": w, "cta": w, "a": 0, "b": 100} for w in range(9)]
        self.assertIn("it is wrong for this kernel", " ".join(look.registers(many)["notes"]))


class Commands(unittest.TestCase):
    def test_every_view_prints_words_and_json(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "look.json"
            sample = run([[access(range(4096, 4224, 4)), [9, 0xFF]]])
            f.write_text(json.dumps({**sample, "control": {r: [1, False, None, None, [], 0] for r in sample["rows"]}}))
            for what in (v for v in look.VIEWS if v != "caches" or look.MODEL.is_file()):
                for more in ([], ["--json"]):
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        self.assertEqual(look.main([what, str(f), *more]), 0)
                    if more:
                        self.assertEqual(json.loads(out.getvalue())["function"], "f")

    def test_taking_one_needs_a_person(self):
        class Yes:
            ok, why, cost = True, "", "about 3 cents"
        import backends
        real, backends.load = backends.load, lambda name: type("M", (), {"TITLE": "GPU", "ready": staticmethod(lambda: Yes)})
        stdin, sys.stdin = sys.stdin, io.StringIO("y\n")
        try:
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(look.main(["take", "a.cu", "-o", "x.json"]), 2)
                self.assertEqual(measure.main(["run", "-o", "x.txt"]), 2)
            self.assertIn("Nothing was run", err.getvalue())
        finally:
            backends.load, sys.stdin = real, stdin


class Chip(unittest.TestCase):
    TEXT = "D\tname\t\tNVIDIA L4\nD\tSMs\t\t58\nM\tCopy to the card, pinned memory\tbytes/s\t1e10\t1.2e10\t1.3e10\nC\tLoad latency by size\t16384\tcycles\t40\t41\t42\n"

    def test_measured_facts_replace_only_their_own(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.json"
            f.write_text(json.dumps({"facts": [{"name": "kept", "source": "a paper"}]}))
            for _ in range(2):
                measure.write(self.TEXT, f, "2026-12-23")
            got = json.loads(f.read_text())
        self.assertEqual([x["name"] for x in got["facts"]], ["kept", "SMs, as the driver says", "Copy to the card, pinned memory"])
        self.assertEqual((got["facts"][2]["value"], got["facts"][2]["unit_of"], got["facts"][2]["spread"]), (12, "GB/s", [10, 13]))
        self.assertEqual(got["curves"][0]["points"], [[16384, 41]])

    def test_curves_keep_their_series_and_the_other_programs_facts_stay(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.json"
            f.write_text(json.dumps({"facts": []}))
            measure.write(self.TEXT, f, "2026-12-23")
            measure.write("D\tname\t\tNVIDIA L4\nC\tL2, latency by places\t64 bytes apart\t100\tcycles\t1\t2\t3\nM\tLoad of a line, with nothing before it\tcycles\t1\t2\t3\n", f, "2026-12-23", "caches.cu")
            got = json.loads(f.read_text())
        self.assertEqual(len(got["facts"]), 3)
        self.assertEqual([(c["name"], c.get("series"), c["x"], c["unit"]) for c in got["curves"]],
                         [("Load latency by size", None, "bytes", "memory"), ("L2, latency by places", "64 bytes apart", "places", "l2")])

    def test_the_memory_levels_say_where_each_value_is_from(self):
        levels = json.loads((ROOT / "chips/l4.json").read_text(encoding="utf-8"))["memory"]
        ids = {m["id"] for m in levels}
        for m in levels:
            self.assertIn(m["next"], ids | {None})
            for k, v in m.items():
                if isinstance(v, dict):
                    self.assertTrue(v["source"], (m["id"], k))
                    self.assertEqual(v["value"] is None, v["kind"] == "unknown", (m["id"], k))
                    self.assertTrue(v["kind"] != "measured" or v["on"] == "NVIDIA L4")

    def test_the_l4s_file_keeps_the_rules(self):
        doc = json.loads((ROOT / "chips/l4.json").read_text(encoding="utf-8"))
        units = {u["id"] for u in doc["units"]}
        for f in doc["facts"]:
            self.assertIn(f["unit"], units)
            self.assertTrue(f["source"])
            self.assertEqual(f["value"] is None, f["kind"] == "unknown", f["name"])
            if f["kind"] == "unknown":
                self.assertTrue(f["note"])
            if f["kind"] == "measured":
                self.assertEqual(f["on"], doc["name"])
        self.assertIsNone(re.search(r"GPU-[0-9a-f]{8}|[Ss]erial", json.dumps(doc)))

    def test_the_views_and_the_chip_file_agree(self):
        facts = {(f["unit"], f["name"]): f["value"] for f in json.loads((ROOT / "chips/l4.json").read_text(encoding="utf-8"))["facts"]}
        self.assertEqual((look.FILE, look.fit(1), look.fit(40), look.fit(41) < 48), (facts["regs", "32-bit registers an SM"], facts["sm", "Warps that can live at once"], 48, True))


class Core(unittest.TestCase):
    """The core part: on a kernel NVIDIA's compiler made, whose instruction words come with this repository, and on schedules worked out by hand."""
    def setUp(self):
        d = json.loads((Path(__file__).parent / "sgemm_tiled.json").read_text(encoding="utf-8"))
        self.run_ = {"look": 1, "gpu": "L4", "file": "gemm.cu", "function": d["function"], "warps_a_block": 8,
                     "rows": {k: [None, v] for k, v in d["rows"].items()}, "control": {k: units.from_word(w) for k, w in d["words"].items()}}
        self.chip = units.Chip()

    def small(self, *rows):
        """rows: (sass, stall, yields, sets, waits for)"""
        return {"function": "f", "warps_a_block": 1, "rows": {str(i): [None, r[0]] for i, r in enumerate(rows)},
                "control": {str(i): [r[1], r[2], r[3], None, r[4], 0] for i, r in enumerate(rows)}}

    def test_each_use_waits_for_the_load_that_feeds_it(self):
        rows = {r["row"]: r for r in units.table(self.run_, self.chip)["rows"]}
        fed = {62: [52], 64: [53], 73: [60, 59, 58], 96: [95]}
        for at, by in fed.items():
            self.assertEqual([o["row"] for w in rows[at]["waits"] for o in w["on"]], by)
        self.assertEqual(rows[62]["can"], ["fma_heavy", "fma_lite"])
        self.assertEqual((rows[94]["sass"].split()[0], rows[94]["busy"]), ("IMAD.WIDE", 4))

    def test_the_studio_text_says_the_same(self):
        text = "[0xd0] {S5 Y W2 R- B0,3} FFMA R5, R4, R3, R2 ;\n[0xe0] {!S1 W- R1 B-}    IMAD.WIDE R2, R4, R5, c[0x0][0x168] ;"
        self.assertEqual(units.from_spans(text), {"13": [5, True, 2, None, [0, 3], None], "14": [1, False, None, 1, [], None]})

    def recorded(self):
        import gzip
        return json.loads(gzip.decompress((ROOT / "launch/examples/blend.json.gz").read_bytes()))

    def test_the_scheduling_an_l4_gave(self):
        """The studio's own text of a real build goes on after the listing, with a jump to itself and padding."""
        text, run = (Path(__file__).parent / "slots_check_text.txt").read_text(encoding="utf-8"), self.recorded()
        self.assertEqual((len(units.from_spans(text)), len(run["rows"])), (144, 128))
        self.assertEqual(units.for_listing(text, run["rows"]), run["control"])
        self.assertEqual(units.for_listing(text, {**run["rows"], "4": [None, "FADD R1, R2, R3"]}), {})
        self.assertEqual(units.for_listing(text, {**run["rows"], "900": [None, "EXIT"]}), {})
        self.assertEqual(units.for_listing("", {}), {})

    def test_barriers_and_branches_are_put_back_into_a_trace(self):
        run = self.recorded()
        rows, cut = units.path(run, run["trace"][0])
        self.assertTrue(cut)
        self.assertEqual(rows[:20], [str(i) for i in range(20)])                 # with the EXIT at 5 that no lane took
        turn = [str(i) for i in range(18, 121)]                                   # barriers at 20 and 119, the branch back at 120
        self.assertEqual(rows[18:18 + 2 * len(turn)], turn * 2)
        whole, _ = units.path({"rows": {"0": [1, "MOV R1, R2"], "1": [1, "BAR.SYNC 0x0"], "2": [1, "EXIT"], "3": [1, "BRA `(.L_x_1)"]}}, {"steps": [[0, 1]], "lost": 0})
        self.assertEqual(whole, ["0", "1", "2"])

    def test_an_sm_is_as_full_as_it_was(self):
        """With only the traced block on it, the model would say 54% for a launch that used 84%."""
        run = self.recorded()
        self.assertEqual((look.alive(run), look.slots(run)["warps"]), (48, 48))
        self.assertEqual(look.slots(run, 8)["warps"], 8)
        run["time"] = None
        self.assertEqual(look.alive(run), 48)
        self.assertEqual(look.alive({**run, "registers": {"used": 148}}), 8)      # 12 fit, one whole block of 8
        self.assertEqual(look.alive({**run, "blocks": 2}), 16)
        self.assertEqual(look.alive({"rows": {}}), 48)

    def test_the_share_of_slots_used_is_what_an_l4_used(self):
        run = self.recorded()
        rows = [*range(18), *list(range(18, 121)) * 6, *range(121, 128)]          # the 6 turns of the loop: 21 + 6 x 103 + 9 are the 648 records the card wrote
        run["trace"] = [{"warp": i, "lost": 0, "steps": [[r, 0xffffffff] for r in rows]} for i in range(8)]
        cycles = run["plain"]["us"] * run["plain"]["mhz"][0]
        card = len(rows) * run["blocks"] * run["warps_a_block"] / (58 * 4 * cycles)
        self.assertAlmostEqual(card, 0.844, 3)
        said = []
        for where in units.ANSWERS:
            s = units.slots(run, 48, where, self.chip)["slots"]
            said.append(round(s["used"] / (s["all"] - s.get("empty", 0)), 2))
        self.assertEqual(said, [0.87, 0.87, 0.83])

    def test_a_wait_in_a_loop_is_for_the_turn_before(self):
        rows = units.table(self.small(("FADD R1, R0, R2", 4, False, None, [0]), ("LDS R0, [R3]", 1, False, 0, []), ("EXIT", 5, False, None, [])), self.chip)["rows"]
        self.assertEqual([(o["row"], o["from_the_turn_before"]) for o in rows[0]["waits"][0]["on"]], [(1, True)])

    def test_three_registers_of_one_bank(self):
        rows = units.table(self.small(("FFMA R0, R28, R30, R32", 4, False, None, []), ("FFMA R0, R28, R29, R32", 4, False, None, []), ("EXIT", 5, False, None, [])), self.chip)["rows"]
        self.assertEqual([r["bank"]["extra"] for r in rows[:2]], [1, 0])

    def test_cycles_worked_out_by_hand(self):
        chain = self.small(("LDS R0, [R3]", 1, False, 0, []), ("FADD R1, R0, R2", 4, False, None, [0]), ("EXIT", 5, False, None, []))
        got = units.slots(chain, 1, chip=self.chip)                  # the load is there after 24, the add's reader 4 later
        self.assertEqual([x["issued"] for x in got["life"]], [0, 24, 28])
        self.assertEqual((got["cycles"], got["slots"]["result"], got["slots"]["count"]), (29, 23, 3))
        wide = self.small(("DFMA R0, R2, R4, R6", 1, False, None, []), ("EXIT", 5, False, None, []))
        got = units.slots(wide, 4, chip=self.chip)                   # one 64-bit unit for all four schedulers, 16 cycles a warp
        self.assertEqual((got["cycles"], got["units"]["fp64"]["busy_cycles"]), (50, 64))
        self.assertGreater(got["slots"]["unit:fp64"], 0)

    def test_every_place_is_accounted_for(self):
        for warps in (1, 8, 48):
            for where in units.ANSWERS:
                got = units.slots(self.run_, warps, where, self.chip)
                s = dict(got["slots"])
                self.assertEqual(s.pop("all"), 4 * got["cycles"])
                self.assertEqual(sum(s.values()), 4 * got["cycles"])
                self.assertEqual(s["used"], 100 * warps)
        self.assertEqual({w["sass"].split(".")[0] for w in got["worst"] if w["cause"] == "sync"}, {"BAR"})

    def test_a_barrier_that_never_opens_is_said(self):
        run = self.small(("BAR.SYNC.DEFER_BLOCKING 0x0", 5, False, None, []), ("EXIT", 5, False, None, []))
        run["warps_a_block"], run["trace"] = 2, [{"steps": [[0, 1], [1, 1]], "lost": 0}, {"steps": [[1, 1]], "lost": 0}]
        self.assertEqual(units.slots(run, 2, chip=self.chip)["slots"]["used"], 3)         # the other has left, so it opens
        with self.assertRaises(ValueError):
            units.slots(run, 49, chip=self.chip)

    def test_a_file_without_scheduling_says_so(self):
        run = {**self.run_, "control": {}}
        self.assertFalse(units.table(run, self.chip)["scheduling"])
        with self.assertRaises(ValueError):
            units.slots(run, chip=self.chip)

    def test_the_commands_print_both(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "look.json"
            f.write_text(json.dumps(self.run_))
            for what in ("units", "slots"):
                for more in ([], ["--json"]):
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        self.assertEqual(look.main([what, str(f), *more]), 0)
                    self.assertGreater(len(out.getvalue()), 200)

    def test_the_chip_file_agrees_with_the_timings_it_names(self):
        floors, law = self.chip.floors, json.loads(units.LAW.read_text(encoding="utf-8"))["archs"]["sm_89"]
        for part, op in (("alu", "IADD3"), ("xu", "I2F.S16"), ("fp64", "DFMA"), ("fma_heavy", "IMAD.U32")):
            self.assertAlmostEqual(self.chip.parts[part]["rate"]["value"], 1 / floors[op]["floor_cyop"])
        self.assertEqual(self.chip.parts["banks"]["count"]["value"], law["banks"]["count"])
        self.assertEqual(self.chip.parts["pick"]["width"]["value"], law["issue"]["per_cycle"])
        self.assertEqual([self.chip.work[k]["latency"]["value"] for k in ("load", "shared", "const", "double")], [law["release"]["values"][k]["value"] for k in ("LDG", "LDS", "LDC", "DFMA")])
        for p in self.chip.parts.values():
            self.assertTrue(all(n in self.chip.parts for n in p.get("next", [])), p["id"])


if __name__ == "__main__":
    unittest.main()
