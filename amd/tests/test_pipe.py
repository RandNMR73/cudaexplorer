"""Issue slots, units and dual instructions: python3 -m unittest amd/tests/test_pipe.py"""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "amd")]
import amdapi  # noqa: E402
import amdcore as a  # noqa: E402
import amdemu  # noqa: E402
import amdpipe as p  # noqa: E402

READY = a.status()["ready"]
EXAMPLES = {f.stem: f.read_text() for f in (ROOT / "amd/examples").glob("*.cl")}


def row(text):
    op = text.split(" ")[0]
    return {"text": text.replace(" ", "\t", 1), "op": op, "kind": a.kind(op), "line": 1}


def tried(*texts, chip="gfx1100"):
    return p.pairs([row(t) for t in texts], chip)


class Classes(unittest.TestCase):
    def test_by_name(self):
        for op, want in {"v_add_f32_e32": "math", "v_fma_f64": "math64", "v_rcp_f64_e32": "long", "v_rcp_f32_e32": "long", "v_mul_lo_u32": "mul", "v_mfma_f32_4x4x1f32": "matrix", "s_add_u32": "int", "s_load_dwordx4": "load", "global_load_dword": "memory",
                         "global_atomic_add": "memory", "scratch_store_dword": "memory", "ds_read_b32": "local", "ds_add_u32": "local", "s_cbranch_scc1": "branch", "s_endpgm": "branch", "s_sendmsg": "message", "s_barrier": "sync", "s_waitcnt": "wait",
                         "s_delay_alu": "wait", "s_nop": "nop", "v_dual_mov_b32": "dual", "v_dot4_i32_i8": "math", "v_readlane_b32": "math"}.items():
            self.assertEqual(p.classes(op), [want], op)
        self.assertEqual(p.classes("flat_load_dword"), ["memory", "local"])

    def test_every_known_instruction_has_a_place(self):
        """Every instruction LLVM has for the five chips gets a slot that the chip's file describes, and its way through is made of parts that lead to one another."""
        facts = json.loads((ROOT / "amd/isa/facts.json").read_text())["instructions"]
        for c in a.CHIPS:
            doc = p.chip(c)
            parts, work = {x["id"]: x for x in doc["pipeline"]}, {w["id"] for w in doc["work"]}
            for op in facts:
                for k in p.classes(op):
                    if k in ("dual", "export") and k not in work:
                        continue
                    self.assertIn(k, work, (c, op))
                    if op.startswith(("exp", "v_dual")) and p.slot(c, k) not in parts:
                        continue
                    self.assertIn(p.slot(c, k), parts, (c, op))
                    way = p.route(c, k, parts)
                    for x, y in zip(way, way[1:]):
                        if y != "done":
                            self.assertIn(y, parts[x]["next"], (c, op, x))


@unittest.skipUnless(READY, "Homebrew's llvm isn't here")
class Pairs(unittest.TestCase):
    def test_each_rule(self):
        mul, add = "v_mul_f32_e32 v0, v1, v2", "v_add_f32_e32 "
        for second, kind in (("v3, v2, v5", "could"), ("v2, v2, v5", "banks"), ("v3, v5, v5", "banks"), ("v3, v2, v6", "banks"), ("v3, v0, v5", "needs"), ("v0, v2, v5", "needs")):
            self.assertEqual([x["kind"] for x in tried(mul, add + second)], [kind], second)
        self.assertEqual(tried(mul, "v_xor_b32_e32 v3, v2, v5")[0]["kind"], "kind")
        self.assertEqual(tried("v_mul_f32_e32 v0, 0x1234, v2", "v_add_f32_e32 v3, 0x5678, v5")[0]["kind"], "literal")
        self.assertEqual(tried("v_mov_b32_e32 v3, v5", "v_lshlrev_b32_e32 v0, 2, v2")[0]["kind"], "could")       # only as the second half
        self.assertEqual(tried("v_mov_b32_e32 v0, v5", "v_fmac_f32_e32 v0, v1, v2")[0]["kind"], "needs")          # it adds to v0
        self.assertEqual(tried(mul, "s_delay_alu instid0(VALU_DEP_1)", add + "v3, v2, v5")[0]["kind"], "could")
        self.assertEqual(tried(mul, "s_nop 0", add + "v3, v2, v5"), [])
        self.assertEqual(tried(mul, add + "v3, v2, v5", chip="gfx942"), [])

    def test_against_clang(self):
        """With Clang's own pairing off, the pairs it makes in histogram.cl are found here; with it on, none is left."""
        was, src = a.command, EXAMPLES["histogram"]
        made = p.document(a.compile_kernel(src, "gfx1100"))["dual"]
        self.assertGreater(len(made["made"]), 0)
        self.assertEqual(made["could"], [])
        with mock.patch.object(a, "command", lambda chip, lang, flags=(): [*was(chip, lang, flags), "-mllvm", "-amdgpu-enable-vopd=0"]):
            off = p.document(a.compile_kernel(src, "gfx1100"))["dual"]
        self.assertEqual((off["made"], len(off["could"])), ([], len(made["made"])))

    def test_counts(self):
        for c in a.CHIPS:
            for name, src in EXAMPLES.items():
                built = a.compile_kernel(src, c)
                d = p.document(built)
                json.dumps(d)
                self.assertEqual(len(d["instructions"]), sum(1 for r in built["rows"] if r.get("op")))
                self.assertEqual(sum(s["runs"] for s in d["slots"]), sum(len({p.SHARES.get(s, s) for s in r["slots"]}) for r in d["instructions"]), (c, name))
                self.assertGreaterEqual(d["together"], 1)

    @unittest.skipUnless(not amdemu.missing(), "the emulator isn't set up")
    def test_counted_along_a_run(self):
        """A loop counts as often as it runs, and the counts are the emulator's."""
        body = {"source": EXAMPLES["histogram"], "chip": "gfx942", "lang": "cl", "kernel": "histogram"}
        got, ran = amdapi.API["issue"]({**body, "ran": True}), amdemu.run(EXAMPLES["histogram"], "gfx942")
        self.assertEqual({r["row"]: r["runs"] for r in got["instructions"] if r["runs"]}, {i: x["runs"] for i, x in ran["at"].items()})
        self.assertEqual(got["waves"], ran["waves"] if isinstance(ran["waves"], int) else len(ran["waves"]))
        self.assertEqual(amdapi.API["issue"](body)["waves"], None)


if __name__ == "__main__":
    unittest.main()
