"""RISC-V in the atlas. The bits are checked against two things that aren't this code: LLVM's assembler, and Tenstorrent's documentation (tt/isa).

    python3 -m unittest cpu/isa/tests/test_riscv.py
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "isa"))
import engine  # noqa: E402


def fixed(parts):
    """(which bits must be so, what they are), from a form's fields."""
    m = v = 0
    for x in parts:
        if "fixed" in x:
            for b in range(x["width"]):
                m |= 1 << x["low"] + b
            v |= x["fixed"] << x["low"]
    return m, v


class RiscV(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = engine.one("riscv64")
        cls.forms = {i: f for i, (_, f) in cls.s.place.items()}

    def test_bits_agree_with_the_vendors_documentation(self):
        tt = json.loads((ROOT / "tt/isa/riscv.isa.json").read_text())
        mine, seen = {f["text"].split()[0]: f for f in self.forms.values()}, 0
        for x in tt["instructions"]:
            f = mine.get(x["id"])
            if not f or x["id"] in ("rev8", "zext.h"):                  # these two have other bits on a 32-bit core
                continue
            (m, v), (n, w) = fixed(f["parts"][0]["fields"]), fixed([y for y in x["forms"][0]["fields"] if "low" in y])
            self.assertEqual(v & n, w & m, x["id"])
            seen += 1
        self.assertGreater(seen, 60)

    def test_every_example_reads_back(self):
        """All 1,311 lines through LLVM's assembler at once: the bytes must be the ones kept here."""
        fs = [f for i, f in self.forms.items() if i not in ("EBREAK", "UNIMP")]          # the assembler always takes the two-byte ones
        r = self.s.mc(["-triple=riscv64", f"-mattr={self.s.attr}", "-M", "no-aliases", "-show-encoding"], "\n".join(f["text"] for f in fs))
        got = [x.split("[")[1].split("]")[0].replace("0x", "").replace(",", "") for x in r.stdout.splitlines() if "encoding: [" in x]
        self.assertEqual(len(got), len(fs), r.stderr[:300])
        self.assertEqual([(f["id"], f["code"]) for f, g in zip(fs, got) if f["code"] != g], [])

    def test_scattered_immediates(self):
        for line, want in {"beq a0, a1, -16": "-16", "jal ra, 2048": "2048", "lw a0, -4(s0)": "-4", "c.addi16sp sp, -32": "-32", "c.lwsp a0, 20(sp)": "20", "c.j -6": "-6", "sd a0, 40(a1)": "40", "vadd.vi v1, v2, -5": "-5"}.items():
            f = next(x for x in self.s.write(line)["parts"][0]["fields"] if x["name"] == "imm")
            self.assertEqual(f.get("means") or str(f["value"]), want, line)

    def test_lines_and_bytes(self):
        got = self.s.write("vfmacc.vv v1, v2, v3, v0.t")
        self.assertEqual((got["id"], got["form"]), ("vfmacc", "VFMACC_VV"))
        self.assertEqual({x["name"]: x.get("means") for x in got["parts"][0]["fields"] if x["name"] in ("vd", "vs1", "vs2", "vm")}, {"vd": "v1", "vs1": "v2", "vs2": "v3", "vm": "only the elements v0 picks"})
        self.assertEqual(self.s.read("0505" + "33000000")["rest"], "33000000")                       # two bytes, then the rest
        self.assertEqual(engine.look("0x00c58533", "riscv64")["text"], "add a0, a1, a2")             # as objdump writes a word
        self.assertEqual(engine.change("riscv64", "3385c500", field="rd", value=5)["text"], "add t0, a1, a2")
        with self.assertRaises(engine.Refused):
            self.s.write("add a0, a1")

    def test_vector_times_say_their_grouping(self):
        t = [x for x in self.forms["VADD_VV"]["times"] if x["chips"] == ["sifive-x280"] and x["what"] == "every"]
        self.assertEqual([(x["value"], x.get("when", "")[:6]) for x in t], [(2, ""), (16, "LMUL 8")])
        self.assertTrue(all(x["source"] == "modelled" for f in self.forms.values() for x in f["times"]))

    def test_what_a_chip_lacks(self):
        self.assertIn("veyron-v1", self.forms["VADD_VV"]["absent"])
        self.assertIn("sifive-p670", self.forms["CZERO_EQZ"]["absent"])

    def test_search(self):
        hit = lambda q: [x["id"] for x in engine.find(q, "riscv64")["hits"]]  # noqa: E731
        self.assertIn("andn", hit("needs zbb"))
        self.assertIn("vaadd", hit("reads vxrm"))


if __name__ == "__main__":
    unittest.main()
