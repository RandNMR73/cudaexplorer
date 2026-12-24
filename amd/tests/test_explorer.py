"""The AMD GPU explorer: python3 -m unittest amd/tests/test_explorer.py   (under a minute; needs Homebrew's llvm, no card)"""
import concurrent.futures
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "amd"), str(ROOT / "lower")]
import amdcore as a  # noqa: E402
import amdlower  # noqa: E402
import isa  # noqa: E402
import lowering  # noqa: E402

EXAMPLES = sorted(p for p in (ROOT / "amd/examples").iterdir() if p.suffix in (".cl", ".hip"))
READY = a.status()["ready"]


def build(file, chip, **k):
    return a.compile_kernel(Path(file).read_text(), chip, lang=Path(file).suffix[1:], **k)


@unittest.skipUnless(READY, "Homebrew's llvm isn't here")
class Compile(unittest.TestCase):
    def test_every_example_on_every_chip(self):
        jobs = [(f, c) for f in EXAMPLES for c in a.CHIPS]
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            for (f, chip), got in zip(jobs, pool.map(lambda j: build(*j), jobs)):
                with self.subTest(file=f.name, chip=chip):
                    self.assertTrue(got["ok"] and got["kernels"], got["problems"])
                    self.assertEqual(got["missing"], [])
                    code, height = [r for r in got["rows"] if "text" in r], len(f.read_text().splitlines())
                    self.assertTrue(all("bytes" in r for r in code))               # the object has the same instructions as the listing
                    self.assertTrue(all(r["line"] is None or 1 <= r["line"] <= height for r in code))
                    self.assertGreater(sum(r["line"] is not None for r in code), len(code) / 2)
                    for r in code:                                                  # every instruction is one the atlas knows, of the same kind
                        known = isa.look(chip, a.base(r["op"]))
                        self.assertTrue(known, f"{chip} {r['op']}")
                        self.assertEqual(known["kind"], r["kind"])

    def test_registers_decide_how_many_waves_fit(self):
        k = build(ROOT / "amd/examples/many_registers.cl", "gfx942")["kernels"][0]
        self.assertGreater(k["vgprs"], 96)
        self.assertEqual((k["waves"], k["most"]), (4, 8))                            # 512 registers a lane on a SIMD, given out in eights
        self.assertIn("With 96 or fewer, 5 waves fit", k["limited_by"])
        for chip in ("gfx90a", "gfx942"):
            for regs, waves in a.limits(chip):
                self.assertEqual(waves, min(8, 512 // regs), (chip, regs))

    def test_a_wait_names_what_it_waits_for(self):
        got = build(ROOT / "amd/examples/saxpy.cl", "gfx942")
        rows = got["rows"]
        last = [r for r in rows if r.get("waits")][-1]
        self.assertEqual([rows[i]["op"] for i in last["waits"]], ["global_load_dword"] * 2)
        self.assertEqual({rows[i]["line"] for i in last["waits"]}, {5})
        split = build(ROOT / "amd/examples/saxpy.cl", "gfx1201")["rows"]
        self.assertTrue(any(r["op"] == "s_wait_loadcnt" and r["waits"] for r in split if "text" in r))

    def test_problems_are_said_with_their_line(self):
        got = a.compile_kernel("kernel void k(global float *y) {\n  y[0] = nothing;\n}")
        self.assertFalse(got["ok"])
        self.assertEqual(got["problems"][0]["line"], 2)
        got = a.compile_kernel("float far(float);\nkernel void k(global float *y) { y[0] = far(y[1]); }")
        self.assertEqual(len(got["missing"]), 1)                                     # a call nothing defines is said, not hidden
        self.assertIn("can't tell", got["kernels"][0]["limited_by"])
        for bad in ({"chip": "gfx1"}, {"lang": "cuda"}, {"flags": "-O3 -fplugin=x"}, {"flags": "-o /tmp/x"}):
            with self.assertRaises(a.Refused):
                a.compile_kernel("kernel void k(void) {}", **bad)


@unittest.skipUnless(READY, "Homebrew's llvm isn't here")
class Lower(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        jobs = {"cl": ("tiled_matmul.cl", "gfx942"), "hip": ("saxpy.hip", "gfx1201")}
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            cls.docs = dict(zip(jobs, pool.map(lambda j: amdlower.document((ROOT / "amd/examples" / j[0]).read_text(), j[1], lang=j[0].rsplit(".")[-1], file=j[0]), jobs.values())))

    def test_every_form_is_there_whole(self):
        for name, d in self.docs.items():
            self.assertEqual(lowering.problems(d), [], name)
            self.assertEqual([f["id"] for f in d["forms"]], ["source", "preprocessed", "ast", "llvm", "llvm-opt", "llvm-codegen", "mir", "mir-scheduled", "mir-registers", "mir-final", "asm", "bytes", "descriptor"])
            self.assertTrue(all(m["why"] for m in d["missing"]))
            for f in d["forms"]:
                self.assertNotIn(str(ROOT), f["text"], f["id"])                     # nobody's own folders in a document
                if f["language"] == "llvm-ir":
                    self.assertLessEqual(set(re.findall(r"!\d+", f["text"])), set(re.findall(r"^(!\d+) = ", f["text"], re.M)))

    def test_passes_that_changed_something_show_it(self):
        for d in self.docs.values():
            changed = [s for s in d["steps"] if s["changed"]]
            self.assertGreater(len(changed), 20)
            self.assertGreater(len(d["steps"]), 150)
            for s in changed:
                self.assertNotEqual(s["before"], s["after"], s["name"])
            self.assertFalse(any("Slot index" in s["name"] for s in changed))        # it only numbers the lines of the printout

    def test_links_go_to_the_right_text(self):
        d = self.docs["cl"]
        source, forms = d["forms"][0]["text"].splitlines(), {f["id"]: f["text"].splitlines() for f in d["forms"]}
        at = next(i for i, x in enumerate(source, 1) if "barrier(" in x)
        for form, word in (("llvm", "barrier"), ("mir-final", "S_BARRIER"), ("asm", "s_barrier")):
            pairs = next(x["pairs"] for x in d["links"] if x["to"] == form)
            self.assertTrue(any(word in " ".join(forms[form][p[1][0] - 1:p[1][1]]) for p in pairs if p[0][0] == at), form)


class Atlas(unittest.TestCase):
    def test_known_instructions(self):
        f = isa.facts()
        for chip, x in f["alias"].items():
            for old, new in x.items():
                self.assertIn(chip, f["instructions"][new]["chips"], old)
        self.assertEqual(isa.look("gfx1201", "s_add_u32")["name"], "s_add_co_u32")       # AMD renamed it in RDNA 4
        self.assertIsNone(isa.look("gfx1100", "v_mfma_f32_4x4x1f32"))                    # matrix units are CDNA's
        self.assertTrue(isa.look("gfx950", "v_mfma_f32_4x4x1f32") or isa.look("gfx950", "v_mfma_f32_4x4x1_f32"))
        self.assertEqual([x for x in isa.look("gfx942", "v_add_f32")["forms"] if x[0] == "e32"][0][2], "00000002")      # VOP2, opcode 1: MI300 ISA guide

    @unittest.skipUnless(READY, "Homebrew's llvm isn't here")
    def test_every_example_assembles_to_its_bytes(self):
        """Also with a newer LLVM than the one that made the file."""
        import isa.build as build
        for chip in a.CHIPS:
            rows = [(n + (f"_{form}" if form else ""), args, code) for n, x in isa.facts()["instructions"].items() if chip in x["chips"] for form, args, code in x["chips"][chip]["forms"]]
            got = {(op, "".join(b[2:] for b in enc.split(","))) for op, _, enc in build.READ.findall(build.mc(chip, "\n".join(f"{op} {args}" for op, args, _ in rows) + "\n", "-show-encoding").stdout)}
            self.assertEqual([r for r in rows if (r[0], r[2]) not in got], [], chip)


class Provider(unittest.TestCase):
    def test_what_the_shared_command_needs(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("amd_lower_provider", ROOT / "amd/lower.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(set(mod.targets(".cl")), set(a.CHIPS))
        self.assertEqual(mod.ready()[0], READY)


if __name__ == "__main__":
    unittest.main()
