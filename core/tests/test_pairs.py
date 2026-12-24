"""python3 core/tests/test_pairs.py: what an in-order core starts together, against what the sources of each chip say. Nothing here is measured by us."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "core"))
import model  # noqa: E402
import pairs  # noqa: E402


def chip(name):
    return {"curves": [], **json.loads((ROOT / f"chips/{name}.json").read_text(encoding="utf-8"))}


def op(cls, text, uses="", defs="", **more):
    return {"class": cls, "text": text, "uses": uses.split(), "defs": defs.split(), **more}


ADD, ADD2 = ("int", "add x0, x1, x2", "x1 x2", "x0"), ("int", "add x3, x4, x5", "x4 x5", "x3")
LOADS = {  # chip, cycles a turn, the turn, and what says so
    "two adds pair": ("pi3", 1, [ADD, ADD2]),
    "writing one register twice keeps nothing apart": ("pi3", 1, [ADD, ("int", "add x0, x4, x5", "x4 x5", "x0")]),
    "a load a cycle": ("pi3", 1, [("load", "ldr x0, [x1]", "x1", "x0")]),
    "a pointer chase waits 3": ("pi3", 3, [("load", "ldr x0, [x0]", "x0", "x0")]),
    "a shift feeds an add at once, an add feeds a shift after 2": ("pi3", 2, [("shift", "lsl x0, x2, #3", "x2", "x0"), ("int", "add x2, x0, x3", "x0 x3", "x2")]),
    "128-bit instructions start alone": ("pi3", 2, [("simd", "add v0.4s, v1.4s, v2.4s", "v1 v2", "v0"), ("simd", "add v3.4s, v4.4s, v5.4s", "v4 v5", "v3")]),
    "two calculations never pair on an M33": ("pico2", 2, [("int", "adds r0, r1, r2", "r1 r2", "r0"), ("int", "adds r3, r4, r5", "r4 r5", "r3")]),
    "a load and a calculation don't either": ("pico2", 2, [("load", "ldr r0, [r1]", "r1", "r0"), ("int", "adds r3, r4, r5", "r4 r5", "r3")]),
    "an M7 pairs float with integer": ("teensy41", 1, [("int", "adds r0, r1, r2", "r1 r2", "r0"), ("fp", "vadd.f32 s0, s1, s2", "v1 v2", "v0")]),
    "an M7 has one way out for stores": ("teensy41", 2, [("store", "str r0, [r2]", "r0 r2", "", "r0"), ("store", "str r1, [r3]", "r1 r3", "", "r1")]),
}
SUMS = {"a multiply-add's sum on an A53": ("pi3", 4, "fmadd", "fmadd d0, d1, d2, d0"), "on an M33": ("pico2", 1, "mul", "mla v0, v1, v2, v0"),
        "on an M7": ("teensy41", 1, "mul", "mla v0, v1, v2, v0"), "a float sum on an M7": ("teensy41", 3, "fma", "vfma.f32 s0, s1, s2")}


class Pairs(unittest.TestCase):
    def test_what_the_sources_say(self):
        for what, (name, cycles, turn) in LOADS.items():
            turn = [op(*x[:4], **({"data": x[4]} if len(x) > 4 else {})) for x in turn]
            with self.subTest(what):
                self.assertAlmostEqual(model.run(chip(name), "core", turn, 60)["cycles"], cycles, places=2)

    def test_sums(self):
        for what, (name, cycles, cls, text) in SUMS.items():
            with self.subTest(what):
                self.assertAlmostEqual(model.run(chip(name), "core", [op(cls, text, "v1 v2 v0", "v0", late_ones=["v0"])], 60)["cycles"], cycles, places=2)

    def test_what_is_open_starts_and_says_so(self):
        got = model.run(chip("teensy41"), "core", [op("load", "ldr r0, [r2]", "r2", "r0"), op("load", "ldr r1, [r3]", "r3", "r1")], 60)
        self.assertAlmostEqual(got["cycles"], 1, places=2)
        self.assertTrue(any("one word is odd" in x for x in got["left_out"]), got["left_out"])

    def test_the_rule(self):
        def made(*cases):
            return {"pipeline": [{"id": "pairs", "core": "c", "cases": [{"says": s, "first": ["a"], "second": ["b"], **more} for s, more in cases]}], "work": [{"id": "a", "core": "c", "feeds": [1]}]}
        a, b = {"class": "a", "text": "a q"}, {"class": "b", "text": "b"}
        for cases, starts, told in (([("kept", {})], False, None), ([("joined", {})], True, None), ([("joined", {}), ("kept", {})], False, None), ([("kept", {"weak": True})], True, "weak"),
                                    ([("kept", {"only": "on Sundays"})], True, "on Sundays"), ([("unknown", {})], True, "open"), ([("kept", {"first_like": "^a x"})], True, "no source"),
                                    ([("kept", {"first_like": "^a q"})], False, None), ([], True, "isn't known")):
            with self.subTest(cases):
                left = []
                f = pairs.rule(made(*cases), "c", left)
                self.assertEqual(f([a], b) if f else True, starts)
                self.assertTrue(told in left[0] if told else not left, left)
        left = []
        self.assertTrue(pairs.rule(made(("kept", {})), "c", left)([b], a))          # one order only, unless it says both
        self.assertFalse(pairs.rule(made(("kept", {"both": True})), "c", left)([b], a))

    def test_every_rule_names_classes_there_are(self):
        for f in sorted((ROOT / "embedded/cores").glob("*.json")):
            doc = json.loads(f.read_text(encoding="utf-8"))
            known = {w["id"] for w in doc["work"]} | {"all"}
            for c in pairs.rules(doc, "core"):
                self.assertLessEqual({*c["first"], *c["second"]}, known, (f.name, c["text"]))


if __name__ == "__main__":
    unittest.main()
