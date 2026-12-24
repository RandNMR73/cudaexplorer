"""python3 embedded/tests/test_pairing.py: which two instructions start together, and what says so. Nothing is built or run."""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import emapi  # noqa: E402
import emcore as e  # noqa: E402
import pairing  # noqa: E402
import published  # noqa: E402

ASKED = [  # board, first, second, the answer, and words of the reason that decides
    ("pi3", "ldr x0, [x1]", "add x2, x0, x3", "apart", "ready 2 cycles after"),
    ("pi3", "ldr x0, [x1]", "add x2, x4, x3", "together", "The rule for ldr x0"),
    ("pi3", "lsl x0, x1, #3", "add x2, x0, x3", "together", "ready in the same cycle"),
    ("pi3", "add x0, x1, x2", "str x0, [x3]", "together", "ready in the same cycle"),
    ("pi3", "add x3, x1, x2", "str x0, [x3]", "apart", "ready 3 cycles after"),
    ("pi3", "ldr x0, [x1]", "ldr x2, [x3]", "apart", "there is one"),
    ("pi3", "fadd v0.4s, v1.4s, v2.4s", "add x0, x1, x2", "open", "The rule for fadd v0.4s"),
    ("pi3", "madd x0, x1, x2, x0", "madd x0, x3, x4, x0", "apart", "ready 1 cycle after"),
    ("pi3", "ldr x0, [x1], #8", "add x1, x1, x2", "open", "moved pointer"),
    ("pico2", "adds r0, r1, r2", "adds r3, r4, r5", "apart", "The rule for adds"),
    ("pico2", "subs r0, r0, #1", "bne 1f", "open", "only after a short instruction"),
    ("teensy41", "ldr r0, [r1]", "str r0, [r2]", "together", "ready in the same cycle"),
    ("teensy41", "adds r0, r1, r2", "adcs r3, r4, r5", "apart", "the flags from the first"),
    ("teensy41", "vldr d0, [r0]", "adds r1, r2, r3", "apart", "The rule for vldr"),
    ("pico", "adds r0, r0, #1", "adds r1, r1, #1", "apart", "one instruction a cycle"),
    ("pico2-riscv", "add a0, a1, a2", "add a3, a4, a5", "apart", "one instruction a cycle")]


class Pairing(unittest.TestCase):
    def test_answers(self):
        for ident, first, second, can, words in ASKED:
            with self.subTest(f"{ident}: {first} + {second}"):
                got = pairing.ask(e.board(ident), first, second)
                self.assertEqual(got["can"], can)
                self.assertIn(words, " ".join(r["text"] for r in got["reasons"] if r["decides"]))

    def test_nothing_is_a_time(self):
        self.assertEqual(set(pairing.ask(e.board("pi3"), "load", "int")), {"can", "first", "second", "classes", "reasons", "says"})

    def test_every_reason_has_a_source_or_says_that_none_was_found(self):
        for ident in ("pi3", "pico2", "teensy41"):
            b = e.board(ident)
            kinds = [k["id"] for k in pairing.matrix(b)["kinds"]]
            for one in kinds:
                for two in kinds:
                    for r in pairing.ask(b, one, two)["reasons"]:
                        self.assertTrue(r.get("source") or "o source read" in r["text"], (ident, one, two, r))

    def test_refusals(self):
        for ident, first, second, words in (("pi5", "add x0, x1, x2", "add x3, x4, x5", "in any order"), ("pi3", "fcvt s0, d1", "add x3, x4, x5", "facts for"), ("pi3", "", "add x3, x4, x5", "Give two"), ("pi3", "add", "add x3, x4, x5", "operands"),
                                            ("pi3", None, 3, "Give two"), ("pi3", "???", "add x0, x0, x0", "isn't an instruction")):
            with self.assertRaisesRegex(e.Refused, words):
                pairing.ask(e.board(ident), first, second)

    def test_reading(self):
        arm, thumb = ({w["id"]: "" for w in e.inside(e.board(i))["work"]} for i in ("pi3", "teensy41"))
        for text, arch, want in (("add x0, x1, x2, lsl #3", "arm64", ("shifted", ["x1", "x2"], ["x0"])), ("stp x0, x1, [sp, #-16]!", "arm64", ("store", ["x0", "x1", "sp"], ["sp"])), ("fmadd d0, d1, d2, d0", "arm64", ("fmadd", ["v1", "v2", "v0"], ["v0"])),
                                 ("b.eq 1f", "arm64", ("branch", ["flags"], [])), ("cbz w3, 1f", "arm64", ("branch", ["x3"], [])), ("adds r0, #1", "thumb", ("int", ["r0"], ["r0", "flags"])), ("ldmia r0!, {r1-r3}", "thumb", ("load", ["r0"], ["r1", "r2", "r3", "r0"])),
                                 ("vadd.f64 d0, d1, d2", "thumb", ("fadd64", ["v2", "v3", "v4", "v5"], ["v0", "v1"])), ("umull r0, r1, r2, r3", "thumb", ("mul", ["r2", "r3"], ["r0", "r1"])), ("adcs r0, r1", "thumb", ("carry", ["r1", "r0", "flags"], ["r0", "flags"])), ("vmla.f32 s0, s1, s2", "thumb", ("fmla", ["v1", "v2", "v0"], ["v0"])), ("vsqrt.f64 d0, d1", "thumb", ("fsqrt64", ["v2", "v3"], ["v0", "v1"])), ("bls 1f", "thumb", ("branch", ["flags"], [])), ("bic r0, r1", "thumb", ("int", ["r1", "r0"], ["r0"]))):
            with self.subTest(text):
                got = pairing.read(text, arch, arm if arch == "arm64" else thumb)
                self.assertEqual((got["class"], got["uses"], got["defs"]), want)

    def test_what_the_page_gets(self):
        for ident, b in e.boards().items():
            got = emapi.inside({"board": ident})
            json.dumps(got)
            self.assertEqual(got["pairs"] is not None, b["core"] in ("cortex-a53", "cortex-m33", "cortex-m7"), ident)
            for f in [f["latency"] for f in got["feeds"]] + [f["late"] for f in got["late"]]:
                self.assertTrue(re.match("https?://", f["source"]) and f["kind"] in ("documented", "modelled") and f["note"], ident)

    def test_the_command(self):
        def run(*a):
            return subprocess.run([sys.executable, str(HERE.parent / "cli.py"), "pair", *a], capture_output=True, text=True)
        got = run("pi3", "ldr x0, [x1]", "add x2, x0, x3")
        self.assertIn("They can't start together.", got.stdout)
        self.assertRegex(got.stdout, r"\(documented by GCC\) https://")
        self.assertIn("so no two start together", run("pico").stdout)
        self.assertEqual(run("pi3", "x").returncode, 1)
        self.assertTrue(re.search(r"^int +[#.?] ", run("teensy41").stdout, re.M))

    def test_verdicts(self):
        for predicted, said, more, want in ((2, 2, {}, "hit"), (2, 3, {}, "miss"), (2, 3, {"slower": ["x"]}, "limit"), (2, 1, {"slower": ["x"]}, "miss"), (2, 1, {"faster": ["x"]}, "limit"), (2, 1, {"faster": ["x"], "other_reason": True}, "miss"), (None, 1, {}, None), (2, None, {}, None)):
            self.assertEqual(published.verdict({"predicted": predicted, "published": said, **more}), want, (predicted, said, more))

    def test_what_others_published(self):
        """Every row counts, the misses too. If a change to the model or the data moves a prediction, this names it: leave the prediction as it is, and say in the file's `used` what was corrected from it."""
        for d in published.compared():
            self.assertTrue(d["source"].startswith("http") and d["author"] and d["method"] and d["blind"], d["id"])
            self.assertEqual(sum(d["counts"].values()) + d["without"], len(d["rows"]))
            for r in d["rows"]:
                self.assertTrue(r["verdict"] or r["why"] or r["said"], r)
                now = r["now"] if d["used"] else published.predict(d["core"], "arm64" if d["core"] == "cortex-a53" else "thumb", r["code"])["cycles"]
                if not d["used"]:
                    self.assertEqual(now, r["predicted"], (d["id"], r["code"]))
                elif r["verdict"] == "hit":                             # a correction never spoils what was right
                    self.assertEqual(now, r["published"], (d["id"], r["code"]))
        fixed = next(d for d in published.compared("cortex-m7") if d["used"])["rows"]
        self.assertEqual(sum(r["published"] is not None and r["now"] is not None and abs(r["now"] - r["published"]) > published.NEAR for r in fixed), 9)

    def test_no_time_for_a_program_of_yours(self):
        """The in-order cores are drawn only: no board's chip file asks for programs to be followed through it."""
        for ident in e.boards():
            self.assertNotIn("programs", json.loads((HERE.parents[1] / f"chips/{ident}.json").read_text(encoding="utf-8")), ident)


if __name__ == "__main__":
    unittest.main()
