"""Kernels run in rocjitsu: python3 -m unittest amd/tests/test_emulator.py   (under a minute; the runs need `explorer.py amd-setup`)"""
import array
import concurrent.futures
import math
import sys
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "amd"), str(ROOT / "amd/emu")]
import amdcore  # noqa: E402
import amdemu as e  # noqa: E402
import audit  # noqa: E402

READY = not e.missing()
EXAMPLES, PLANTED = ROOT / "amd/examples", ROOT / "perf/backends/amd/planted"


def f32(x):
    """The nearest float, from an exact number."""
    return array.array("f", [float(x)])[0] if not isinstance(x, Fraction) else array.array("f", [x.numerator / x.denominator])[0]


def fma(a, b, c):
    return f32(Fraction(a) * Fraction(b) + Fraction(c))


def floats(b):
    return array.array("f", b)


def run(file, chip="gfx942", **k):
    file = Path(file)
    return e.run(file.read_text(), chip, lang=file.suffix[1:], keep=True, **k)


def after(got, name):
    return next(a["after"] for a in got["args"] if a["name"] == name)


def on_chips(work):
    """Two at a time, so the computer stays usable."""
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        return dict(zip(e.CHIPS, pool.map(work, e.CHIPS)))


class Plan(unittest.TestCase):
    META = {"name": "k", "kernarg_segment_size": 64, "max_flat_workgroup_size": 256, "group_segment_fixed_size": 8, "args": [
        {"name": "x", "value_kind": "global_buffer", "offset": "0", "size": "8", "type_name": "'float*'"}, {"name": "n", "value_kind": "by_value", "offset": "8", "size": "4", "type_name": "uint"},
        {"name": "t", "value_kind": "dynamic_shared_pointer", "offset": "12", "size": "4", "type_name": "int*"}, {"value_kind": "hidden_block_count_x", "offset": "16", "size": "4"},
        {"value_kind": "hidden_group_size_x", "offset": "20", "size": "2"}, {"value_kind": "hidden_remainder_x", "offset": "22", "size": "2"}]}

    def test_arguments(self):
        p = e.plan(self.META, "", {"x": "100", "n": "7", "t": 16, "grid": "130", "group": "64"})
        k = p["kernarg"]
        word = lambda at, n: int.from_bytes(k[at:at + n], "little")  # noqa: E731
        self.assertEqual([a["name"] for a in p["args"]], ["x", "n", "t"])
        self.assertEqual((word(0, 8), word(8, 4), word(12, 4)), (e.FIRST, 7, 16))
        self.assertEqual((word(16, 4), word(20, 2), word(22, 2)), (2, 64, 2))
        self.assertEqual((p["args"][0]["bytes"], p["group_bytes"]), (400, 16 + 64))

    def test_refusals(self):
        for bad, why in (({"y": 1}, "no argument called y"), ({"n": "many"}, "is a number"), ({"n": -1}, "doesn't fit"), ({"x": 0}, "can have 1 to"), ({"x": 1 << 40}, "can have 1 to"),
                         ({"group": 512}, "at most 256"), ({"grid": "0"}, "one to three"), ({"grid": "1x2x3x4"}, "one to three")):
            with self.assertRaisesRegex(e.Refused, why):
                e.plan(self.META, "", bad)

    def test_signature(self):
        self.assertEqual(e.signature("// k(int no)\n__global__ void k(float *__restrict__ y, const float4 *x, float a, unsigned n) {}", "k"),
                         [("float *", "y"), ("float4 *", "x"), ("float", "a"), ("unsigned", "n")])
        self.assertEqual([e.element(t) for t in ("float*", "uint4 *", "unsigned int", "struct s*")], [("f", 1), ("I", 4), ("I", 1), ("B", 1)])


@unittest.skipUnless(READY, "the emulator isn't set up: python3 explorer.py amd-setup")
class Results(unittest.TestCase):
    """What the kernels write, against the same sums done here."""

    def each(self, work):
        for chip, got in on_chips(work).items():
            with self.subTest(chip=chip):
                self.assertTrue(got["ok"], got["problem"])
                self.assertEqual(got["strays"], 0, got["stray"][:2])
                yield got

    def test_saxpy(self):
        n = 1000                                                               # not a whole number of groups or waves
        y, x = floats(e.contents({"bytes": 4 * n, "letter": "f"}, 0)), floats(e.contents({"bytes": 4 * n, "letter": "f"}, 1))
        want = [fma(1.25, b, a) for a, b in zip(y, x)]
        for file in ("saxpy.cl", "saxpy.hip"):
            more = {"n": n} if file.endswith("hip") else {}
            for got in self.each(lambda chip: run(EXAMPLES / file, chip, inputs={"x": n, "y": n, "a": 1.25, "grid": n, **more})):
                self.assertEqual(floats(after(got, "y")).tolist(), want)

    def test_histogram(self):
        keys, bins = array.array("I", e.contents({"bytes": 4 * 65536, "letter": "I"}, 0)), array.array("I", e.contents({"bytes": 1024, "letter": "I"}, 1))
        for k in keys[:4096 * 16]:
            bins[k & 255] += 1
        for got in self.each(lambda chip: run(EXAMPLES / "histogram.cl", chip, inputs={"keys": 65536, "bins": 256, "per_item": 16, "grid": 4096})):
            self.assertEqual(array.array("I", after(got, "bins")), bins)

    def test_matmul(self):
        w = 32
        a, b = (floats(e.contents({"bytes": 4 * w * w, "letter": "f"}, s)) for s in (0, 1))
        want = []
        for r in range(w):
            for c in range(w):
                s = 0.0
                for k in range(w):
                    s = fma(a[r * w + k], b[k * w + c], s)
                want.append(s)
        for got in self.each(lambda chip: run(EXAMPLES / "tiled_matmul.cl", chip, inputs={"A": w * w, "B": w * w, "C": w * w, "width": w, "grid": f"{w}x{w}"})):
            for x, y in zip(floats(after(got, "C")), want):
                self.assertTrue(math.isclose(x, y, rel_tol=1e-5), (x, y))        # the compiler may choose a different order of rounding
            self.assertGreater(got["barriers"], 0)

    def test_the_grid_and_every_kind_of_memory(self):
        """A grid with part groups, a lane's own memory, and pointers to it and to local memory that go through a function."""
        source = """__attribute__((noinline)) uint f(uint *p, uint i) { uint s = 0; for (uint j = 0; j < 64; j++) s += p[(j * 7 + i) & 63]; return s; }
kernel void sizes(global uint *y) { uint i = get_global_id(0) + get_global_id(1) * get_global_size(0); y[i] = i + 1000 * (get_num_groups(0) * 1000 + get_num_groups(1) * 10 + get_local_size(0) % 10); }
kernel void own(global uint *y, global const uint *x) { uint i = get_global_id(0), t[64]; for (uint j = 0; j < 64; j++) t[j] = x[i] + j; y[i] = f(t, i); }
kernel void shared(global uint *y, global const uint *x, local uint *t) { uint i = get_global_id(0), l = get_local_id(0); t[l] = x[i]; barrier(CLK_LOCAL_MEM_FENCE); y[i] = f(t, l); }"""
        word = lambda b: array.array("I", b)  # noqa: E731
        for got in self.each(lambda c: e.run(source, c, kernel="sizes", keep=True, inputs={"grid": "100x7", "group": "32x2", "y": 700})):
            self.assertEqual(word(after(got, "y")).tolist(), [i + 1000 * (4040 + (4 if i % 100 >= 96 else 2)) for i in range(700)])
        for got in self.each(lambda c: e.run(source, c, kernel="own", keep=True, inputs={"grid": 20000})):
            self.assertEqual(word(after(got, "y"))[:20000].tolist(), [(64 * v + 2016) & 0xffffffff for v in word(after(got, "x"))[:20000]])
            self.assertEqual(got["elsewhere"], 0)
        for got in self.each(lambda c: e.run(source, c, kernel="shared", keep=True, inputs={"grid": 4096, "group": 64})):
            x = word(after(got, "x"))
            self.assertEqual(word(after(got, "y"))[:4096].tolist(), [sum(x[i // 64 * 64:i // 64 * 64 + 64]) & 0xffffffff for i in range(4096)])

    def test_the_slow_and_the_fixed_planted_programs_agree(self):
        for name in ("rounds", "lengths", "triangle", "escape"):
            slow, fixed = (run(PLANTED / f"{name}{x}.cl") for x in ("", "_fixed"))
            with self.subTest(name=name):
                self.assertTrue(slow["ok"] and fixed["ok"])
                self.assertNotEqual(slow["instructions"], fixed["instructions"])


@unittest.skipUnless(READY, "the emulator isn't set up: python3 explorer.py amd-setup")
class Counts(unittest.TestCase):
    """Counts whose right value can be worked out on paper."""

    def test_saxpy(self):
        for chip, got in on_chips(lambda c: run(EXAMPLES / "saxpy.cl", c, inputs={"grid": 1024})).items():
            with self.subTest(chip=chip):
                wide = 64 if chip in ("gfx90a", "gfx942", "gfx950") else 32
                self.assertEqual((got["wave_size"], got["waves"], got["lanes_on"]), (wide, 1024 // wide, 1.0))
                rows = [r for r in got["built"]["rows"] if "text" in r]
                self.assertEqual(got["instructions"], len([r for r in rows if r.get("kind") and got["at"].get(got["built"]["rows"].index(r))]) * got["waves"])   # a straight line: each once a wave
                at_line = next(i for i, l in enumerate((EXAMPLES / "saxpy.cl").read_text().splitlines(), 1) if "y[i] =" in l)
                memory = [a for i, a in got["at"].items() if a["space"] == "g" and got["built"]["rows"][i]["line"] == at_line and got["built"]["rows"][i]["kind"] != "smem" and i in got["vector"]]
                self.assertEqual(sorted(a["bytes"] for a in memory), [4096] * 3)
                self.assertEqual(sum(a["bytes"] for a in memory if "w" in a["how"]), 4096)
                self.assertEqual({a["lines"] for a in memory}, {32})                # 4,096 bytes in 128-byte lines

    def test_lanes_and_waves(self):
        half = "kernel void k(global float *y) { uint i = get_global_id(0); float s = i; if (i & 1) for (int n = 0; n < 50; n++) s = s * s + 1.0f; y[i] = s; }"
        got = e.run(half)
        self.assertEqual(min(a["lanes"] / (a["runs"] * got["wave_size"]) for i, a in got["at"].items() if i in got["vector"]), 0.5)      # inside the loop
        self.assertIn("divergence", [s["cause"] for s in e.signs(got)])
        self.assertIn("imbalance", [s["cause"] for s in e.signs(run(PLANTED / "triangle.cl"))])
        self.assertEqual(e.signs(run(PLANTED / "horner.cl")), [])

    def test_mistakes_are_found(self):
        got = run(EXAMPLES / "saxpy.cl", inputs={"x": 1000, "grid": 1024})
        self.assertEqual((got["strays"], got["stray"][0]["near"], got["stray"][0]["offset"], got["stray"][0]["write"]), (24, "x", 4000, False))
        got = e.run("kernel void k(global int *y) { volatile global int *p = y; while (*p != 12345) ; }", limit=20000)
        self.assertIn("stopped after 20,000", got["problem"]["text"])

    def test_twice_the_same(self):
        a, b = (run(PLANTED / "counter.cl") for _ in range(2))
        self.assertEqual((a["at"], [x.get("after") for x in a["args"]]), (b["at"], [x.get("after") for x in b["args"]]))


@unittest.skipUnless(READY, "the emulator isn't set up: python3 explorer.py amd-setup")
class Arithmetic(unittest.TestCase):
    def test_the_same_as_this_computer(self):
        """The saved audit has every chip. This runs one of each family again, with other numbers."""
        for chip in ("gfx942", "gfx1201"):
            got = audit.audit(chip, seed=2)
            self.assertGreater(got["expressions"], 300)
            self.assertEqual(got["wrong"], [])


if __name__ == "__main__":
    unittest.main()
