"""The forms a Tenstorrent program takes. The first class needs no setup; the rest need `python3 explorer.py tt-setup`."""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "lower")]
import lower  # noqa: E402
import lowering  # noqa: E402
import ttcore  # noqa: E402

BOTH = """#include "tensix.h"
//@ x: i32[8] = 0 .. 7
//@ out y: i32[8]
void unpack(void) {
    TTI_SEMPOST(2);
    X[0] = 5;
}
void math(void) {
    TTI_SFPNOP();
    Y[0] = X[1] * 3;
    TTI_SFPNOP();
}
void pack(void) {
    TTI_SEMGET(2);
}
"""


def text(doc, id):
    return next(f["text"] for f in doc["forms"] if f["id"] == id).splitlines()


def linked(doc, a, b):
    """{line of a: the lines of b that came from it}"""
    out = {}
    for k in doc["links"]:
        if (k["from"], k["to"]) == (a, b):
            for (lo, hi), (c, d) in k["pairs"]:
                for line in range(lo, hi + 1):
                    out.setdefault(line, set()).update(range(c, d + 1))
    return out


class Published(unittest.TestCase):
    def test_every_saved_document_is_sound_and_says_where_it_came_from(self):
        self.assertEqual(lower.published(), ["cosh", "linear", "matmul", "tiles_add", "unary_chain"])
        for name in lower.published():
            doc = lower.published(name)
            self.assertEqual(lowering.problems(doc), [], name)
            self.assertTrue(doc["missing"], name)
            self.assertRegex(doc["forms"][0]["note"], r"github\.com/tenstorrent/\S+ \(Apache-2\.0\)", name)
            if name != "tiles_add":                      # these pages give no locations, so there is nothing to link by
                self.assertEqual(doc["links"], [], name)
                self.assertTrue(all(f["origin"] == "published" and "Published example, not made here" in f["note"] for f in doc["forms"]), name)

    def test_programs_that_differ_are_not_joined(self):
        self.assertTrue(all("simple_linear" in f["text"] for f in lower.published("linear")["forms"]))
        self.assertFalse(any("simple_linear" in f["text"] for f in lower.published("matmul")["forms"]))

    def test_one_compute_kernel_becomes_three(self):
        doc = lower.published("tiles_add")
        self.assertEqual([(f["id"], f["from"]) for f in doc["forms"]], [("source", None), ("for-unpack", "source"), ("for-math", "source"), ("for-pack", "source")])
        for core, own, others in (("unpack", "llk_unpack_AB(", ("llk_math_eltwise_binary<", "llk_pack<")), ("math", "llk_math_eltwise_binary<", ("llk_unpack_AB(", "llk_pack<")),
                                  ("pack", "llk_pack<", ("llk_unpack_AB(", "llk_math_eltwise_binary<"))):
            body = re.sub(r"\s", "", "\n".join(text(doc, f"for-{core}")))
            self.assertIn(own, body, core)
            for other in others:
                self.assertNotIn(other, body, core)
            self.assertRegex(body, r"TTI?_(OP_)?[A-Z]", core)            # followed down to where instructions are pushed
            source, here = text(doc, "source"), text(doc, f"for-{core}")
            for a, bs in linked(doc, "source", f"for-{core}").items():
                for b in bs:
                    self.assertEqual(source[a - 1].split("//")[0].strip(), here[b - 1].strip(), core) if here[b - 1].strip() else None


@unittest.skipUnless(ttcore.status()["ready"], "python3 explorer.py tt-setup hasn't run")
class Explorer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = {c: lower.kernel(BOTH, c) for c in ttcore.CHIPS}

    def test_every_example_on_both_chips_is_sound(self):
        for f in sorted((HERE / "examples").glob("*.c*")):
            for chip in ttcore.CHIPS:
                doc = lower.kernel(f.read_text(), chip, lang="c++" if f.suffix == ".cpp" else "c")
                self.assertEqual(lowering.problems(doc), [], f"{f.name} {chip}")

    def test_the_forms_make_a_tree_that_branches_by_core(self):
        up = {f["id"]: f["from"] for f in self.docs["bh"]["forms"]}
        self.assertEqual(up, {"source": None, "expanded": "source", "tree": "expanded", "ir": "expanded", "optimized": "ir", "machine": "optimized", "assembly": "machine",
                              "words-unpack": "assembly", "tensix-unpack": "words-unpack", "words-math": "assembly", "tensix-math": "words-math", "words-pack": "assembly", "tensix-pack": "words-pack"})

    def test_links_go_to_the_right_line_in_every_form(self):
        multiply = 1 + BOTH.splitlines().index("    Y[0] = X[1] * 3;")
        nops = [i for i, s in enumerate(BOTH.splitlines(), 1) if "TTI_SFPNOP" in s]
        for chip, doc in self.docs.items():
            for id, expect in (("expanded", r"\* 3"), ("ir", r"mul nsw i32 .*, 3"), ("optimized", r"mul nsw i32 .*, 3"), ("machine", r"MUL|SH1ADD|SLLI|ADD"), ("assembly", r"\b(mul|slli|add)\b"), ("words-math", r"\b(mul|slli|add)\b")):
                got = [text(doc, id)[n - 1] for n in linked(doc, "source", id)[multiply]]
                self.assertTrue(any(re.search(expect, s) for s in got), (chip, id, got))
                self.assertFalse(any("SEMPOST" in s or ".word" in s for s in got), (chip, id, got))
            to = linked(doc, "source", "tensix-math")
            self.assertEqual({k: sorted(v) for k, v in to.items()}, {nops[0]: [1], nops[1]: [2]}, chip)

    def test_each_core_pushes_what_the_listing_says(self):
        for chip in ttcore.CHIPS:
            for source in (BOTH, (HERE / "examples/square.c").read_text()):
                doc, built = lower.kernel(source, chip), ttcore.compile_kernel(source, chip)
                for f in built["functions"]:
                    want = [r["word"] for r in built["rows"][f["start"]:f["end"]] if "word" in r]
                    if want and f["id"] in ttcore.CORES:
                        got = [int(s.split()[1], 16) for s in text(doc, f"tensix-{f['id']}")]
                        self.assertEqual([w for w in got if w in want], want, (chip, f["id"]))

    def test_the_words_are_the_ones_the_simulator_runs(self):
        for chip, doc in self.docs.items():
            with tempfile.TemporaryDirectory(prefix="ttx-") as tmp:
                Path(tmp, "kernel.c").write_text(BOTH)
                Path(tmp, "tensix.h").write_text(ttcore.header(chip))
                code, err = ttcore._clang(tmp, ["-O2", *ttcore._defines(ttcore.plan(BOTH)), "-ffunction-sections", "-fdata-sections", "-c", "kernel.c", "-o", "kernel.o"])
                self.assertEqual(code, 0, err)
                for c in ("unpack", "math", "pack"):
                    ttcore.image(tmp, c, ["kernel.o"], ttcore.CORES[c], ttcore.ROOM[c], True)
                    raw = Path(tmp, f"{c}.bin").read_bytes()
                    ours = [int(m[1] or m[2], 16) for s in text(doc, f"words-{c}") if (m := re.match(r"\s*[0-9a-f]+: (?:([0-9a-f]{8})\s|.*\.word\s+0x([0-9a-f]{8}))", s))]
                    self.assertEqual(ours, [int.from_bytes(raw[i:i + 4], "little") for i in range(0, 4 * len(ours), 4)], (chip, c))
                    self.assertEqual(4 * len(ours), len(raw.rstrip(b"\0")) + -len(raw.rstrip(b"\0")) % 4, (chip, c))

    def test_the_passes_run_from_the_first_form_to_the_last(self):
        for doc in self.docs.values():
            changed = [s for s in doc["steps"] if s["changed"]]
            self.assertGreater(len(doc["steps"]), len(changed))
            for fn in ("unpack", "math", "pack"):
                chain = [s for s in changed if s["form"] == "machine" and s["name"].endswith(f" on {fn}")]
                self.assertGreater(len(chain), 2)
                self.assertTrue(all(a["after"] == b["before"] for a, b in zip(chain, chain[1:])), fn)
                self.assertIn(chain[-1]["after"], "\n".join(text(doc, "machine")))

    def test_a_pass_that_changed_the_code_shows_both_sides(self):
        steps = [s for s in lower.kernel((HERE / "examples/two_cores.c").read_text())["steps"] if s["changed"] and s["name"].startswith("LoopRotatePass")]
        self.assertTrue(steps)
        for s in steps:                                 # turning the loop over moves its test to the bottom
            self.assertRegex(s["before"], r"^define ")
            self.assertGreater(s["before"].count("br "), 0)
            self.assertNotEqual(s["before"], s["after"])

    def test_every_pass_that_changed_something_shows_before_and_after(self):
        for f in ("two_cores", "square"):
            for s in lower.kernel((HERE / f"examples/{f}.c").read_text())["steps"]:
                if s["changed"]:
                    self.assertTrue(s["before"] and s["after"], s["name"])

    def test_what_a_file_cannot_hold_is_named(self):
        titles = lambda s: [m["title"] for m in lower.kernel(s)["missing"]]
        self.assertNotIn("Instructions built while running", titles(BOTH))
        self.assertIn("Instructions built while running", titles((HERE / "examples/square.c").read_text()))      # its helpers use TT_

    def test_cpp_and_mistakes(self):
        doc = lower.kernel(BOTH, "bh", lang="c++")
        self.assertEqual(lowering.problems(doc), [])
        self.assertIn("tensix-pack", [f["id"] for f in doc["forms"]])
        with self.assertRaisesRegex(ttcore.Refused, "undeclared"):
            lower.kernel(BOTH.replace("X[0] = 5", "nothing = 5"))
        with self.assertRaisesRegex(ttcore.Refused, "isn't allowed"):
            lower.kernel(BOTH, flags="-fplugin=x")

    def test_the_command(self):
        out = subprocess.run([sys.executable, str(HERE / "lower.py"), str(HERE / "examples/two_cores.c"), "--chip", "wh"], capture_output=True, text=True)
        self.assertEqual(lowering.problems(json.loads(out.stdout)), [], out.stderr)
        out = subprocess.run([sys.executable, str(HERE / "lower.py"), "--published", "nothing"], capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout), (1, ""))
        self.assertIn("cosh, linear, matmul, tiles_add, unary_chain", out.stderr)


class Shared(unittest.TestCase):
    """The same forms through `explorer.py lower`, which finds tt/lower.py by looking."""

    def test_c_goes_here_only_when_named(self):
        import providers
        self.assertEqual(providers.choose("a.c", "tt"), "tt")
        self.assertNotEqual(providers.choose("a.c"), "tt")
        with self.assertRaises(providers.Refused):
            providers.choose("a.py", "tt")

    def test_a_metal_kernel_is_told_from_a_bare_one(self):
        seen = []
        keep = lower.compute, lower.kernel
        self.addCleanup(lambda: (setattr(lower, "compute", keep[0]), setattr(lower, "kernel", keep[1])))
        lower.compute = lambda text, chip, file: seen.append(("metal", chip))
        lower.kernel = lambda text, chip, flags, lang, file: seen.append((lang, chip, flags))
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in (("a.cpp", "void kernel_main() {}"), ("b.cpp", "void math() {}"), ("c.c", "void math() {}")):
                Path(tmp, name).write_text(text)
                lower.lower(Path(tmp, name), "wh", {})
            self.assertEqual(seen, [("metal", "wh"), ("c++", "wh", "-O2"), ("c", "wh", "-O2")])
            with self.assertRaisesRegex(lower.Refused, "no flags"):
                lower.lower(Path(tmp, "a.cpp"), "wh", {"flags": "-O3"})


if __name__ == "__main__":
    unittest.main()
