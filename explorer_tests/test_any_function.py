"""Any C or C++ function in the CPU explorer (cpu/anyfn.py over calls/): built, timed, mapped, compared and followed through the compiler, with nothing added to the file."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "cpu"), str(ROOT / "lower")]
import across  # noqa: E402
import anyfn  # noqa: E402
import cli  # noqa: E402
import core  # noqa: E402
import cycles  # noqa: E402
import deep  # noqa: E402
import emulate  # noqa: E402
import memory  # noqa: E402

C = """#include <math.h>
#include <stdint.h>
typedef struct { float x, y; int hits; } Point;
static inline float rms(const float *restrict x, int len) {
  float s = 0;
  for (int i = 0; i < len; i++) s += x[i] * x[i];
  return sqrtf(s / len);
}
int near(Point *p, unsigned count, Point to, float r) {
  int n = 0;
  for (unsigned i = 0; i < count; i++) {
    float dx = p[i].x - to.x, dy = p[i].y - to.y;
    if (dx * dx + dy * dy < r * r) { p[i].hits++; n++; }
  }
  return n;
}
uint32_t crc(uint32_t v) { for (int i = 0; i < 8; i++) v = v & 1 ? v >> 1 ^ 0xedb88320u : v >> 1; return v; }
double both(const float *x, int len) { return rms(x, len) * 2.0; }
"""
CPP = """#include <cstddef>
#include <cstdint>
namespace img {
long sad(const uint8_t *a, const uint8_t *b, size_t w, size_t h, size_t stride) {
  long s = 0;
  for (size_t y = 0; y < h; y++) for (size_t x = 0; x < w; x++) { int d = a[y * stride + x] - b[y * stride + x]; s += d < 0 ? -d : d; }
  return s;
}
}
"""
ELSEWHERE = [t for t in ("neoverse-v2", "sifive-p670", "znver4") if t in core.TARGETS and core.TARGETS[t]["runs"]]


@unittest.skipUnless("arm-native" in core.TARGETS and core.tools()["compilers"].get("clang") and sys.platform == "darwin", "needs this Mac and LLVM")
class AnyFunction(unittest.TestCase):
    def test_a_static_function_is_built_as_it_is_written(self):
        got = core.compile_kernel(C, function="rms")
        self.assertTrue(got["ok"], got["problems"])
        self.assertEqual((got["functions"][0]["name"], got["loops"][0]["function"], got["loops"][0]["lines"]), ("rms", "rms", [6]))
        self.assertIn("Made up: len = 4096", got["plan"]["says"])
        json.dumps(got)

    def test_a_made_up_size_says_what_would_leave_each_cache(self):
        source = "float sum(const float *x, int len) { float s = 0; for (int i = 0; i < len; i++) s += x[i]; return s; }\n"
        p = core.plan(source, "c", "sum", "zen5")
        self.assertEqual(p["n"], 4096)                 # as much as fits a first cache, by the rule `explorer.py why` has
        self.assertIn("write //@ n = 16384 above the function (on the command line also --n 16384). On AMD Zen 5 the data no longer fits the first data cache from n = 12,289, "      # 48 KB of 4 bytes, and one more
                      "the second cache from n = 262,145 and the third cache from n = 8,388,609.", p["says"])
        square = "void add(float *a, const float *b, int n) { for (int i = 0; i < n * n; i++) a[i] += b[i]; }\n"
        self.assertIn("the first data cache from n = 79,", core.plan(square, "c", "add", "zen5")["says"])                                             # 2 x 4 x 79 x 79 is over 48 KB
        self.assertNotIn("To choose the size", core.plan("//@ n = 512\n" + source, "c", "sum", "zen5")["says"])
        self.assertNotIn("To choose the size", core.plan("int three(int a) { return a * 3; }", "c", "three", "zen5")["says"])
        other = core.plan(source, "c", "sum", "x86-v3")["says"]                                                                                        # nobody filled in that chip's caches
        self.assertTrue(other.endswith("--n 16384)."), other)
        import anyfn
        self.assertIn("On Intel Granite Rapids", anyfn.said(p, p["n"], "granite-rapids"))
        self.assertNotIn("Granite", anyfn.said(p, 512, "granite-rapids"))

    def test_a_kernel_is_read_as_before(self):
        source = (ROOT / "cpu/examples/saxpy.c").read_text()
        self.assertNotIn("symbol", core.compile_kernel(source)["plan"])
        self.assertEqual(core.compile_kernel(source)["rows"], core.compile_kernel(source, function="kernel")["rows"])

    def test_which_function(self):
        with self.assertRaises(core.Refused) as no:
            core.plan(C)
        self.assertEqual(no.exception.names, ["rms", "near", "crc", "both"])
        self.assertEqual(anyfn.names(C), ["rms", "near", "crc", "both"])
        self.assertEqual(anyfn.names(CPP), ["sad"])
        self.assertEqual(core.plan(CPP, "c++")["function"], "sad")
        with self.assertRaises(core.Refused):
            core.plan(C, function="nothing_here")

    def test_a_mistake_in_the_file_is_on_its_line(self):
        got = core.compile_kernel("int f(int n) {\n  return m;\n}\n", function="f")
        self.assertEqual((got["ok"], got["problems"][0]["line"]), (False, 2))

    def test_timed_here(self):
        got = core.run(C, "arm-native", function="near")
        self.assertEqual((got["kind"], got["function"], got["scaled"]), ("measured", "near", True))
        self.assertGreater(got["cycles"], 100)
        alone = core.run(C, "arm-native", function="crc")
        self.assertFalse(alone["scaled"])
        self.assertTrue(any("one whole call" in x for x in alone["notes"]))

    def test_x86_leaves_the_same(self):
        if not core.tools()["rosetta"]:
            self.skipTest("needs Rosetta 2")
        for source, lang, name in ((C, "c", "near"), (C, "c", "rms"), (CPP, "c++", "sad")):
            a, b = (core.run(source, t, lang=lang, function=name)["output"] for t in ("arm-native", "x86-v3"))
            self.assertTrue(core.agree(core.plan(source, lang, name), a, b)["same"], name)

    def test_every_sample_starts_from_the_same_data(self):
        # each call adds one to every number; a sample of many calls still begins from the made-up ones, so what a single call leaves is one step on
        source = "void up(int *x, int n) { for (int i = 0; i < n; i++) x[i]++; }\nvoid reference(int *x, int n) { for (int i = 0; i < n; i++) x[i] = x[i] + 1; }\n"
        got = core.run(source, "arm-native", function="up")
        self.assertTrue(got["reference"]["same"])

    def test_a_wrong_answer_is_seen(self):
        source = "int sum(const int *x, int n) { int s = 0; for (int i = 1; i < n; i++) s += x[i]; return s; }\nint reference(const int *x, int n) { int s = 0; for (int i = 0; i < n; i++) s += x[i]; return s; }\n"
        self.assertFalse(core.run(source, "arm-native", function="sum")["reference"]["ok"])

    def test_sizes_to_sweep(self):
        p = core.plan(C, function="near")
        sizes = core._doubling(p)
        self.assertGreaterEqual(sizes[0][1], 4096)
        self.assertTrue(all(b[1] > a[1] for a, b in zip(sizes, sizes[1:])))
        with self.assertRaises(core.Refused):
            core.run(C, "arm-native", function="crc", sweep=True)

    def test_the_memory_map_names_its_buffers(self):
        got = memory.trace(C, function="near")
        n = 4096                                     # made up, the same size that `why` starts from: two reads and twelve bytes for each element
        self.assertEqual([(a["name"], a["reads"], a["bytes"]) for a in got["arrays"]], [("p", 2 * n, 12 * n)])
        self.assertEqual([r["array"] for r in got["rows"]], ["p"] * len(got["rows"]))
        self.assertFalse(any("em_" in x for x in got["notes"]))
        self.assertEqual({a["name"] for a in memory.trace(CPP, lang="c++", warm=True)["arrays"]}, {"a", "b"})

    def test_the_memory_map_follows_a_chain(self):
        got = memory.trace("struct node { struct node *next; int v; };\nint total(struct node *p) { int s = 0; for (; p; p = p->next) s += p->v; return s; }\n", function="total")
        self.assertTrue(got["arrays"])
        self.assertEqual(len({a["name"] for a in got["arrays"]}), len(got["arrays"]))

    def test_cycle_by_cycle_measures_that_function(self):
        built = deep.listing(C, "rms")
        x = deep.loops_of(built)[0]
        got = cycles.look(built, x["start"], x["end"], cycles.OWN)
        check = cycles.compare({"source": C, "function": "rms", "target": "arm-native"}, built, x["start"], x["end"], got)
        self.assertEqual(check["kind"], "measured")
        self.assertGreater(check["turns"], 8)

    def test_a_loop_of_another_function_is_not_its_cost(self):
        self.assertEqual(anyfn.own_loops(core.compile_kernel(C, function="crc")), [])
        self.assertIn("no loop", across.one(C, "zen3", function="crc")["timing"]["why"])

    def test_across_chips(self):
        got = across.table(CPP, ["amd", "neoverse-v2"], lang="c++")
        self.assertEqual(got["function"], "sad")
        self.assertTrue(all("error" not in r and r["timing"].get("cycles") for r in got["rows"]), got["rows"])

    @unittest.skipUnless(ELSEWHERE, "needs QEMU or Bochs")
    def test_right_in_an_emulator(self):
        for target in ELSEWHERE:
            for source, lang, name in ((C, "c", "near"), (C, "c", "both"), (C, "c", "crc"), (CPP, "c++", "sad")):
                with self.subTest(target=target, function=name):
                    got = emulate.run(source, target, lang=lang, function=name)
                    self.assertTrue(got["native"]["ok"], got["native"])
                    self.assertEqual(got["kind"], "simulated")
                    self.assertNotIn("cycles", got)

    @unittest.skipUnless("sifive-p670" in core.TARGETS, "needs LLVM's RISC-V")
    def test_headers_without_an_operating_system(self):
        for lang, names in (("c", ("math.h", "string.h", "stdlib.h", "stdio.h", "assert.h", "stdint.h")), ("c++", ("cstddef", "cstdint", "cmath", "cstring", "algorithm", "array", "vector", "numeric", "span"))):
            source = "".join(f"#include <{x}>\n" for x in names) + "float last(const float *x, int n) { return x[n - 1]; }\n"
            got = core.compile_kernel(source, target="sifive-p670", lang=lang, function="last")
            self.assertTrue(got["ok"], got["problems"])

    def test_the_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.c").write_text(C)
            for argv, want in ((["bench", f"{tmp}/a.c:crc", "--target", "arm-native"], "cycles a call"), (["memory", f"{tmp}/a.c:near"], "p  "), (["cycles", f"{tmp}/a.c:rms"], "rms, the loop at line 6")):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(cli.main(argv), 0)
                self.assertIn(want, out.getvalue())
            self.assertNotIn("an element", out.getvalue())


if __name__ == "__main__":
    unittest.main()
