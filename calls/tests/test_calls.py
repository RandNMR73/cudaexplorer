"""Calling any function: `python3 calls/tests/test_calls.py`. Needs Homebrew's LLVM; each case is built and run on this Mac, in the sandbox."""
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "calls"), str(ROOT / "cpu")]
import callplan as c  # noqa: E402

core = c.core
LLVM = (core.LLVM / "clang").exists()


def target(lang="c", small=32 << 10):
    return {"command": core._base("clang", "arm-native", lang)[0], "key": "arm-native", "small": small}


def plan(source, function=None, lang="c", small=32 << 10):
    return c.plan(source, target(lang, small), lang, function)


def left(p, which="target"):
    """What it left on this Mac, as (kind, number)."""
    raw = c.mac(p, c.packed(p, c.sized(p, p["n"])), which)
    real = {b"f": ("<f", 4), b"d": ("<d", 8), b"h": ("<e", 2)}
    return [(k.decode(), struct.unpack(real[k][0], struct.pack("<q", v)[:real[k][1]])[0] if k in real else v) for k, v in struct.iter_unpack("<cq", raw)]


@unittest.skipUnless(LLVM, "no Homebrew LLVM")
class Calls(unittest.TestCase):
    def holds(self, p, **want):
        self.assertTrue(p["checked"], p["says"])
        got = {x["name"]: x["count"] for x in p["buffers"]}
        self.assertEqual(got, want)

    def test_a_static_function_that_returns_a_number(self):
        p = plan("static inline float rms(const float *x, int len) {\n  float t = 0;\n  for (int i = 0; i < len; i++) t += x[i] * x[i];\n  return t / len;\n}\n")
        self.holds(p, x=256)
        self.assertEqual(p["says"], "rms, line 1. Made up: len = 256, x[256]. 1 KB of data.")
        kind, value = left(p)[-1]
        self.assertTrue(kind == "f" and .25 < value < 2.25, "numbers from 0.5 to 1.5")

    def test_lengths_come_from_what_it_touches(self):
        self.holds(plan("void f(int n, const float *a, float *b) { for (int i = 0; i < n; i++) for (int j = 0; j < n; j++) b[i * n + j] = a[j * n + i]; }", small=4096), a=256, b=256)
        self.holds(plan("void f(int n, const float *x, const float *h, float *y) { for (int i = 0; i < n; i++) { float s = 0; for (int k = 0; k < 16; k++) s += x[i + k] * h[k]; y[i] = s; } }"), x=271, h=16, y=256)
        self.holds(plan("void f(const unsigned char *x, unsigned count, unsigned *bins) { while (count--) bins[*x++]++; }"), x=256, bins=64)
        self.holds(plan("#include <string.h>\nvoid f(char *d, const char *s, size_t n) { memcpy(d, s, n / 2); }"), d=256, s=256)
        self.holds(plan("void f(double **m, int rows, int cols) { for (int i = 0; i < rows; i++) for (int j = 0; j < cols; j++) m[i][j] *= 2; }"), **{"m": 16, "m[]": 16})

    def test_what_the_file_says_wins(self):
        p = plan("//@ n = 32\n//@ x = 2*n\n//@ gain = 0.5\nvoid f(int n, float gain, float *x) { for (int i = 0; i < n; i++) x[i] = gain; }")
        self.holds(p, x=64)
        self.assertEqual((p["n"], p["made_up"]), (32, []))
        self.assertEqual([v for k, v in left(p) if k == "f"][:32], [.5] * 32)

    def test_what_a_number_is_for(self):
        """A step is 1, a start is 0, and a number that elements are compared with is no size."""
        for source, want in (("void f(float *x, int n, int stride) { for (int i = 0; i + stride < n; i += 2 * stride) for (int j = 0; j < stride; j++) x[i + j] += x[i + j + stride]; }", {"n": 256, "stride": 1}),
                             ("int f(const int *a, int n, int key) { int lo = 0, hi = n - 1; while (lo <= hi) { int m = (lo + hi) / 2; if (a[m] == key) return m; if (a[m] < key) lo = m + 1; else hi = m - 1; } return -1; }", {"n": 256, "key": 3}),
                             ("int f(const int *a, int lo, int hi) { int t = 0; for (int j = lo; j < hi; j++) t += a[j]; return t; }", {"lo": 0, "hi": 256}),
                             ("int f(const int *p, const int *end_, int n, int most) { int t = 0; while (n--) if (*p++ > most) t++; return t; }", {"n": 256, "most": 3})):
            p = plan(source)
            made = dict(x.split(" = ") for x in p["made_up"] if " = " in x)
            self.assertEqual(made, {k: str(v) for k, v in want.items()}, source)
        p = plan("typedef struct { int w, h, stride; const unsigned char *px; } im; int f(const im *m) { int t = 0; for (int y = 0; y < m->h; y++) for (int x = 0; x < m->w; x++) t += m->px[y * m->stride + x]; return t; }", small=4096)
        self.holds(p, m=1, **{"m.px": p["n"] ** 2})

    def test_structs_lists_trees_and_text(self):
        node = "struct node { int v; struct node *next; };\n"
        p = plan(node + "int total(const struct node *l) { int t = 0, k = 0; for (; l; l = l->next) t += l->v, k++; return k; }")
        self.assertEqual(left(p)[-1], ("i", 256))
        p = plan(node + "struct node *turn(struct node *l) { struct node *p = 0; while (l) { struct node *n = l->next; l->next = p; p = l; l = n; } return p; }")
        self.assertEqual(left(p)[-1], ("p", (1 << 32) + 255), "it returns the last one")
        p = plan("typedef struct t { int k; struct t *left, *right; } t;\nint count(const t *r) { return r ? 1 + count(r->left) + count(r->right) : 0; }")
        self.assertEqual(left(p)[-1], ("i", 256))
        p = plan("unsigned long f(const char *s) { unsigned long n = 0; while (*s++) n++; return n; }")
        self.assertEqual(left(p)[-1], ("i", 255))
        p = plan("typedef struct { float *data; unsigned long len; } vec;\nfloat f(vec a, const vec *b) { float s = 0; for (unsigned long i = 0; i < a.len; i++) s += a.data[i] * b->data[i]; return s; }")
        self.holds(p, **{"a.data": 256, "b": 1, "b.data": 256})
        p = plan("struct s { unsigned a : 3, b : 5; enum { X = 4, Y = 9 } e; union { int i; float f; }; short t[3]; _Bool on; };\nstruct s f(struct s x) { return x; }")
        got = [v for k, v in left(p) if k == "i"]
        self.assertTrue(len(got) == 8 and got[0] < 8 and got[2] in (4, 9) and got[7] in (0, 1), got)

    def test_cpp(self):
        p = plan("namespace dsp { template<int N> struct buf { float v[N]; };\nstatic float sum(const buf<8> &b, float &out) { float s = 0; for (float x : b.v) s += x; out = s; return s; } }", lang="c++")
        got = left(p)
        self.assertEqual(got[-1][1], got[-3][1])
        self.assertEqual(p["symbol"], "_ZN3dsp3sumERKNS_3bufILi8EEERf")

    def test_which_function(self):
        two = "static int sq(int x) { return x * x; }\nint f(int x) { return sq(x) + 1; }\nint main(void) { return f(3); }\n"
        self.assertEqual((plan(two)["function"], plan(two, "sq")["function"]), ("f", "sq"))
        self.assertEqual(left(plan(two))[-1], ("i", 10))
        with self.assertRaises(c.Choose) as got:
            plan("int f(int x) { return x; }\nint g(int x) { return x; }")
        self.assertEqual(got.exception.names, ["f", "g"])
        for source, lang, why in (("template<class T> T f(T x) { return x; }", "c++", "is a template"), ("void f(int *x, int n, int (*g)(int)) { *x = g(n); }", "c", "make up a function"), ("struct a; int f(struct a *x) { return !x; }", "c", "only named in this file"),
                                  ("int x;", "c", "defines no function"), ("struct a { int f(int); }; int a::f(int x) { return x; }", "c++", "belongs to a class")):
            with self.assertRaisesRegex(c.Refused, why):
                plan(source, lang=lang)
        with self.assertRaises(c.Broken) as got:
            plan("int f(int x) {\n  return y;\n}")
        self.assertEqual((got.exception.problems[0]["line"], got.exception.problems[0]["col"]), (2, 10))

    def test_words_around_a_name(self):
        for head in ('__attribute__((section("__TEXT,k"), noinline)) int f(int x)', "int __attribute__((aligned(4))) f(int x)", "static inline int f(int x)", "int\nf(int x)", "int in_ram(f)(int x)"):
            p = plan("#define in_ram(x) __attribute__((noinline)) x\n" + head + " { return x + 1; }")
            self.assertEqual((p["function"], left(p)[-1]), ("f", ("i", 4)), head)
        self.assertEqual(plan("[[nodiscard]] int f(int x) { return x + 1; }", lang="c++")["function"], "f")

    def test_the_numbers_are_the_cpu_explorers(self):
        """The same random numbers as fill() in cpu/harness.h, written out again here."""
        p = plan("//@ n = 20\nvoid f(int n, const float *x, const int *k, float *y, int *z) { for (int i = 0; i < n; i++) y[i] = x[i], z[i] = k[i]; }")
        def rolls(seed):
            s = (seed * 2654435761 + 1) & 0xffffffff
            while True:
                s = (s ^ s << 13) & 0xffffffff
                s ^= s >> 17
                s = (s ^ s << 5) & 0xffffffff
                yield s
        got, a, b = left(p), rolls(1), rolls(2)
        self.assertEqual([v for k, v in got if k == "f"], [.5 + (next(a) >> 9) / (1 << 23) for _ in range(20)])
        self.assertEqual([v for k, v in got if k == "i"], [next(b) & 63 for _ in range(20)])

    def test_code_that_cannot_run_here_is_a_guess(self):
        p = plan("void f(unsigned *x, int n) { while (n--) *(volatile unsigned *)0x40014000 = x[n]; }")
        self.assertFalse(p["checked"])
        self.assertIn("The lengths are a guess: it used the address 0x40014000", p["says"])

    def test_two_results(self):
        p = plan("void f(int n, float *x) { for (int i = 0; i < n; i++) x[i] += 1; }\nvoid reference(int n, float *x) { for (int i = 0; i < n; i++) x[i] += i == 7 ? 2 : 1; }")
        now = c.packed(p, c.sized(p, p["n"]))
        a, b = c.mac(p, now, "target"), c.mac(p, now, "reference")
        got = c.compare(p, a, b)
        self.assertEqual((got["same"], got["buffer"], got["index"]), (False, "x", 7))
        self.assertTrue(c.compare(p, a, a)["same"])


if __name__ == "__main__":
    unittest.main()
