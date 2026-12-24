"""The emulator's addresses through the shared cache simulator: python3 -m unittest amd/tests/test_caches.py   (needs `explorer.py amd-setup`)"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "amd")]
import amdapi  # noqa: E402
import amdcache as c  # noqa: E402
import amdcore  # noqa: E402
import amdemu  # noqa: E402
import amdtrace as t  # noqa: E402

READY = not amdemu.missing()
ADD = """__attribute__((reqd_work_group_size(256, 1, 1)))
kernel void k(global const float *restrict x, global float *restrict y) { uint i = get_global_id(0); y[i] = x[i] + 1; }"""
AGAIN = """__attribute__((reqd_work_group_size(64, 1, 1)))
kernel void k(global const volatile float *restrict x, global float *restrict y, uint step) {
  uint i = get_global_id(0); float s = 0;
  for (int turn = 0; turn < 4; turn++) for (int j = 0; j < 8; j++) s += x[i % 32 + j * step];
  y[i] = s;
}"""
MEET = """__attribute__((reqd_work_group_size(256, 1, 1)))
kernel void k(global uint *x, global uint *y) {
  uint i = get_global_id(0); x[i] = i; barrier(CLK_GLOBAL_MEM_FENCE); y[i] = x[i ^ 128]; atomic_inc(&y[0]);
}"""


def run(source, chip="gfx942", **inputs):
    return t.simulated(amdemu.run(source, chip, inputs=inputs, trace=(t.STEPS, t.ADDRESSES)))


def level(doc, use):
    return next(x for x in doc["levels"] if x["id"] == doc["enter"][use])


@unittest.skipUnless(READY, "the emulator isn't set up: python3 explorer.py amd-setup")
class Caches(unittest.TestCase):
    def test_lanes_become_lines(self):
        """The merged requests cover the bytes the lanes touched, no more and no less, and none crosses a line."""
        for f in ("histogram.cl", "tiled_matmul.cl"):
            tr = run((ROOT / "amd/examples" / f).read_text())
            asked, count, cut, local = c.requests(tr, 128)
            self.assertFalse(cut)
            self.assertEqual(count, sum(len(p) for w in asked for p in w))
            for w, parts in enumerate(asked):
                got, want = set(), set()
                for _, at, size, _, row in (r for p in parts for r in p):
                    self.assertEqual(at // 128, (at + size - 1) // 128)
                    got.update((row, b) for b in range(at, at + size))
                for n, moves in tr.moves[w].items():
                    for space, _, each, _, to in moves:
                        if space != "l":
                            want.update((tr.steps[w][n], b) for a in to for b in range(a, a + each))
                self.assertEqual(want, got)
            self.assertTrue(local)

    def test_counts_add_up(self):
        for chip in amdemu.CHIPS:
            for f in ("histogram.cl", "tiled_matmul.cl"):
                doc = c.document(run((ROOT / "amd/examples" / f).read_text(), chip))
                self.assertEqual(doc["source"], "modelled")
                if level(doc, "scalar")["simulated"]:        # on RDNA 4 its line isn't known, so its requests go on to the next level
                    self.assertEqual(doc["requests"], level(doc, "vector")["accesses"] + level(doc, "scalar")["accesses"] + self.atomics(doc))
                for x in doc["levels"]:
                    self.assertEqual(x["accesses"], x["hits"] + x["misses"] + x["passed"], x["id"])
                    self.assertEqual(x["misses"], sum(x["reasons"].values()))
                    for parts in (x["lines"], x["instructions"], x["buffers"]):
                        if x["accesses"] and parts:
                            self.assertEqual(x["accesses"], sum(p["accesses"] for p in parts), x["id"])
                    if x["least"] is not None:
                        self.assertTrue(x["least"] <= x["hit_rate"] <= x["most"])

    def atomics(self, doc):
        ops = [r for r in level(doc, "atomic")["instructions"] if "atomic" in r["op"]]
        return sum(r["accesses"] for r in ops)

    def test_worked_by_hand(self):
        """1,024 floats fill 32 lines of 128 bytes. Each wave of 64 lanes asks for 2 of them, and nobody asks twice."""
        tr = run(ADD, x=1024, y=1024, grid=1024)
        asked, _, _, _ = c.requests(tr, 128)
        self.assertEqual([sum(k == "vector" and how == "r" for p in w for k, _, _, how, _ in p) for w in asked], [2] * 16)
        x = next(b for b in level(c.document(tr), "vector")["buffers"] if b["name"] == "x")
        self.assertEqual((x["accesses"], x["hits"], x["reasons"]["first"]), (32, 0, 32))

    def test_badly_placed(self):
        """Eight lines read four times fit easily. A set's width apart they meet in one set and throw each other out, unless the set has room for eight."""
        v1 = next(x for x in c.chip("gfx942")["memory"] if x["id"] == "vl1")
        s = c.model().shape(v1)
        far = s["sets"] * s["line"] // 4
        for step, crowd in ((32, False), (far, not s["guessed"] and s["ways"] < 8)):
            x = level(c.document(run(AGAIN, x=far * 8, y=64, step=step, grid=64)), "vector")
            b = next(b for b in x["buffers"] if b["name"] == "x")
            self.assertEqual(b["accesses"], 32)
            self.assertEqual(b["reasons"]["first"], 8)
            self.assertEqual(b["reasons"]["conflict"], 24 if crowd else 0)
            self.assertEqual(b["hits"], 0 if crowd else 24)

    def test_orders_keep_the_requests_and_the_barriers(self):
        tr = run(MEET, x=1024, y=1024, grid=1024)
        asked, count, _, _ = c.requests(tr, 128)
        want = sorted((k, a, n, h, r) for w in asked for p in w for k, a, n, h, r in p)
        late = {tuple(r) for w in asked for r in w[1]}
        for order in c.ORDERS:
            got = list(c.flow(tr, asked, order, 4, 2 if order == "packed" else 1, 2))
            self.assertEqual(sorted((u[0], a, n, h, r) for _, u, a, n, h, r in got), want)
            self.assertEqual([g[0] for g in got], list(range(count)))
            seen = {}                                    # the buffer x is written before the barrier and read after it
            for _, (kind, cu), at, n, how, row in got:
                if kind == "vector" and (kind, at, n, how, row) not in late and how == "w":
                    seen[at] = True
                elif kind == "vector" and how == "r":
                    self.assertTrue(seen.get(at), order)

    def test_the_page_and_other_orders(self):
        body = {"source": ADD, "chip": "gfx942", "lang": "cl", "inputs": {"x": "1024", "y": "1024", "grid": "1024"}}
        for order in c.ORDERS:
            got = amdapi.API["cache"]({**body, "order": order})
            json.dumps(got)
            self.assertEqual([o["id"] for o in got["orders"] if o["shown"]], [order])
            self.assertTrue(got["left_out"])
        for bad in ("up", 3, None):
            with self.assertRaises(amdcore.Refused):
                amdapi.API["cache"]({**body, "order": bad})


if __name__ == "__main__":
    unittest.main()
