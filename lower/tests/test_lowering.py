"""The checks on a document of forms: a good one passes and each mistake is found."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lowering  # noqa: E402

FORM = {"tool": "toycc 1", "command": "toycc a.toy", "origin": "emitted", "note": ""}
GOOD = {"format": 1, "target": {"name": "Toy", "detail": ""}, "subject": {"file": "a.toy", "function": "f", "digest": "x"},
        "forms": [{"id": "src", "title": "Source", "kind": "source", "language": "toy", "from": None, "text": "a\nb\n", **FORM},
                  {"id": "ir", "title": "Toy IR", "kind": "ir", "language": "toyir", "from": "src", "text": "1\n2\n3\n", **FORM}],
        "steps": [{"form": "ir", "name": "fold", "changed": True, "before": "1", "after": "2", "seconds": None},
                  {"form": "ir", "name": "vectorize", "changed": False, "before": None, "after": None, "seconds": 0.1}],
        "links": [{"from": "src", "to": "ir", "origin": "emitted", "pairs": [[[1, 1], [1, 3]], [[2, 2], [3, 3]]]}],
        "missing": [{"title": "Micro-operations", "why": "the maker doesn't publish them", "how": ""}]}


class LoweringTest(unittest.TestCase):
    def test_good(self):
        self.assertEqual(lowering.problems(GOOD), [])
        d = copy.deepcopy(GOOD)
        d["missing"][0]["after"] = "src"
        self.assertEqual(lowering.problems(d), [])

    def test_each_mistake_is_found(self):
        for f in (lambda d: d.pop("missing"), lambda d: d["forms"].reverse(), lambda d: d["forms"][1].update(id="src"), lambda d: d["forms"][1].update(kind="magic"),
                  lambda d: d["forms"][1].update(origin="guess"), lambda d: d["forms"][1].update(text=" "), lambda d: d["forms"][1].update({"from": None}),
                  lambda d: d["forms"].clear(), lambda d: d["steps"][0].update(form="x"), lambda d: d["steps"][0].update(after="1"), lambda d: d["steps"][1].update(changed=None),
                  lambda d: d["links"][0].update(to="x"), lambda d: d["links"][0]["pairs"].append([[1, 1], [2, 9]]), lambda d: d["links"][0]["pairs"].append([1, 2]),
                  lambda d: d["missing"][0].update(why=""), lambda d: d["missing"][0].update(after="x")):
            d = copy.deepcopy(GOOD)
            f(d)
            self.assertTrue(lowering.problems(d))

    def test_published_examples_stay_apart(self):
        def add(**k):
            d = copy.deepcopy(GOOD)
            d["forms"] += [{**d["forms"][1], "id": "ttir", "from": None, "origin": "published", "note": "vendor/docs@abc", **k},
                           {**d["forms"][1], "id": "ttnn", "from": "ttir", "origin": "published", "note": "vendor/docs@abc"}]
            return lowering.problems(d)
        self.assertEqual(add(), [])
        self.assertTrue(add(**{"from": "src"}))
        self.assertTrue(add(note=""))

    def test_expanded_source_comes_from_the_source(self):
        d = copy.deepcopy(GOOD)
        d["forms"][1]["kind"] = "expanded"
        self.assertEqual(lowering.problems(d), [])


if __name__ == "__main__":
    unittest.main()
