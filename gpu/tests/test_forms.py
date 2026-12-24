"""Forms of an NVIDIA kernel, from saved files. Needs no GPU, Modal or network. Run: python3 -m unittest gpu/tests/test_forms.py"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "gpu"))
import forms  # noqa: E402

BUNDLE = ROOT / "studio/kernelscope/demos/starting/triton_dsl/sm_120a/bundle"
GAIN = ROOT / "perf/backends/cuda/planted/gain.cu"


def linked(doc, form, words):
    """The source lines that lines holding `words` in a form were linked to."""
    text = {f["id"]: f["text"].splitlines() for f in doc["forms"]}[form]
    link = next(k for k in doc["links"] if k["to"] == form)
    return {a[0] for a, (c, d) in link["pairs"] for i in range(c, d + 1) if words in text[i - 1]}


class Triton(unittest.TestCase):
    def test_every_stage_is_its_own_form_and_links_come_from_its_own_places(self):
        doc = forms.from_folder(BUNDLE)
        self.assertEqual([f["id"] for f in doc["forms"]], ["source", "triton0", "ttir", "ttgir", "llir", "ptx"])
        self.assertEqual({k["origin"] for k in doc["links"]}, {"emitted"})
        for form, words in (("ttgir", "arith.mulf"), ("llir", "fmul float")):      # `return a + b * 2.0`, inlined into line 17
            self.assertEqual(linked(doc, form, words), {7}, form)
        self.assertIn("SASS", [m["title"] for m in doc["missing"]])


class Places(unittest.TestCase):
    def test_sass_inlined_code_belongs_to_the_line_that_called_it(self):
        text = ('\t//## File "/x/a.cu", line 3\n        /*0000*/  MOV R1, c[0x0][0x28] ;\n\t//## File "/h/m.h", line 90 inlined at "/x/a.cu", line 5\n'
                '\t//## File "/x/a.cu", line 5\n        /*0010*/  FADD R2, R2, R3 ;\n        /*0020*/  EXIT ;\n\t//## File "/h/m.h", line 9\n        /*0030*/  NOP ;\n')
        self.assertEqual(forms.lines_sass(text, "a.cu"), {2: 3, 5: 5, 6: 5})

    def test_ptx_line_zero_and_other_files_are_linked_to_nothing(self):
        text = '.file 1 "/x/a.cu"\n.file 2 "/h/m.h"\n\t.loc 1 4 2\n\tadd.f32 %f1, %f2, %f3;\n\t.loc 1 0 0\n\tret;\n\t.loc 2 7 1\n\tret;\n\t.loc 2 7 1, function_name $L, inlined_at 1 6 3\n\tret;\n'
        self.assertEqual(forms.lines_ptx(text, "a.cu"), {4: 4, 10: 6})

    def test_directives_and_places_without_a_file_are_linked_to_nothing(self):
        text = '# 5 "a.cu"\nint x;\n#endif\nint y;\n# 1\nint z;\n# 2 "b.h"\nint w;\n'
        self.assertEqual(forms.lines_expanded(text, "a.cu"), {2: 5, 4: 7})

    def test_runs_of_lines_from_one_place_are_one_link(self):
        self.assertEqual(forms.pairs({4: 2, 5: 2, 7: 2, 8: 3}), [[[2, 2], [4, 5]], [[2, 2], [7, 7]], [[3, 3], [8, 8]]])


class Nvcc(unittest.TestCase):
    def test_a_kept_folder_says_what_is_not_there(self):
        with tempfile.TemporaryDirectory() as t:
            for name, text in (("a.cu", "__global__ void f(int* y) {\n y[0] = 1; }\n"), ("a.cudafe1.cpp", '# 1 "a.cu"\nint x;\n'),
                               ("a.ptx", '.file 1 "/w/a.cu"\n\t.loc 1 2 1\n\tst.global.u32 [%rd1], 1;\n')):
                (Path(t) / name).write_text(text)
            doc = forms.from_folder(t)
        self.assertEqual({f["id"] for f in doc["forms"]}, {"source", "host_split", "ptx"})
        titles = [m["title"] for m in doc["missing"]]
        for want in ("SASS", "NVVM IR from nvcc", "What ptxas does between PTX and SASS"):
            self.assertIn(want, titles)


@unittest.skipUnless(forms.clang(), "no Clang that writes code for NVIDIA cards")
class Clang(unittest.TestCase):
    def test_the_whole_route(self):
        doc = forms.from_clang(GAIN)
        self.assertEqual([f["id"] for f in doc["forms"]], ["source", "expanded", "tree", "llvm0", "llvm", "mir", "ptx"])
        self.assertEqual({f["origin"] for f in doc["forms"][1:]} | {k["origin"] for k in doc["links"]}, {"rebuilt"})
        self.assertEqual(linked(doc, "llvm", "fmul fast double"), {6})
        for form in ("llvm", "mir"):
            steps = [s for s in doc["steps"] if s["form"] == form]
            changed = [s for s in steps if s["changed"]]
            self.assertTrue(changed and len(changed) < len(steps))
            for a, b in zip(changed, changed[1:]):
                self.assertEqual(a["after"], b["before"])

    def test_code_clang_cannot_build_goes_in_missing(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "a.cu"
            f.write_text("__global__ void f(float* y) { y[0] = not_a_function(y[0]); }\n")
            doc = forms.from_clang(f)
        self.assertTrue(any("not_a_function" in m["why"] for m in doc["missing"]))


if __name__ == "__main__":
    unittest.main()
