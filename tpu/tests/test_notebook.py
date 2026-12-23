"""The notebook holds the current code, every cell is valid Python, and it says nothing of what each program is meant to show."""
import ast
import json
import subprocess
import sys
import unittest
from pathlib import Path

TPU = Path(__file__).resolve().parents[1]
PLANTED = TPU.parent / "perf" / "backends" / "tpu" / "planted"
sys.path.insert(0, str(TPU))
import make_notebook  # noqa: E402


class NotebookTest(unittest.TestCase):
    def setUp(self):
        self.book = json.loads((TPU / "colab.ipynb").read_text(encoding="utf-8"))
        self.code = ["".join(c["source"]) for c in self.book["cells"] if c["cell_type"] == "code"]
        self.cases = json.loads((PLANTED / "cases.json").read_text(encoding="utf-8"))

    def test_up_to_date(self):
        self.assertEqual((TPU / "colab.ipynb").read_text(encoding="utf-8"), make_notebook.notebook())

    def test_cells_and_programs_are_python(self):
        space = {}
        for i, text in enumerate(self.code):
            ast.parse(text)
            if i == 1:
                exec(text, space)  # noqa: S102 - only strings and lists
        for name, text in space["PROGRAMS"].items():
            self.assertEqual(text, (PLANTED / name).read_text(encoding="utf-8"))
            names = {n.name for n in ast.parse(text).body if isinstance(n, ast.FunctionDef)}
            self.assertLessEqual({"setup", "step"}, names, name)
        self.assertEqual(len(space["CASES"]), len(self.cases))
        self.assertFalse(any("cause" in c for c in space["CASES"]))

    def test_it_sends_and_installs_nothing(self):
        text = "\n".join(self.code)
        for word in ("requests", "urllib", "socket", "http://", "https://", "!pip", "%pip", "drive.mount", "subprocess"):
            self.assertNotIn(word, text)

    def test_enough_programs_are_held_out(self):
        held = [c for c in self.cases if c["held_out"]]
        self.assertGreaterEqual(len(self.cases), 10)
        self.assertGreaterEqual(len(held), 5)
        self.assertIn("compute", {c["cause"] for c in held})
        self.assertEqual({c["cause"] for c in held}, {c["cause"] for c in self.cases if not c["held_out"]})


if __name__ == "__main__":
    unittest.main()
