"""The model backend, through the installed LLVM. Set EMULATE=1 to run the builds in QEMU and Bochs too. Run: python3 -m unittest perf/backends/model/tests/test_model.py"""
import json
import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parents[1]))
import backends  # noqa: E402
import record  # noqa: E402

backend = backends.load("model")
CHIPS = ("sifive-p670", "neoverse-v2", "zen4")          # one for each instruction set there is a model for


@unittest.skipUnless(backend.ready().ok, "needs Homebrew's LLVM")
class Model(unittest.TestCase):
    def why(self, file, chip, function=None, **inputs):
        return backends.why(backends.Request(path=HERE / "planted" / file, function=function, target=chip, inputs=inputs), "model")

    def test_planted_causes_on_every_instruction_set(self):
        for c in json.loads((HERE / "planted/cases.json").read_text()):
            for chip in CHIPS:
                rec = self.why(c["file"], chip, c["function"], run=False)
                self.assertEqual(record.main_cause(rec), c["cause"], f"{c['file']} on {chip}: {rec['answer']}")
                if c.get("fixed"):
                    better = self.why(c["fixed"], chip, c["function"], run=False)["metric"]
                    if better["unit"] == rec["metric"]["unit"]:         # a loop unrolled by hand is counted by the turn, which is no comparison
                        self.assertLess(better["value"], rec["metric"]["value"], f"{c['file']} on {chip}")

    def test_nothing_is_called_measured_or_a_time(self):
        rec = self.why("shade.c", "zen5", run=False)
        kinds = {x["source"] for x in (rec["metric"], rec["limit"], *rec["causes"], *rec["units"], *rec["lines"])}
        self.assertEqual(kinds, {"modelled"})
        self.assertTrue(rec["answer"].startswith("Modelled, not measured"))
        self.assertIn("cycles", rec["metric"]["unit"])
        self.assertEqual(rec["energy"]["kind"], "unknown")

    def test_a_borrowed_table_is_said(self):
        borrowed = [t["id"] for t in backend.targets() if "own" not in t["name"]]
        self.assertTrue(borrowed)
        self.assertTrue(any("another chip's" in c for c in self.why("shade.c", borrowed[0], run=False)["caveats"]))

    def test_refusals(self):
        for ask, said in (({"chip": None}, "Say which processor"), ({"chip": "z80"}, "no model for z80"), ({"chip": "zen4", "n": -1}, "--set n"), ({"chip": "zen4", "size": 3}, "--set n")):
            chip = ask.pop("chip")
            with self.assertRaisesRegex(ValueError, said):
                self.why("shade.c", chip, **ask)

    @unittest.skipUnless(os.environ.get("EMULATE"), "starts an emulator: EMULATE=1")
    def test_the_emulator_counts(self):
        for chip in CHIPS:
            rec = self.why("shade.c", chip, n=1024)
            self.assertTrue(any("instructions in the whole call" in c and "with the right result" in c for c in rec["caveats"]), (chip, rec["caveats"]))


if __name__ == "__main__":
    unittest.main()
