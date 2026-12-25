"""Functions that need other files of their project. They compile and run small programs, but record nothing."""
import re
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2])]
import costs  # noqa: E402
import project  # noqa: E402
import source  # noqa: E402
from backends import Request  # noqa: E402

MATHS = """#include "maths.h"
const float table[4] = {1, 2, 3, 4};
float weigh(float x) { return x * table[(int)x & 3]; }
"""
SUM = """#include "maths.h"
float sum(const float *x, int n) { float t = 0; for (int i = 0; i < n; i++) t += weigh(x[i]) + table[i & 3]; return t; }
"""
HEAD = "#ifdef __cplusplus\nextern \"C\" {\n#endif\nextern const float table[4]; float weigh(float x); float sum(const float *x, int n);\n#ifdef __cplusplus\n}\n#endif\n"
MAIN = """#include <stdio.h>
#include "maths.h"
static float x[4096];
int main(void) { float t = 0; for (int i = 0; i < 4096; i++) x[i] = i & 7; for (int k = 0; k < 2000; k++) { x[0] = k; t += sum(x, 4096); } printf("%g\\n", t); return 0; }
"""


class Projects(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name).resolve()

    def write(self, **files):
        for name, text in files.items():
            p = self.dir / name.replace("__", "/").replace("_c", ".c").replace("_h", ".h")
            p.parent.mkdir(exist_ok=True)
            p.write_text(text)

    def build(self, file, function=None, inputs=None, **kw):
        s = source.subject(Request(path=self.dir / file, function=function, inputs=inputs or {}), **kw)
        out = self.dir / "out"
        out.mkdir(exist_ok=True)
        return s, source.build(s, out, costs.chip())

    def test_the_files_beside_it_are_linked_when_needed(self):
        self.write(maths_h=HEAD, maths_c=MATHS, sum_c=SUM, other_c="int unrelated(void) { return 1; }\n")
        s, b = self.build("sum.c", "sum")
        self.assertEqual([f.name for f in s.files], ["maths.c"])
        self.assertFalse(s.within)
        source.choose_inputs(s, b, {}, costs.chip())
        self.assertGreater(s.params[1].value, 256)

    def test_the_program_that_calls_it_is_found_in_another_file(self):
        self.write(maths_h=HEAD, maths_c=MATHS, sum_c=SUM, run_c=MAIN)
        s, b = self.build("sum.c", "sum")
        self.assertTrue(s.within)
        self.assertEqual({f.name for f in s.files}, {"run.c", "maths.c"})
        self.assertIn("@perf", source.run(b, b.run))
        self.assertIsNotNone(b.probe)
        self.assertIn("@perf place", source.run(b, b.probe))
        self.assertIsNotNone(b.focus({("maths.c", 3)}))

    def test_given_sizes_or_two_programs_mean_that_none_is_run(self):
        self.write(maths_h=HEAD, maths_c=MATHS, sum_c=SUM, run_c=MAIN)
        self.assertFalse(self.build("sum.c", "sum", {"n": 100})[0].within)
        self.write(again_c=MAIN)
        s, _ = self.build("sum.c", "sum")
        self.assertFalse(s.within)
        self.assertIn("again.c, run.c", s.notes[0])

    def test_a_main_with_a_function_of_the_same_name_is_not_its_program(self):
        self.write(maths_h=HEAD, maths_c=MATHS, sum_c=SUM, run_c="static float sum(int n) { return n; }\nint main(int c, char **v) { return (int)sum(c) - 1; }\n")
        self.assertFalse(self.build("sum.c", "sum")[0].within)

    def test_missing_names_are_said(self):
        self.write(maths_h=HEAD, sum_c=SUM)
        with self.assertRaisesRegex(source.Refused, "nothing in the files beside it defines .*weigh"):
            self.build("sum.c", "sum")

    def test_the_projects_own_flags_and_folders(self):
        self.write(maths_h=HEAD, lib__maths_c="#ifndef SCALE\n#error no SCALE\n#endif\n" + MATHS, src__sum_c=SUM, src__maths_c="float weigh(float x) { return x; }\n")
        inc = f"-I{self.dir}"
        db = [{"file": str(self.dir / "lib/maths.c"), "flags": ["-O1", "-DSCALE=2", inc]}, {"file": str(self.dir / "src/sum.c"), "flags": ["-O1", inc]}]
        fake = types.SimpleNamespace(database=lambda path: (self.dir / "compile_commands.json", db), flags_of=lambda e: (e["flags"], []))
        with mock.patch.dict(sys.modules, flags=fake):
            s = source.subject(Request(path=self.dir / "src/sum.c", function="sum", options={"flags": ["-O1", inc]}))
            (self.dir / "out").mkdir()
            source.build(s, self.dir / "out", costs.chip())
        self.assertEqual(s.files, [self.dir / "lib/maths.c"])       # not the one beside it, which isn't in the build

    def test_cpp_with_a_class_and_a_c_file(self):
        self.write(maths_h=HEAD, maths_c=MATHS, box_cpp="#include \"box.h\"\nint Box::area() const { return w * h; }\nnamespace deep { int twice(int x) { return 2 * x; } }\n",
                   box_h="struct Box { int w, h; int area() const; };\nnamespace deep { int twice(int x); }\n")
        (self.dir / "use.cpp").write_text('#include "box.h"\n#include "maths.h"\nint total(const int *x, int n) { int t = 0; for (int i = 0; i < n; i++) { Box b = {x[i], 2}; t += deep::twice(b.area()) + (int)weigh(x[i]); } return t; }\n')
        s, _ = self.build("use.cpp", "total")
        self.assertEqual({f.name for f in s.files}, {"box.cpp", "maths.c"})


if __name__ == "__main__":
    unittest.main()
