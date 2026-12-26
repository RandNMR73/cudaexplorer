"""The checker finds each mistake it should:  python3 -m unittest core/tests/test_check.py"""
import copy
import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]


def mod(name):
    full = f"pipe_{name}"
    if full not in sys.modules:
        spec = importlib.util.spec_from_file_location(full, HERE / f"{name}.py")
        sys.modules[full] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules[full])
    return sys.modules[full]


chips, check = mod("chips"), mod("check")
DOC = {"kind": "documented", "source": "a manual"}
GOOD = {"id": "toy", "name": "Toy", "cores": [{"id": "a", "name": "Core"}], "work": [{"id": "int", "core": "a", "name": "Add", "latency": {"value": 1, **DOC}}],
        "curves": [{"part": "q", "name": "c", "x": "n", "y": "cycles", "points": [[1, 2]], "kind": "measured", "source": "s"}],
        "pipeline": [{"id": "w", "core": "a", "stage": "front", "name": "Decode", "kind_of": "width", "about": "Reads.", "width": {"value": 4, **DOC}, "next": ["q"]},
                     {"id": "q", "core": "a", "stage": "back", "name": "Queue", "kind_of": "queue", "about": "Holds.", "takes": ["int"], "held": ["renamed", "issued"],
                      "size": {"value": 8, "kind": "measured", "source": "x", "when": "today", "on": "Toy", "spread": [7, 9], "curve": "c", "others": [{"value": 9, "by": "Somebody", **DOC}]}}]}


class Check(unittest.TestCase):
    def said(self, change):
        x = copy.deepcopy(GOOD)
        change(x)
        return " ".join(check.problems(chips.put_together([x])))

    def test_fine(self):
        self.assertEqual(self.said(lambda x: None), "")

    def test_each_mistake(self):
        q = lambda x: x["pipeline"][1]  # noqa: E731
        for change, words in ((lambda x: q(x).update(stage="side"), "stage"), (lambda x: q(x).update(kind_of="box"), "kind_of"), (lambda x: q(x).update(core="b"), "isn't in cores"),
                              (lambda x: x["pipeline"][0].update(next=["z"]), "isn't a part"), (lambda x: q(x).update(held=["issued", "renamed"]), "held is"), (lambda x: q(x).update(takes=["mul"]), "work doesn't have"),
                              (lambda x: q(x).update(size=8), "needs a kind"), (lambda x: q(x)["size"].pop("on"), "needs on and when"), (lambda x: q(x)["size"].pop("spread"), "spread"),
                              (lambda x: q(x)["size"].update(curve="d"), "no curve"), (lambda x: q(x)["size"]["others"][0].pop("source"), "no source"), (lambda x: q(x).update(size={"value": None, "kind": "unknown", "source": "x"}), "says why"),
                              (lambda x: q(x).update(order="out"), "order is"), (lambda x: q(x).update(colour=1), "isn't in the format"), (lambda x: x["curves"][0].update(part="z"), "isn't in the pipeline"), (lambda x: x["pipeline"].append(dict(q(x))), "two parts are called q")):
            with self.subTest(words):
                self.assertIn(words, self.said(change))

    def test_every_chip_here(self):
        for c in chips.every():
            self.assertEqual(check.problems(chips.load(c["id"])), [])


class Doc(unittest.TestCase):
    def test_the_table_in_the_docs_has_the_files_sizes(self):
        """The sizes a reader sees in docs/CORE.md are those of core/chips/apple_m3.json, for both kinds of core."""
        root = Path(__file__).resolve().parents[2]
        parts = {p["id"]: p for p in json.loads((root / "core/chips/apple_m3.json").read_text())["pipeline"]}
        table = {c[1].strip(): c[2:4] for line in (root / "docs/CORE.md").read_text().splitlines() if len(c := line.split("|")) == 5}
        rows = {"Retire queue": "rob", "Renames in flight": "names", "Integer registers free": "int", "Vector registers free": "fp", "Flag registers free": "flags", "Branches in flight": "branches",
                "Load queue": "loads", "Store queue": "stores", "Integer scheduler": "wait_int", "Load and store scheduler": "wait_mem", "Vector scheduler": "wait_fp"}
        for name, part in rows.items():
            for core, cell in zip("pe", table[name]):
                size = parts[f"{core}_{part}"]["size"]["value"]
                self.assertEqual(re.search(r"\d+", cell).group(), str(size), f"{name}, {core}")


if __name__ == "__main__":
    unittest.main()
