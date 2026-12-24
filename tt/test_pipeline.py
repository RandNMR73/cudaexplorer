"""The listing model and the documented pipeline: python3 tt/test_pipeline.py   (a second, no card; needs `tt-setup`)

Each sequence is worked out by hand from the page named beside it. None was run on a chip, and ttsim keeps no time to compare with.
"""
import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import chip_facts  # noqa: E402
import pipeline  # noqa: E402
import pipeline_facts  # noqa: E402
import ttapi  # noqa: E402
import ttcore  # noqa: E402

READY = ttcore.source_dir().is_dir()
PARTS = {"id", "core", "stage", "name", "kind_of", "takes", "next", "about", "per", "count", "shared_by", "size", "width", "latency", "rate"}      # core/FORMAT.md
KINDS = {"width", "queue", "unit", "predictor", "table"}


def walk(chip, *ins):
    """The model's rows for a few instructions: a name, (name, {argument: value}), or a RISC-V row as text with a tab."""
    rows = []
    for x in ins:
        name, args = (x, {}) if isinstance(x, str) else x
        if name.endswith(":"):
            rows.append({"label": name[:-1]})
        elif "\t" in name:
            rows.append({"text": name, "op": name.split("\t")[0], "vec": None, "line": 1})
        else:
            rows.append({"text": name, "op": name, "vec": "tensix", "line": 1, "word": ttcore.encode(chip, name, **args)})
    got = pipeline.model(rows, [{"id": "f", "name": "f", "start": 0, "end": len(rows)}], chip, ttcore.atlas("tensix"))
    return [r.get("pipe") for r in rows], got["functions"]


def starts(chip, *ins):
    return [p["at"] for p in walk(chip, *ins)[0]]


def stall(block, bit):
    return "STALLWAIT", {"stall_res": block, "wait_res": 1 << bit}


@unittest.skipUnless(READY, "ttsim isn't set up")
class Listing(unittest.TestCase):
    def both(self, want, *ins):
        for chip in ("wh", "bh"):
            with self.subTest(chip=chip):
                self.assertEqual(starts(chip, *ins), want)

    def test_every_instruction_has_the_unit_its_block_mask_gives(self):
        page = Path(ttcore.HOME, f"tt-isa-{ttcore.DOCS['commit'][:12]}", chip_facts.C, "STALLWAIT.md")
        if not page.is_file():
            self.skipTest("Tenstorrent's documentation isn't here")
        text = page.read_text(encoding="utf-8")
        text = text[text.index("uint9_t BlockMaskBits"):]
        text = text[:text.index("\n```")]
        want = {n: int(bits, 16) for names, bits in re.findall(r"((?:\s*case \w+:|\s*//[^\n]*)+)\s*return (0x\w+);", text) for n in re.findall(r"case (\w+):", names)}
        self.assertGreater(len(want), 100)
        for chip in ("wh", "bh"):
            for op in ttcore.isa(chip):
                bits = want.get(pipeline.base(op).replace("SFP_STOCH_RND", "SFPSTOCHRND")) or want.get(op)
                if bits and bits != 0x1FF:
                    self.assertEqual(pipeline.BLOCK[pipeline.unit_of(op, ttcore.atlas("tensix"))], bits, op)

    def test_units_that_take_one_a_cycle(self):
        self.both([0, 1, 2, 3], "ELWADD", "ELWADD", "SETRWC", "SETADC")                       # MatrixUnit.md, MiscellaneousUnit.md

    def test_matrix_rules(self):
        self.both([0, 4], "MOVD2B", "ELWADD")                                                 # MOVD2B.md: three cycles for MOVD2B only
        self.both([0, 1], "MOVD2B", "MOVD2B")
        self.both([0, 1], "MOVD2B", "SFPNOP")
        self.both([0, 2], "SHIFTXB", "SETRWC")                                                # SHIFTXB.md: one more cycle
        self.both([0, 4], "MOVA2D", "MVMUL")                                                  # MOVA2D.md: a list of readers of Dst waits
        self.both([0, 1], "MOVA2D", "ELWADD")                                                 # and ELWADD isn't on it
        self.assertEqual(starts("wh", "MOVD2A", "ELWADD"), [0, 2])                            # MOVD2A.md: one cycle, two on Blackhole
        self.assertEqual(starts("bh", "MOVD2A", "ELWADD"), [0, 3])

    def test_the_scalar_unit_holds_the_thread_on_wormhole_only(self):                         # ScalarUnit.md
        self.assertEqual(starts("wh", "ADDGPR", "SFPNOP", "ADDGPR"), [0, 3, 4])
        self.assertEqual(starts("bh", "ADDGPR", "SFPNOP", "ADDGPR"), [0, 1, 3])
        self.assertEqual(walk("bh", "ADDGPR", "SFPNOP")[0][1]["beside"], ["thcon"])
        self.both([0, 3], "ATINCGET", "ADDGPR")                                               # not the 12 cycles that L1 needs between repeats
        self.assertEqual(walk("bh", "LOADIND", "NOP", "NOP", "NOP", "NOP", "NOP")[0][5]["beside"], ["thcon"], "its result comes later")

    def test_vector_rules(self):
        self.both([0, 2], "SFPSWAP", "SFPMOV")                                                # SFPSWAP.md
        self.both([0, 1], "SFPSWAP", "SFPNOP")
        late = ("SFPMAD", {"lreg_dest": 1}), ("SFPMAD", {"lreg_src_a": 1, "lreg_dest": 2})
        self.assertEqual(starts("wh", *late), [0, 1], "Wormhole doesn't wait")                # SFPMAD.md
        self.assertEqual(starts("bh", *late), [0, 2])
        self.assertEqual(starts("bh", late[0], ("SFPMAD", {"lreg_src_a": 3, "lreg_src_b": 3, "lreg_src_c": 3})), [0, 1])

    def test_configuration_rules(self):                                                       # ConfigurationUnit.md
        self.both([0, 2], "WRCFG", "RMWCIB0")
        self.both([0, 1], "WRCFG", "WRCFG")
        self.both([0, 1], "WRCFG", "SETC16")
        self.assertEqual(starts("wh", "RDCFG", "NOP"), [0, 2])
        self.assertEqual(starts("bh", "RDCFG", "NOP"), [0, 1])
        self.assertEqual(starts("bh", "CFGSHIFTMASK", "CFGSHIFTMASK"), [0, 2])
        self.assertEqual(starts("bh", "STREAMWRCFG", "RMWCIB0"), [0, 5])
        self.assertEqual(starts("bh", "STREAMWRCFG", "STREAMWRCFG"), [0, 1])

    def test_a_wait_holds_only_what_its_mask_names(self):                                     # STALLWAIT.md
        for chip, bit in (("wh", 7), ("bh", 4)):                                              # the matrix unit's condition
            with self.subTest(chip=chip):
                rows, _ = walk(chip, "ELWADD", stall(4, bit), "SFPNOP", "PACR")
                self.assertEqual([r["at"] for r in rows], [0, 1, 2, 5])
                self.assertEqual((rows[1]["holds"], rows[1]["asks"]), (["pack"], ["the matrix unit to finish this thread's instructions"]))
                self.assertEqual(rows[2]["beside"], ["fpu"])
                self.assertEqual(rows[3]["beside"], [], "the matrix unit is empty by then")
                self.assertEqual(starts(chip, stall(0x1FF, bit), "NOP"), [0, 2])
                self.assertEqual(starts(chip, stall(0xFF, bit), "NOP"), [0, 1], "only all nine bits hold a NOP")

    def test_one_unpacker_is_not_the_other(self):
        rows, _ = walk("bh", ("UNPACR", {"unpack_block_selection": 1}), stall(64, 1), "ELWADD")
        self.assertEqual([r["at"] for r in rows], [0, 2, 4])                                  # UNPACR_Regular.md: two cycles of addresses
        self.assertEqual(rows[2]["beside"], ["unpack"], "it waited for unpacker 0, and unpacker 1 was at work")
        self.assertEqual(walk("bh", ("UNPACR", {"unpack_block_selection": 1}), stall(64, 2), "ELWADD")[0][2]["beside"], [])

    def test_a_wait_without_a_known_end_has_no_number(self):
        rows, _ = walk("wh", ("SEMWAIT", {"stall_res": 64, "sem_sel": 0b101, "wait_sem_cond": 1}), "MVMUL")
        said = {w["for"]: w["cycles"] for w in rows[1]["waits"]}
        self.assertIsNone(said["semaphores 0 and 2 to rise above 0"])
        self.assertIsNone(said["a filled bank of SrcA and SrcB"])

    def test_replay_plays_what_was_recorded(self):                                            # REPLAY.md
        record = ("REPLAY", {"len": 2, "load_mode": 1})
        rows, sums = walk("bh", record, "SFPSWAP", "SFPMOV", ("REPLAY", {"len": 2}), "NOP")
        self.assertEqual([r["at"] for r in rows], [None, None, None, 0, 3])
        self.assertEqual((sums[0]["instructions"], sums[0]["units"], sums[0]["waiting"]), (3, {"sfpu": 2, "misc": 1}, 1))
        rows, _ = walk("bh", ("REPLAY", {"len": 2}), "NOP")
        self.assertIsNone(rows[0]["at"], "nothing here recorded it")
        self.assertEqual(rows[1]["at"], 0)

    def test_nothing_is_carried_over_a_label_a_call_or_an_unknown_push(self):
        for cut in ("x:", "call\tf", "MOP"):
            with self.subTest(cut=cut):
                self.assertEqual(walk("wh", "MOVD2B", cut, "ELWADD")[0][2]["at"], 0)
        rows, _ = walk("wh", "lui\ta3, 1048128", "MOVD2B", "sw\ta1, 0(a3)", "ELWADD", "lui\ta3, 32", "sw\ta1, 0(a3)", "NOP")
        self.assertIsNone(rows[2]["unit"])
        self.assertEqual((rows[3]["at"], rows[6]["at"]), (0, 1), "an ordinary store isn't a push")
        self.assertEqual(rows[5]["unit"], "rv")

    def test_the_summary_adds_up(self):
        for file in sorted((HERE / "examples").glob("*.c")):
            for chip in ("wh", "bh"):
                got = ttcore.compile_kernel(file.read_text(), chip)
                self.assertEqual(got["pipeline"]["kind"], "modelled")
                for f in got["pipeline"]["functions"]:
                    self.assertEqual(sum(f["units"].values()), f["instructions"])
                    self.assertEqual(sum(s["instructions"] for s in f["stretches"]), f["instructions"])
                    self.assertEqual(sum(s["cycles"] for s in f["stretches"]), f["instructions"] + f["waiting"], "a cycle is an instruction or a wait")
                for r in got["rows"]:
                    self.assertTrue("label" in r or r["op"] == ".word" or "pipe" in r)
                    for w in r.get("pipe", {}).get("waits", []):
                        self.assertTrue(w["for"] and w["source"])
                json.dumps(got, allow_nan=False)


class Stages(unittest.TestCase):
    def test_stages_are_whole(self):
        for chip in chip_facts.NAMES:
            file = json.loads(chip_facts.path(chip).read_text(encoding="utf-8"))
            got, classes = file["pipeline"], {w["id"] for w in file["work"]} | {"all"}
            ids = [s["id"] for s in got]
            self.assertEqual(len(ids), len(set(ids)))
            self.assertEqual([s["stage"] for s in got if s["id"].startswith("tx_")][-1], "middle")
            for s in got:
                with self.subTest(chip=chip, stage=s["id"]):
                    self.assertIn(s["kind_of"], KINDS)
                    self.assertIn(s["stage"], ("front", "middle", "back", "end"))
                    self.assertLessEqual(set(s["next"]), set(ids))
                    self.assertLessEqual(set(s), PARTS)
                    self.assertIn(s["core"], [c["id"] for c in file["cores"]])
                    self.assertLessEqual(set(s["takes"]), classes)
                    self.assertTrue(s["about"] and s["count"]["value"] and s["shared_by"]["value"])
                    for _, v in chip_facts.values(s):
                        self.assertLessEqual(set(v), {"value", "unit", "kind", "source", "note", "least", "most"})
                        self.assertIn(v["kind"], ("documented", "modelled", "unknown"))
                        self.assertEqual(v["value"] is None, v["kind"] == "unknown")
                        self.assertTrue(v["source"].startswith("https://github.com/tenstorrent/tt-isa-documentation/"))
                        self.assertTrue(v.get("note") or v["kind"] == "documented")
            self.assertLessEqual(set(pipeline.UNITS) - {"rv", "front"}, set(ids))
            if READY:
                self.assertEqual(ttapi.stages("wh" if chip == "wormhole" else "bh"), got)

    def test_a_wrong_citation_is_found(self):
        docs = ttcore.HOME / f"tt-isa-{ttcore.DOCS['commit'][:12]}"
        if not docs.is_dir():
            self.skipTest("Tenstorrent's documentation isn't here")
        real = pipeline_facts.stages
        try:
            pipeline_facts.stages = lambda chip: [s | ({"rate": s["rate"] | {"words": "words that aren't there"}} if s["id"] == "tx_replay" else {}) for s in real(chip)]
            self.assertEqual(len(chip_facts.check(docs)), 2, "one for each chip")
        finally:
            pipeline_facts.stages = real


if __name__ == "__main__":
    unittest.main()
