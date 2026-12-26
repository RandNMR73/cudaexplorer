"""The facts in chips/ about the AMD GPUs, against the shared layout and the compiler: python3 -m unittest amd/tests/test_chips.py"""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "amd")]
import amdcore as a  # noqa: E402

DOCS = {c: json.loads((ROOT / f"chips/{c}.json").read_text(encoding="utf-8")) for c in a.CHIPS}
READY = a.status()["ready"]
# who may be cited: AMD, the open sources of LLVM, Linux and ROCm, and those who measured these chips, who must be named beside the value
OTHERS = r"^https://((old\.)?chipsandcheese\.com/|arxiv\.org/|raw\.githubusercontent\.com/(caps-tum/mt4g/0362943|sarchlab/mgpusim/5dbef9b)|github\.com/sarchlab/mgpusim/pull/)"
SOURCES = OTHERS + r"|^https://([a-z.]+\.amd\.com|gpuopen\.com|raw\.githubusercontent\.com/(llvm/llvm-project/llvmorg-|torvalds/linux/v6|ROCm/rocm-systems/(d116b53|7bd3b0f)))"
# compute units on the silicon, where a cache that two of them share is there even if one of the two is switched off
SILICON = {"gfx942": 320}
NAMES = r"Chips and Cheese|MT4G|MGPUSim|et al|authors|Hot Chips|Pearson"
# each counter's name in the facts, and a wait that lets `n` of its operations stay outstanding
COUNTERS = {"VM_CNT": "s_waitcnt vmcnt({})", "LGKM_CNT": "s_waitcnt lgkmcnt({})", "EXP_CNT": "s_waitcnt expcnt({})"}


def value(chip, name):
    return next(x["value"] for x in DOCS[chip]["facts"] if x["name"].startswith(name))


class Chips(unittest.TestCase):
    def test_layout(self):
        for chip, d in DOCS.items():
            self.assertEqual((d["id"], d["maker"], d["kind"], d["page"]), (chip, "AMD", "gpu", "/amd/"))
            units = {u["id"]: u for u in d["units"]}
            self.assertEqual(len(units), len(d["units"]))
            for u in units.values():
                seen, at = set(), u
                while at["parent"] is not None:
                    self.assertNotIn(at["id"], seen)
                    seen.add(at["id"])
                    at = units[at["parent"]]
                self.assertEqual(at["id"], "chip")
            names = [(x["unit"], x["name"]) for x in d["facts"]]
            self.assertEqual(len(names), len(set(names)), chip)
            for x in d["facts"]:
                self.assertIn(x["unit"], units)
                self.assertIn(x["kind"], ("documented", "modelled", "unknown"))              # nothing here was measured: there is no card
                self.assertRegex(x["source"], SOURCES)
                if x["kind"] == "documented" and re.match(OTHERS, x["source"]):
                    self.assertRegex(x["note"], NAMES, (chip, x["name"]))
                self.assertEqual(x["value"] is None, x["kind"] == "unknown", x["name"])
                if x["value"] is None:
                    self.assertTrue(x["note"], x["name"])

    def test_memory(self):
        """Every level leads to one that is there, every value has a source, and what is said about size, sharing and count agrees."""
        given = {"count", "shared_by", "size", "line", "sector", "ways", "sets", "banks", "write", "allocate", "inclusive", "replacement", "latency", "bandwidth", "misses_in_flight"}
        for chip, d in DOCS.items():
            levels = {x["id"]: x for x in d["memory"]}
            self.assertEqual(len(levels), len(d["memory"]))
            for x in d["memory"]:
                self.assertIn(x["kind"], ("cache", "tlb", "buffer", "scratchpad", "main"))
                self.assertTrue(x["next"] is None or x["next"] in levels)
                values = {k: v for k, v in x.items() if isinstance(v, dict)}
                self.assertLessEqual(set(values), given)
                for k, v in values.items():
                    self.assertIn(v["kind"], ("documented", "modelled", "unknown"))
                    self.assertEqual(v["value"] is None, v["kind"] == "unknown", (chip, x["id"], k))
                    self.assertTrue(v["value"] is not None or v.get("note"), (chip, x["id"], k))
                    self.assertRegex(v["source"], SOURCES)
                    if v["kind"] == "documented" and re.match(OTHERS, v["source"]):
                        self.assertTrue(v.get("by") or "Hot Chips" in v["note"], (chip, x["id"], k))
                get = lambda k: values.get(k, {}).get("value")  # noqa: E731
                if get("count") and get("shared_by"):
                    self.assertIn(get("count") * get("shared_by"), (value(chip, "Compute units"), SILICON.get(chip)), (chip, x["id"]))
                if get("sets"):
                    self.assertEqual(get("sets") * get("ways") * get("line"), get("size") * {"KB": 1 << 10, "MB": 1 << 20}[values["size"]["unit"]], (chip, x["id"]))

    def test_pipeline(self):
        """Nothing in the pipeline is said to be measured, its sources are the known ones, and it agrees with the facts beside it."""
        def values(v):
            yield v
            for o in v.get("others", ()):
                yield from values(o)
        for chip, d in DOCS.items():
            parts = {p["id"]: p for p in d["pipeline"]}
            for p in parts.values():
                for v in [x for k in p if isinstance(p[k], dict) for x in values(p[k])] + p.get("cases", []):
                    self.assertIn(v["kind"], ("documented", "modelled", "unknown"), (chip, p["id"]))
                    self.assertRegex(v["source"], SOURCES, (chip, p["id"]))
                    if v["kind"] == "documented" and re.match(OTHERS, v["source"]):
                        self.assertTrue(v.get("by"), (chip, p["id"]))
            self.assertEqual(parts["wave_slots"]["size"]["value"], value(chip, "Most waves per SIMD"))
            self.assertEqual(parts["valu"]["width"]["value"], value(chip, "Lanes per SIMD" if chip not in ("gfx90a",) else "SIMD width"))

    @unittest.skipUnless(READY, "Homebrew's llvm isn't here")
    def test_registers_against_the_compiler(self):
        """The waves the compiler says fit are the registers there are, over what a wave takes, rounded up to the granule."""
        for chip in DOCS:
            rdna = chip in ("gfx1100", "gfx1201")
            total = value(chip, "VGPRs per lane, wave32" if rdna else "Vector registers per lane")
            step = value(chip, "VGPR allocation granule, wave32" if rdna else "VGPR allocation granule")
            most = value(chip, "Most waves per SIMD")
            for n, waves in a.limits(chip):
                self.assertEqual(waves, min(most, total // (-(-n // step) * step)), (chip, n))

    @unittest.skipUnless(READY, "Homebrew's llvm isn't here")
    def test_wait_counters_against_the_assembler(self):
        for chip in ("gfx90a", "gfx942", "gfx950", "gfx1100"):
            for name, wait in COUNTERS.items():
                most = value(chip, name + " largest count")
                took = [subprocess.run([str(a.core.LLVM / "llvm-mc"), "-triple=amdgcn-amd-amdhsa", f"-mcpu={chip}"], input=wait.format(n) + "\n", capture_output=True, text=True) for n in (most, most + 1)]
                self.assertEqual([t.returncode == 0 for t in took], [True, False], (chip, name, most))

    def test_latencies_against_llvms_table(self):
        got = json.loads((ROOT / "amd/isa/facts.json").read_text())["instructions"]
        for chip, d in DOCS.items():
            rdna = chip in ("gfx1100", "gfx1201")
            for name, op in (("32-bit vector ALU latency", "v_add_f32"), ("32-bit transcendental latency", "v_rcp_f32"), ("FP64 multiply or FMA latency", "v_fma_f64"), ("32-bit integer multiply latency", "v_mul_lo_u32"),
                             ("Scalar memory latency", "s_load_b32" if rdna else "s_load_dword"), ("Vector memory latency", "global_load_b32" if rdna else "global_load_dword"), ("LDS latency", "ds_load_b32" if rdna else "ds_read_b32"), ("Branch latency", "s_branch")):
                x = next(x for x in d["facts"] if x["name"] == name)
                self.assertEqual((x["value"], x["kind"]), (got[op]["chips"][chip]["latency"], "modelled"), (chip, name))
                self.assertEqual(x["unit_of"], "cycles" if rdna else "4-cycle passes")


if __name__ == "__main__":
    unittest.main()
