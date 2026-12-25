"""Functions that take structs, vectors and spans: called with made-up data, nothing is recorded."""
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2])]
import costs  # noqa: E402
import source  # noqa: E402
from backends import Request  # noqa: E402

IMAGE = """#include <stddef.h>
typedef struct { const float *data; size_t width, height; float gain[4]; struct image *next; } Image;
float total(const Image *im) { float t = 0; for (size_t y = 0; y < im->height; y++) for (size_t x = 0; x < im->width; x++) t += im->data[y * im->width + x] * im->gain[x & 3]; return t; }
float copied(Image im, int k) { float t = 0; for (size_t x = 0; x < im.width; x++) t += im.data[x] * k; return t; }
"""
POINTS = """struct point { float x, y, z; int kind; };
float far(const struct point *p, int n) { float best = 0; for (int i = 0; i < n; i++) { float d = p[i].x * p[i].x + p[i].y * p[i].y; if (d > best && p[i].kind >= 0) best = d; } return best; }
void push(struct point *p, int n, float by) { for (int i = 0; i < n; i++) p[i].z += by; }
"""
NODE = "struct node { struct node *next; int v; };\nint walk(const struct node *n) { int t = 0; while (n) { t += n->v; n = n->next; } return t; }\nint first(struct node *n) { return n->next->v; }\n"
VECTORS = """#include <vector>
#include <cstdint>
struct P { double x, w; };
double sum(const std::vector<double> &v) { double t = 0; for (std::size_t i = 0; i < v.size(); i++) t += v[i]; return t; }
void add(std::vector<int> &out, const std::vector<int32_t> &in) { for (std::size_t i = 0; i < in.size() && i < out.size(); i++) out[i] += in[i]; }
double mean(const std::vector<P> &v) { double t = 0; for (const P &p : v) t += p.x * p.w; return t; }
class Grid { std::vector<float> cells; int side = 3; public: friend float all(const Grid &g); };
float all(const Grid &g) { float t = 0; for (float c : g.cells) t += c; return t * g.side; }
std::vector<float> twice(std::vector<float> v) { std::vector<float> r(v.size()); for (std::size_t i = 0; i < v.size(); i++) r[i] = 2 * v[i]; return r; }
"""
SPAN = "#include <span>\nfloat sum(std::span<const float> v) { float t = 0; for (float x : v) t += x; return t; }\n"
VIRTUAL = "struct A { int n; virtual int f(); };\nint ask(A &a) { return a.f(); }\n"


class MadeUp(unittest.TestCase):
    def call(self, code, function, ext=".c", inputs=None, flags=None):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t).resolve() / f"it{ext}"
            f.write_text(code)
            s = source.subject(Request(path=f, function=function, inputs=inputs or {}, options={"flags": flags} if flags else {}))
            out = Path(t) / "out"
            out.mkdir()
            b = source.build(s, out, costs.chip())
            source.choose_inputs(s, b, inputs or {}, costs.chip())
            self.assertIn("@perf sample", source.run(b, b.run, s.args("time", 0, 2)))
            return s

    def value(self, s, name):
        return next(p.value for p in s.params if p.name == name)

    def test_a_struct_with_an_array_and_its_sizes(self):
        s = self.call(IMAGE, "total")
        w, h = self.value(s, "im.width"), self.value(s, "im.height")
        self.assertGreaterEqual(w * h, 1024)
        self.assertAlmostEqual(self.value(s, "im.data") / (w * h), 1, delta=0.1)     # what it reached, not what was guessed
        self.assertIn("im.next = 0", s.made_up)
        self.assertIn("the contents of im.gain", s.made_up)

    def test_a_struct_by_value_and_given_sizes(self):
        s = self.call(IMAGE, "copied", inputs={"im.width": 5000})
        self.assertAlmostEqual(self.value(s, "im.data") / 5000, 1, delta=0.05)

    def test_an_array_of_structs(self):
        for f in ("far", "push"):
            s = self.call(POINTS, f)
            self.assertEqual(s.params[0].size, 16)
            self.assertAlmostEqual(self.value(s, "p") / self.value(s, "n"), 1, delta=0.05)

    def test_linked_data_is_said_to_be_empty_or_refused(self):
        self.assertIn("n.next = 0", self.call(NODE, "walk").made_up)
        with self.assertRaisesRegex(source.Refused, "outside its data|bad address"):
            self.call(NODE, "first")

    def test_vectors(self):
        for f, name in (("sum", "v"), ("add", "in"), ("mean", "v"), ("twice", "v")):
            with self.subTest(f):
                s = self.call(VECTORS, f, ".cpp")
                self.assertAlmostEqual(self.value(s, name) / self.value(s, name + ".size"), 1, delta=0.1)

    def test_a_class_with_private_members(self):
        s = self.call(VECTORS, "all", ".cpp", flags=["-std=gnu++20"])
        self.assertEqual([p.name for p in s.params], ["g.cells", "g.cells.size", "g.side"])

    def test_a_span(self):
        s = self.call(SPAN, "sum", ".cpp", flags=["-std=gnu++20"])
        self.assertAlmostEqual(self.value(s, "v") / self.value(s, "v.size"), 1, delta=0.05)

    def test_what_has_virtual_functions_is_refused(self):
        with self.assertRaisesRegex(source.Refused, "can't be made up"):
            self.call(VIRTUAL, "ask", ".cpp")


if __name__ == "__main__":
    unittest.main()
