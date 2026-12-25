"""The shared parts: the record's checks, and that a new kind of hardware needs nothing but its own folder."""
import copy
import importlib
import io
import json
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import backends  # noqa: E402
import check  # noqa: E402
import cli  # noqa: E402
import record  # noqa: E402

GOOD = {"format": 1, "backend": "toy", "target": {"name": "Toy", "detail": ""}, "subject": {"file": "a.toy", "function": "f", "digest": "x"},
        "workload": {"inputs": {}, "generated": True},
        "metric": {"name": "cycles", "unit": "cycles", "value": 2, "low": 1, "high": 3, "samples": 5, "source": "simulated"}, "limit": None,
        "causes": [{"id": "dependency", "share": 0.97, "source": "simulated", "evidence": "a chain", "detail": "toy stall"}], "unexplained": 0.03,
        "units": [{"id": "chip", "kind": "chip", "parent": None, "busy": 1, "share": 1, "causes": [], "source": "simulated"},
                  {"id": "core 0", "kind": "core", "parent": "chip", "busy": 0.5, "share": 1, "causes": [], "source": "simulated"}],
        "moves": [{"from": "chip", "to": "core 0", "bytes": 64, "busy": None, "limit": None, "source": "simulated"}],
        "spans": [{"unit": "core 0", "name": "f", "start": 0, "end": 1, "cause": "transfer", "source": "simulated"}], "lines": [], "advice": [], "caveats": [], "answer": "It waits for itself."}
TOY = '''from backends import Ready
TITLE, SUFFIXES = "Toy", (".toy",)
COST = ""
def ready(): return Ready(True, cost=COST)
def targets(): return [{"id": "t", "name": "Toy", "source": "simulated"}]
DEPTHS = [{"depth": 3, "names": "toy", "state": "simulated", "can": "all", "cannot": "its time", "do": "ask", "next": "build one",
           "proof": ["perf/tests/test_shared.py::NewHardwareTest.test_a_folder_is_all_it_takes"]}]
def why(request):
    import json
    return json.loads(%r)
''' % json.dumps(GOOD)


class RecordTest(unittest.TestCase):
    def test_good(self):
        self.assertEqual(record.problems(GOOD), [])
        self.assertEqual(record.main_cause(GOOD), "dependency")
        self.assertIsNone(record.main_cause({**GOOD, "unexplained": 0.99}))

    def test_each_mistake_is_found(self):
        def bad(f):
            r = copy.deepcopy(GOOD)
            f(r)
            return record.problems(r)
        for f in (lambda r: r.pop("units"), lambda r: r.update(unexplained=0.3), lambda r: r.update(answer=" "), lambda r: r.update(backend="A b"),
                  lambda r: r["causes"][0].update(source="guess"), lambda r: r["causes"][0].update(id="magic"), lambda r: r["causes"][0].update(evidence=""),
                  lambda r: r["causes"][0].update(share=float("nan")), lambda r: r["metric"].update(low=9), lambda r: r["units"].reverse(),
                  lambda r: r["units"][1].update(id="chip"), lambda r: r["units"][0].update(busy=1.5),
                  lambda r: r["moves"][0].update(to="moon"), lambda r: r["spans"][0].update(end=-1), lambda r: r["spans"][0].update(cause="magic")):
            self.assertTrue(bad(f))

    def test_operations(self):
        op = {"name": "GET", "unit": None, "with": "api.test:443", "cause": "network", "count": 200, "failed": 3, "bytes": 9000, "file": "/x/app.py", "line": 12,
              "seconds": {"total": 14.0, "median": 0.05, "p99": 0.4, "longest": 2.5}, "blocking": 0.62, "source": "measured"}
        few = {**op, "name": "read", "cause": "storage", "failed": 0, "count": 1, "blocking": None, "with": None, "seconds": {"total": 1e-5, "median": None, "p99": None, "longest": 1e-5}}
        self.assertEqual(record.problems({**GOOD, "operations": [op, few]}), [])
        for bad in ({"cause": "slow"}, {"failed": 201}, {"count": 0}, {"blocking": 1.2}, {"unit": "nobody"}, {"source": "guessed"},
                    {"seconds": {**op["seconds"], "median": 3.0}}, {"seconds": {"total": 1}}):
            self.assertTrue(record.problems({**GOOD, "operations": [{**op, **bad}]}), bad)
        said = "\n".join(cli.operation_lines([few, op]))
        self.assertLess(said.index("GET api.test:443"), said.index("read"))        # the one that held the run up comes first
        for part in ("62%", "200 (3 failed)", "50 ms", "2.5 s", "app.py:12", "10 us"):
            self.assertIn(part, said)

    def test_stages(self):
        base = {"causes": [{"id": "memory", "share": 0.5}], "limit": None, "bytes": 64, "saves": {"low": 0.1, "high": 0.2, "source": "modelled"}, "source": "simulated"}
        stages = [{"name": "attention", "parent": None, "share": 0.7, **base}, {"name": "load", "parent": "attention", "share": 0.6, **base},
                  {"name": "norm", "parent": None, "share": 0.2, **base, "saves": None}]
        self.assertEqual(record.problems({**GOOD, "stages": stages}), [])
        self.assertEqual(record.problems({**GOOD, "stages": []}), [])
        for f in (lambda s: s[2].update(share=0.4), lambda s: s[1].update(parent="mlp"), lambda s: s[1].update(name="attention"), lambda s: s[0].pop("saves"),
                  lambda s: s[0]["saves"].update(low=0.3), lambda s: s[0]["saves"].pop("source"), lambda s: s[0].update(limit={"value": 1})):
            wrong = copy.deepcopy(stages)
            f(wrong)
            self.assertTrue(record.problems({**GOOD, "stages": wrong}))
        self.assertTrue(record.problems({**GOOD, "stages": {}}))
        said = "\n".join(cli.stage_lines(stages))
        self.assertIn("10% to 20%", said)
        self.assertIn("load (in attention)", said)
        self.assertIn("not known", said)


class NewHardwareTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        was = backends.HERE
        backends.HERE = self.dir
        self.addCleanup(setattr, backends, "HERE", was)
        self.addCleanup(lambda: [sys.modules.pop(k) for k in list(sys.modules) if k.startswith("perf_backend_")])

    def test_a_folder_is_all_it_takes(self):
        d = check.new("toy")
        self.assertTrue(check.missing("toy"))
        self.assertEqual(backends.for_file("a.toy"), [])
        sys.modules.pop("perf_backend_toy")
        (d / "backend.py").write_text(TOY)
        self.assertEqual(backends.for_file("a.toy"), ["toy"])
        self.assertEqual(backends.why(backends.Request(Path("a.toy"))), GOOD)
        rows = []
        for i in range(10):
            (d / "planted" / f"{i}.toy").touch()
            rows.append({"file": f"{i}.toy", "cause": "dependency" if i else "compute", "fixed": "1.toy", "held_out": i < 5})
        (d / "planted" / "cases.json").write_text(json.dumps(rows))
        self.assertEqual(check.missing("toy"), [])
        got = check.grade("toy", say=lambda *_: None)["checks"]
        self.assertFalse(got["right main cause"]["ok"])      # it calls the healthy one sick
        self.assertFalse(got["proof"]["ok"])
        self.assertTrue(got["time explained"]["ok"])

    def test_other_programs_with_their_own_answers(self):
        (check.new("toy") / "backend.py").write_text(TOY + "\n\ndef prove(slow, fixed, case):\n    assert slow.parent == fixed.parent and slow.is_file()\n    return {'ratio': 0.5, 'low': 0.4, 'high': 0.6}\n")
        far = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, far)
        for f in ("a.toy", "b.toy"):
            (far / f).touch()
        file, saved = far / "answers.json", far / "saved.json"
        file.write_text(json.dumps([{"file": "a.toy", "cause": "dependency", "fixed": "b.toy"}, {"file": "b.toy", "cause": "compute"}]))
        with unittest.mock.patch("sys.stdout", io.StringIO()) as said:
            self.assertEqual(check.main(["toy", "--grade", "--answers", str(file), "--save", str(saved)]), 1)
        self.assertIn("1 of 2", said.getvalue())            # both count, though neither says it is held out
        self.assertIn("0.500 of the cost", said.getvalue())
        self.assertEqual([r["got"] for r in json.loads(saved.read_text())["rows"]], ["dependency", "dependency"])
        for rows, wrong in (([{"file": "a.toy", "cause": "magic", "fixed": "b.toy"}], "not a cause"), ([{"file": "c.toy", "cause": "compute"}], "no file c.toy"),
                            ([{"file": "a.toy", "cause": "sync"}], "no fixed version"), ([], "not empty")):
            file.write_text(json.dumps(rows))
            with self.assertRaisesRegex(SystemExit, wrong):
                check.grade("toy", say=lambda *_: None, answered=file)

    def test_it_asks_before_spending(self):
        (check.new("toy") / "backend.py").write_text(TOY.replace('COST = ""', 'COST = "a dollar"'))
        with self.assertRaises(PermissionError):
            backends.why(backends.Request(Path("a.toy")))
        self.assertTrue(backends.why(backends.Request(Path("a.toy"), may_spend=True)))

    def test_a_grade_that_costs_money_needs_a_person(self):
        d = check.new("toy")
        (d / "backend.py").write_text(TOY.replace('COST = ""', 'COST = "a dollar"'))
        (d / "planted" / "cases.json").write_text(json.dumps([{"file": "a.toy", "cause": "dependency", "held_out": True}]))
        with unittest.mock.patch("sys.stdin", None), unittest.mock.patch("sys.stderr", io.StringIO()) as said:
            self.assertEqual(check.main(["toy", "--grade"]), 2)
        self.assertIn("a dollar", said.getvalue())
        self.assertIn("PermissionError", check.grade("toy", say=lambda *_: None)["rows"][0]["error"])
        self.assertIsNone(check.grade("toy", say=lambda *_: None, may_spend=True)["rows"][0]["error"])

    def test_what_loads_late_is_checked_too(self):
        d = check.new("toy")
        for style in ("import toy_work as w", "from . import toy_work as w"):
            head = f"import sys; sys.path.insert(0, {str(d)!r})\n"
            (d / "backend.py").write_text(head + TOY + f"\n\ndef later():\n    {style}\n    return w.go()\n")
            for text, said in (("def go():\n    return 1\n", None), ("", "backend.py uses toy_work.go, which doesn't exist"), ("def go(:\n", "toy_work.py doesn't load: SyntaxError"),
                               ("import json\n\n\ndef go():\n    return json.no_such_thing\n", None)):
                (d / "toy_work.py").write_text(text)
                self.addCleanup(lambda: sys.path.remove(str(d)) if str(d) in sys.path else None)
                for k in [k for k in sys.modules if k.startswith("perf_backend_") or k == "toy_work"]:
                    del sys.modules[k]
                importlib.invalidate_caches()
                shutil.rmtree(d / "__pycache__", ignore_errors=True)
                got = check.unusable(backends.load("toy"))
                self.assertTrue(any(said in x for x in got) if said else not got, (style, text, got))

    def test_a_broken_one_stops_nobody(self):
        (check.new("toy") / "backend.py").write_text(TOY)
        (check.new("broken") / "backend.py").write_text("import nothing_like_this")
        self.assertEqual(backends.for_file("a.toy"), ["toy"])
        self.assertIn("doesn't load", check.missing("broken")[0])

    def test_a_bad_record_is_refused(self):
        (check.new("toy") / "backend.py").write_text(TOY.replace('"unexplained": 0.03', '"unexplained": 0.5'))
        with self.assertRaisesRegex(ValueError, "add up"):
            backends.why(backends.Request(Path("a.toy")))


class NothingNamesHardwareTest(unittest.TestCase):
    def test_the_shared_code_knows_no_backend(self):
        here = Path(backends.__file__).resolve().parents[1]
        for f in ("backends/__init__.py", "check.py", "record.py"):
            text = (here / f).read_text().lower()
            for n in backends.names() + ["cuda", "nvidia", "tenstorrent", "arm64"]:
                self.assertNotRegex(text, rf"\b{n}\b", f)


if __name__ == "__main__":
    unittest.main()
