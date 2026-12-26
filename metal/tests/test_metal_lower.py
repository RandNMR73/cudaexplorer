"""The forms of a tiny kernel, on a Mac with Xcode: python3 metal/tests/test_metal_lower.py"""
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "lower"), str(HERE.parents[1])]
import lowering  # noqa: E402
from metal import lower  # noqa: E402

TINY = """#include <metal_stdlib>
using namespace metal;
kernel void twice(device float *y [[buffer(0)]], uint i [[thread_position_in_grid]]) {
    float a = y[i];
    y[i] = a * 2.0f + 1.0f;
}
"""


def usable():
    got = lower.ready()
    return got if isinstance(got, bool) else getattr(got, "ok", got[0] if isinstance(got, tuple) else bool(got))


class Forms(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not usable():
            raise unittest.SkipTest("Xcode's Metal tools aren't here")
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "tiny.metal"
            f.write_text(TINY)
            cls.d = lower.lower(f, None, {})
        cls.forms = {f["id"]: f for f in cls.d["forms"]}

    def test_it_is_a_good_document(self):
        self.assertEqual(lowering.problems(self.d), [])

    def test_the_multiplication_comes_from_line_5(self):
        air = next(f for i, f in self.forms.items() if i.startswith("air"))
        rows = air["text"].splitlines()
        at = [n for n, x in enumerate(rows, 1) if " fmul " in x and " = " in x]
        self.assertTrue(at)
        pairs = [p for k in self.d["links"] if k["to"] == air["id"] for p in k["pairs"]]
        self.assertTrue(any(a <= 5 <= b and any(c <= n <= d for n in at) for (a, b), (c, d) in pairs))

    def test_what_apple_does_not_show_is_said(self):
        self.assertTrue(self.d["missing"])

    def test_no_private_path_is_shown(self):
        for f in self.d["forms"]:
            if f["id"] != "ast":
                self.assertNotIn("/var/folders", f["text"])


if __name__ == "__main__":
    unittest.main()
