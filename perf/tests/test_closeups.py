"""The closer views, with toy ones in a temporary folder: python3 perf/tests/test_closeups.py"""
import io
import json
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import closeups  # noqa: E402
import mcp  # noqa: E402

VIEW = '''import json, sys
a = sys.argv[1:]
if "--json" in a:
    print(json.dumps({"args": a, "rows": [{"n": i, "text": "x" * 50} for i in range(500)], "one": {"big": ["y" * 99] * 200}}))
elif "bad" in " ".join(a):
    sys.exit("no such thing, name another")
else:
    print("\\n".join([" ".join(a)] + [f"line {i}" for i in range(200)]))
'''
VIEWS = {"for": ["toy"], "views": [
    {"id": "loop", "about": "One loop.", "source": "modelled, with a toy", "run": ["view.py", "loop"], "takes": {"file": ""}, "function": ":", "suffixes": [".toy"], "causes": ["compute", "memory"],
     "options": {"line": {"type": "integer", "about": "the loop at this line"}, "warm": {"type": "boolean", "about": "again"}, "how": {"type": "string", "about": "the way", "values": ["a", "b"]}}},
    {"id": "run", "about": "One run.", "source": "recorded", "run": ["view.py", "run"], "text": ["--text"], "takes": {"name": "", "record": "--answer"}, "causes": ["memory"]}]}


class Closeups(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for d in ("toy", "perf/backends/toy"):
            (self.root / d).mkdir(parents=True)
        (self.root / "view.py").write_text(VIEW)
        (self.root / "toy/closeups.json").write_text(json.dumps(VIEWS))
        self.file = self.root / "sum.toy"
        self.file.write_text("one\ntwo\n")
        p = mock.patch.object(closeups, "ROOT", self.root)
        p.start()
        self.addCleanup(closeups.views.cache_clear)
        self.addCleanup(p.stop)
        closeups.views.cache_clear()

    def ask(self, **args):
        return mcp.Server(io.StringIO(), io.StringIO()).do_close_up(args)

    def test_text_in_pages(self):
        got = self.ask(view="toy/loop", file=str(self.file), function="f", options={"line": 7, "warm": True, "how": "b"})
        self.assertEqual(got["text"].split("\n")[0], f"loop {self.file}:f --line=7 --warm --how=b")
        self.assertEqual((got["source"], got["total_lines"], got["next_offset"]), ("modelled, with a toy", 201, 80))
        self.assertEqual(self.ask(view="toy/loop", file=str(self.file), offset=200)["text"], "line 199")
        self.assertIn("run --answer=20260101-000000-abcd --text", self.ask(view="toy/run", record="20260101-000000-abcd")["text"])

    def test_the_data_behind_it(self):
        a = {"view": "toy/loop", "file": str(self.file)}
        self.assertIn("500 items", self.ask(**a, part="")["outline"]["rows"])
        got = self.ask(**a, part="rows", offset=490, limit=5)
        self.assertEqual((len(got["items"]), got["items"][0]["n"], got["next_offset"]), (5, 490, 495))
        self.assertLess(len(json.dumps(self.ask(**a, part="rows", limit=400))), closeups.ROOM + 500)
        self.assertEqual(self.ask(**a, part="rows/3/n")["value"], 3)
        with self.assertRaisesRegex(mcp.cli.Refused, "a list of 500"):
            self.ask(**a, part="rows/900")

    def test_only_what_is_listed_gets_through(self):
        f = str(self.file)
        for args, said in (({"view": "toy/nope"}, "There is no view"), ({"view": "toy/loop"}, "takes file"), ({"view": "toy/loop", "file": "sum.toy"}, "absolute"),
                           ({"view": "toy/loop", "file": str(self.root / "view.py")}, "takes .toy"), ({"view": "toy/loop", "file": f, "options": {"take": True}}, "no option take"),
                           ({"view": "toy/loop", "file": f, "options": {"line": "7"}}, "an integer"), ({"view": "toy/loop", "file": f, "options": {"line": True}}, "an integer"),
                           ({"view": "toy/loop", "file": f, "options": {"how": "c"}}, "one of a, b"), ({"view": "toy/loop", "file": f, "function": "--x y"}, "must be a name"),
                           ({"view": "toy/run", "name": "--text"}, "an id or a name"), ({"view": "toy/run", "name": "a", "record": "b"}, "one of them"),
                           ({"view": "toy/run", "name": "bad"}, "no such thing, name another")):
            with self.subTest(args), self.assertRaisesRegex(mcp.cli.Refused, said):
                self.ask(**args)

    def test_a_bottleneck_names_its_views(self):
        kept = {"id": "20260101-000000-abcd", "request": {"file": str(self.file), "function": "f"}, "record": {"backend": "toy", "subject": {"file": "sum.toy", "function": "f"}}}
        spot = [{"file": str(self.file), "line": 2}]
        got = closeups.closer(kept, "memory", spot)
        self.assertEqual(got[0]["arguments"], {"view": "toy/loop", "file": str(self.file), "function": "f", "options": {"line": 2}})
        self.assertEqual(got[1]["arguments"], {"view": "toy/run", "record": "20260101-000000-abcd"})
        self.assertEqual(closeups.command(got[0]), f"python3 {shlex.quote(str(self.root / 'view.py'))} loop {shlex.quote(str(self.file))}:f --line=2")
        self.ask(**got[0]["arguments"])
        self.assertEqual(closeups.closer(kept, "branch", spot), [])
        whole = {**kept, "request": {"command": ["./sum"], "file": str(self.root / "sum")}}
        self.assertIn("line 2", closeups.closer(whole, "compute", spot)[0]["ask"])
        told = {**whole, "record": {**kept["record"], "lines": [{"file": str(self.file), "line": 2, "function": "f"}]}}         # the answer knows whose line it is
        self.assertEqual(closeups.closer(told, "memory", spot)[0]["arguments"]["function"], "f")
        self.assertEqual(closeups.closer({**kept, "record": {**kept["record"], "backend": "other"}}, "memory", spot), [])

    def test_a_file_with_a_mistake_is_left_out(self):
        bad = json.loads(json.dumps(VIEWS))
        bad["views"][0].update(source="guessed", causes=["luck"])
        (self.root / "toy/closeups.json").write_text(json.dumps(bad))
        closeups.views.cache_clear()
        with mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(closeups.views(), {})
        self.assertIn("luck", err.getvalue())


class Real(unittest.TestCase):
    def test_the_projects_own_views(self):
        files = list(closeups.ROOT.glob("*/closeups.json"))
        self.assertTrue(files)
        for f in files:
            got = json.loads(f.read_text())
            self.assertEqual(closeups.problems(got), [], f)
            for v in got["views"]:
                self.assertTrue((closeups.ROOT / v["run"][0]).is_file(), v["run"])
        self.assertLess(len(closeups.menu()) + len(closeups.options()), 9000, "an agent reads all of this before it begins")


if __name__ == "__main__":
    unittest.main()
