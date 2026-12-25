"""The format, the checker and the engine, on a made-up set; then every real set in the project:  python3 isa/tests/test_isa.py"""
import contextlib
import copy
import io
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CHROME = next((c for c in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium") if Path(c).exists()), None)
sys.path.insert(0, str(HERE.parent))
import check  # noqa: E402
import cli  # noqa: E402
import engine  # noqa: E402

TOY = json.loads((HERE / "sample/isa/toy.isa.json").read_text())


class Format(unittest.TestCase):
    def bad(self, change):
        d = copy.deepcopy(TOY)
        change(d)
        return " | ".join(check.problems(d))

    def test_the_sample_is_right(self):
        self.assertEqual(check.problems(TOY), [])

    def test_mistakes_are_named(self):
        i = lambda d: d["instructions"][0]  # noqa: E731
        for change, said in (
            (lambda d: i(d)["times"][0].pop("source"), "a time without a source"),
            (lambda d: i(d)["times"][0].pop("by"), "documented but doesn't say by what"),
            (lambda d: i(d)["times"][0].update(value=None), "no value and no why"),
            (lambda d: i(d).update(cylces=3), "cylces isn't in the format"),
            (lambda d: i(d)["state"][0].update(name="Flags"), "isn't in the set's states"),
            (lambda d: i(d)["rules"][0].update(effect="breaks"), "effect must be one of"),
            (lambda d: i(d)["rules"][0].update(chips=["three"]), "names the chip three"),
            (lambda d: i(d)["forms"][0]["fields"][1].update(low=12), "both hold bit"),
            (lambda d: i(d)["forms"][0]["fields"][1].update(width=20), "outside 0 to 31"),
            (lambda d: i(d)["forms"][0].update(code="00020185"), "fixed at 132"),
            (lambda d: i(d)["forms"][0].update(code="0002"), "isn't 32 bits"),
            (lambda d: d["instructions"][1].update(id="VMAD"), "used twice"),
            (lambda d: d["instructions"][1].update(forms=[]), "has no forms"),
            (lambda d: i(d).update(unit=["Scalar"]), "Scalar"),
            (lambda d: d.update(format=2), "format must be 1"),
        ):
            self.assertIn(said, self.bad(change))


class Engine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.was = engine.FOLDERS, dict(engine._books), dict(engine._broken)
        engine.FOLDERS = HERE
        engine._books.clear(), engine._broken.clear()

    @classmethod
    def tearDownClass(cls):
        engine.FOLDERS = cls.was[0]
        engine._books.clear(), engine._broken.clear()

    def test_it_is_found_by_folder_id_and_alias(self):
        self.assertEqual({engine.one(n).id for n in ("sample", "toy", "ToyCore")}, {"toy"})
        with self.assertRaisesRegex(engine.Refused, "There are: toy"):
            engine.one("x")

    def test_words_that_miss_together_drop_one_and_say_so(self):
        """Every word but one is in what the first instruction says of itself."""
        toy = engine.one("toy")
        first = next(iter(toy.ids()))
        words = [w for w in re.findall(r"[a-z]{4,}", toy.row(first)["say"].lower()) if w not in engine.STOP][:2]
        self.assertTrue(words)
        asked = " ".join(["zebra", *words])
        got = engine.find(asked)
        self.assertEqual((got["query"], got["without"]), (asked, ["zebra"]))
        self.assertIn(first, [h["id"] for h in got["hits"]])
        self.assertNotIn("without", engine.find(" ".join(words)))
        self.assertIn("this is without “zebra”", cli.without(got))
        self.assertEqual(engine.find("zebra giraffe")["hits"], [])

    def test_nothing_found_is_a_failure_for_a_script(self):
        for words, code in ((["zebra"], 1), (["VMAD"], 0)):
            with contextlib.redirect_stdout(io.StringIO()) as out, unittest.mock.patch.object(cli.engine, "FOLDERS", HERE), unittest.mock.patch.dict(cli.engine._books, clear=True):
                self.assertEqual(cli.main([*words, "--find"]), code, out.getvalue())
            self.assertEqual("Search by what it does" in out.getvalue(), code == 1)

    def test_bits_read_and_write(self):
        line = engine.look("0x84010200")
        self.assertEqual((line["id"], line["form"]), ("VMAD", "VMAD.manual"))        # the usual form wins when both sources fit
        self.assertEqual({f["name"]: f["value"] for f in line["fields"]}, {"opcode": 132, "va": 1, "vb": 2, "vd": 0, "mode": 0})
        self.assertEqual(engine.look("VMAD(1, 2, 3, 1)")["code"], "31020184")
        self.assertEqual(engine.look("vmad mode=1")["fields"][-1]["means"], "negated")
        with self.assertRaisesRegex(engine.Refused, "holds 0 to 15"):
            engine.look("VMAD(mode=16)")

    def test_editing_needs_only_the_fields(self):
        got = engine.change("toy", "00020184", field="vd", value=5)
        self.assertEqual(got["code"], "50020184")
        self.assertEqual(engine.change("toy", got["code"], bit=0)["fields"][-1]["value"], 1)
        self.assertEqual(engine.look("0x45800000")["form"], "SETR.special")
        got = engine.change("toy", "00008045", field="split", value=9)                  # stored inverted, in two places
        self.assertEqual(next(f["value"] for f in got["fields"] if f["name"] == "split"), 9)
        self.assertIn("no instruction", engine.change("toy", "00020184", bit=31)["bad"])
        self.assertEqual(engine.change("toy", "00020184", field="rest", value=7, form="VMAD.header")["form"], "VMAD.header")
        with self.assertRaisesRegex(engine.Refused, "always 132"):
            engine.change("toy", "00020184", field="opcode", value=1)

    def test_a_chip_replaces_only_what_it_names(self):
        f = engine.form("toy", "VMAD.manual")
        one, two = (engine.holds(f["times"], c, engine.ABOUT["times"]) for c in ("one", "two"))
        self.assertEqual([(t["what"], t["value"]) for t in one], [("latency", 2), ("every", 1)])
        self.assertEqual(sorted((t["what"], t["value"]) for t in two), [("every", 1), ("latency", 3)])
        self.assertEqual([n["verdict"] for n in engine.holds(f["notes"], "two", engine.ABOUT["notes"])], ["missing"])

    def test_what_differs_by_chip_is_said(self):
        """An instruction's source reaches its forms, after their own; and a line that is something else on another chip says so."""
        self.assertEqual([x["say"] for x in engine.form("toy", "PACK.one")["code_from"]][:2], ["TT_PACK(row)", "pack_0()"])
        self.assertEqual(len(engine.form("toy", "PACK.two")["code_from"]), 12)
        self.assertNotIn("pack_two()", [x["say"] for x in engine.form("toy", "PACK.one")["code_from"]])
        got = engine.look("PACK(3)", "toy")
        self.assertEqual((got["form"], got["code"]), ("PACK.one", "03000050"))
        self.assertEqual([(x["form"], x["code"], x["say"]) for x in got["others"]], [("PACK.two", "30000050", "What it is on Toy Two")])
        self.assertEqual([x["form"] for x in engine.look("0x50000003", "toy")["others"]], ["PACK.two"])
        self.assertEqual(engine.look("PACK(200)", "toy")["form"], "PACK.two")          # only the second one's field holds it
        with self.assertRaisesRegex(engine.Refused, "0 to 15"):
            engine.look("PACK(999)", "toy")
        self.assertNotIn("others", engine.look("VMAD(1, 2, 3, 0)", "toy"))
        with contextlib.redirect_stdout(io.StringIO()) as out, unittest.mock.patch.object(cli.engine, "FOLDERS", HERE), unittest.mock.patch.dict(cli.engine._books, clear=True):
            cli.main(["PACK"])
            cli.main(["PACK(3)"])
        self.assertRegex(out.getvalue(), r"PACK +Toy One .*\n +PACK +Toy Two ")
        self.assertIn("What it is on Toy Two: PACK(row=3), form PACK.two, bytes 30 00 00 50.", out.getvalue())
        self.assertIn("and 4 more", out.getvalue())

    def test_search(self):
        ids = lambda q: [h["id"] for h in engine.find(q)["hits"]]  # noqa: E731
        self.assertEqual(ids("vmad"), ["VMAD"])
        self.assertEqual(ids("multiplies"), ["VMAD"])
        self.assertEqual(ids("reads condition codes"), ["VMAD"])
        self.assertEqual(ids("unit:matrix"), ["SETR"])
        self.assertEqual(ids("issued by T0"), ["SETR"])
        self.assertEqual(sorted(ids("chip:two")), ["PACK", "VMAD"])
        self.assertEqual(ids("note:missing"), ["VMAD"])
        self.assertEqual(ids("latency>2 chip:two"), ["VMAD"])
        self.assertEqual(ids("latency>2 chip:one"), [])                                 # words are never read as a number
        self.assertEqual(engine.find("vmda")["near"], ["VMAD"])

    def test_a_word_of_any_size(self):
        """128 bits, big and little: what a field says is what its bits hold."""
        for order in ("little", "big"):
            doc = {"format": 1, "id": "wide", "title": "Wide", "about": "For the test.", "chips": [{"id": "c", "title": "C"}], "encoding": {"bits": 128, "order": order}, "sources": {}, "instructions": [
                {"id": "W", "say": "Wide.", "kind": "x", "forms": [{"id": "W", "text": "W", "fields": [{"name": "op", "low": 0, "width": 12, "fixed": 0x223}, {"name": "far", "bits": [127, 126, 40], "value": 5}]}]}]}
            self.assertEqual(check.problems(doc), [])
            s = engine.Set(doc)
            code = s.code(s.form("W"))
            self.assertEqual((len(code), s.read(code)["fields"][1]["value"]), (32, 5))
            word = f"{int.from_bytes(bytes.fromhex(code), order):032x}"
            was, engine.sets = engine.sets, lambda name=None: [s]
            try:
                self.assertEqual(engine.look("0x" + word)["code"], code)
            finally:
                engine.sets = was

    def test_a_broken_set_hides_nobody(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            for name in ("good", "bad"):
                (Path(d) / name / "isa").mkdir(parents=True)
            (Path(d) / "good/isa/toy.isa.json").write_text(json.dumps(TOY))
            (Path(d) / "bad/isa/book.py").write_text("raise RuntimeError('half written')")
            engine.FOLDERS = Path(d)
            engine._books.clear(), engine._broken.clear()
            self.assertEqual([s.id for s in engine.sets()], ["toy"])
            self.assertIn("half written", engine.broken()["bad"])
        engine.FOLDERS = HERE
        engine._books.clear(), engine._broken.clear()


class EverySet(unittest.TestCase):
    """Whatever is in the project, with nothing said here about what that is."""

    def test_each_folder_loads(self):
        self.assertEqual(engine.broken(), {})

    def test_the_format(self):
        ids = {s.id: s.ids() for s in engine.sets()}
        self.assertEqual(len(ids), len(engine.sets()), "two sets have one id")
        for s in engine.sets():
            bad, _ = check.check(s.head, s.everything(), {k: v for k, v in ids.items() if k != s.id})
            self.assertEqual(bad[:5], [], s.id)

    def test_a_sample_opens_and_edits(self):
        for s in engine.sets():
            for id in random.Random(4).sample(sorted(s.ids()), min(25, len(s.ids()))):
                doc = engine.page(s.id, id)
                self.assertEqual([f["id"] for f in doc["forms"]], s.row(id)["forms"])
                f = engine.form(s.id, doc["forms"][0]["id"])
                self.assertEqual((f["of"], f["line"]["form"], f["line"]["code"]), (id, f["id"], s.code(s.form(f["id"]))))
                parts = [f["line"]] if s.bits else f["line"]["parts"]
                k, x = next(((k, x) for k, p in enumerate(parts) for x in p.get("fields", []) if "fixed" not in x), (0, None))
                if x:                                               # setting a field to what it is changes nothing
                    self.assertEqual(engine.change(s.id, f["line"]["code"], k, field=x["name"], value=x["value"], form=f["id"])["code"], f["line"]["code"], f["id"])
                self.assertTrue(cli.say({"is": "form", **f}))


class AllSets(unittest.TestCase):
    def test_a_line_no_set_reads_blames_none_of_them(self):
        if len(cli.engine.sets()) < 2:
            self.skipTest("one set here")
        with self.assertRaisesRegex(cli.engine.Refused, "No set here reads this line: “frobnicate x0, \\[x1\\]”"):
            cli.engine.look("frobnicate x0, [x1]")
        with self.assertRaisesRegex(cli.engine.Refused, cli.engine.sets()[0].title):
            cli.engine.look("frobnicate x0, [x1]", cli.engine.sets()[0].id)


class Page(unittest.TestCase):
    """The page over the made-up set, served by the explorers' own server in a process of its own."""

    @unittest.skipUnless(CHROME and shutil.which("node"), "needs Chrome and node")
    def test_the_page(self):
        code = "import sys, pathlib; sys.path.insert(0, 'cpu'); import server; server.isa.engine.FOLDERS = pathlib.Path(sys.argv[1]); h, _ = server.make(0); print(h.server_port, flush=True); h.serve_forever()"
        p = subprocess.Popen([sys.executable, "-c", code, str(HERE)], cwd=ROOT, stdout=subprocess.PIPE, text=True)
        try:
            with tempfile.TemporaryDirectory(prefix="isa-page-") as tmp:
                r = subprocess.run(["node", str(HERE / "page.mjs"), CHROME, f"http://127.0.0.1:{int(p.stdout.readline())}", tmp], capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        finally:
            p.terminate()
            p.wait(10)
            p.stdout.close()


class Neutral(unittest.TestCase):
    def test_the_shared_files_name_no_hardware(self):
        """Examples in a help text may; code may not."""
        for f in (*HERE.parent.glob("*.py"), *(HERE.parent / "web").glob("*")):
            text = f.read_text()
            if f.name == "cli.py":
                text = text.split('"""', 2)[2]
            self.assertNotRegex(text, r"(?i)arm64|aarch64|x86|tensix|wormhole|blackhole|neon|avx|llvm-m|apple", f.name)


if __name__ == "__main__":
    unittest.main()
