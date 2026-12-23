"""The RTL backend, its queries and its page's calls, on the tiny design. About a minute, no network. Skipped, saying so, without Verilator.

    python3 perf/backends/rtl/tests/test_rtl.py
"""
import contextlib
import importlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(ROOT / "perf"), str(HERE)]
import backends  # noqa: E402
import record  # noqa: E402

rtl = backends.load("rtl")
api, build, cli, design, explain, trace, view = (importlib.import_module("perf_backend_rtl." + n) for n in "api build cli design explain trace view".split())
PLANTED = HERE.parent / "planted"
READY = rtl.ready()


def needs_verilator(c):
    return unittest.skipUnless(READY.ok, f"{READY.why} {READY.setup}")(c)


class DescriptionTest(unittest.TestCase):
    """What an agent is told while it writes a description. Nothing is built."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        shutil.copytree(design.DESIGNS / "tiny", self.dir / "tiny", ignore=shutil.ignore_patterns("__pycache__"))
        self.file = self.dir / "tiny/design.py"

    def said(self, old, new):
        text = self.file.read_text()
        self.assertIn(old, text)
        self.file.write_text(text.replace(old, new))
        with self.assertRaises(design.Wrong) as got:
            design.load("copy", self.dir / "tiny")
        return str(got.exception)

    def test_the_ones_here_are_right(self):
        for n in design.names():
            self.assertTrue(design.load(n).sites, n)

    def test_faults_are_named(self):
        for old, new, want in (("\nTITLE =", "\nTITEL =", "TITLE is missing"), ('"cause": "divide"', '"cause": "divid"', "Did you mean divide?"),
                               ('"end": True', '"last": True', "no instruction ever finishes"), ("STAGES = [", "STAGES = 1 or [", "STAGES should be list")):
            with self.subTest(new):
                self.assertIn(want, self.said(old, new))
                shutil.copy(design.DESIGNS / "tiny/design.py", self.file)

    def test_an_expression_can_only_use_signals(self):
        with self.assertRaises(ValueError):
            design.translate("__import__('os')", {}, {})
        with self.assertRaises(ValueError):
            design.translate("a.b", {"a": 0}, {})
        with self.assertRaisesRegex(ValueError, "Did you mean valid"):
            design.translate("valdi and x", {"valid": 0, "x": 1}, {})
        self.assertEqual(eval(design.translate("a[c] && !b", {"a[1]": 0, "b": 1}, {"c": 1}), {"v": [1, 0]}), True)  # noqa: S307

    def test_the_assembler_and_the_hardware_agree_on_the_codes(self):
        have = {n: int(c) for n, c in re.findall(r"\b([A-Z]+) = (\d+)", (design.DESIGNS / "tiny/isa.svh").read_text())}
        design.load("tiny")
        ops = importlib.import_module("rtl_design_tiny.assembler").OPS
        self.assertGreater(len(have), 30)
        self.assertLessEqual({code for code, _ in ops.values()}, set(have.values()))      # the hardware has one more for each load and store that steps
        for name, (code, _) in ops.items():
            if name.replace(".", "").upper() in have:
                self.assertEqual(code, have[name.replace(".", "").upper()], name)


@needs_verilator
class RunTest(unittest.TestCase):
    def setUp(self):
        self.note = explain.run(PLANTED / "stream.tva")         # each time: only the newest recordings are kept

    def test_a_record_is_valid_and_exact(self):
        r = explain.record_of(self.note)
        self.assertEqual(record.problems(r), [])
        self.assertEqual((r["metric"]["source"], r["metric"]["low"], r["metric"]["high"]), ("simulated", r["metric"]["value"], r["metric"]["value"]))
        self.assertAlmostEqual(sum(c["share"] for c in r["causes"]) + r["unexplained"], 1, 5)
        self.assertIn("not a measurement of a chip", " ".join(r["caveats"]))
        self.assertEqual(explain.run(PLANTED / "stream.tva")["cycles"], self.note["cycles"])

    def test_random_programs_match_the_model(self):
        import fuzz
        with contextlib.redirect_stdout(io.StringIO()) as out:
            fuzz.main(60, 7)
        self.assertIn("60 random programs", out.getvalue())

    def test_an_unknown_wait_stays_unexplained(self):
        d = design.load("tiny")
        rules, keep = d.get("ISSUE")["waits"], list(d.get("ISSUE")["waits"])
        try:
            rules[:] = [r for r in rules if r["cause"] != "memory"]
            a = trace.account(d, explain.record_file(self.note), self.note["cycles"], (0, 100))
            self.assertGreater(explain.split(self.note, a)["unexplained"], 0.5)
        finally:
            rules[:] = keep

    def test_rows_and_signals_agree(self):
        got = view.rows(self.note, 0, 400)
        waits = [(r, w) for r in got["rows"] for w in r["waits"] if r["unit"] == "core 0"]
        self.assertTrue(waits)
        rules = view.overview(self.note)["rules"]
        for r, (lo, hi, rule, _) in waits:
            self.assertLess(lo, hi)
            if rules[rule]["cause"] == "memory" and "w_dep_mem[0]" in rules[rule]["signals"]:       # the signal is up for exactly the cycles the row says
                changes = view.signals(self.note, ["w_dep_mem[0]"], lo, min(hi, 6000))["signals"]["w_dep_mem[0]"]["changes"]
                self.assertEqual(changes, [[lo, 1]], r)
        for r in got["rows"]:
            self.assertEqual([s[1] for s in r["stages"][:-1]], [s[0] for s in r["stages"][1:]])

    def test_a_range_far_from_the_start(self):
        end = self.note["cycles"]
        self.assertTrue(view.rows(self.note, end - 50, end)["rows"])
        with self.assertRaisesRegex(ValueError, "nothing between"):
            view.rows(self.note, end + 5, end + 10)
        with self.assertRaisesRegex(LookupError, "no signal nope"):
            view.signals(self.note, ["nope"], 0, 10)

    def test_reading_a_part_gives_what_reading_it_all_does(self):
        """A long run is answered from the nearest saved state. That must not change a row or a signal."""
        d, file, end = design.load("tiny"), explain.record_file(self.note), self.note["cycles"]
        whole = explain.accounted(self.note)
        self.assertGreater(len(whole.saved), 1)
        e = trace.entries(file)
        for lo in (0, 700, 4095, 4096, 4097, end // 2, end - 300):
            hi = min(end, lo + 300)
            self.assertEqual(trace.account(d, file, end, (lo, hi), whole).rows, trace.account(d, file, end, (lo, hi)).rows, lo)
            for name in ("pc[0]", "w_dep_mem[0]"):
                now, want = 0, []
                for i in range(0, len(e), 3):
                    if e[i + 1] & 0xFFFF == d.ids[name] and e[i] < hi:
                        now = now & ~(0xFFFFFFFF << 32 * (e[i + 1] >> 16)) | e[i + 2] << 32 * (e[i + 1] >> 16)
                        if e[i] <= lo or want[-1][0] == e[i]:
                            want = [*want[:-1], [max(lo, e[i]), now]]
                        else:
                            want.append([e[i], now])
                self.assertEqual(trace.signals(d, file, [name], lo, hi, whole, (0, end))[name], want, (name, lo))

    def test_the_longest_wait_of_a_line(self):
        got = view.longest(self.note, line=16)
        self.assertGreater(got["end"] - got["start"], 30)
        self.assertEqual(view.overview(self.note)["rules"][got["rule"]]["cause"], "memory")
        self.assertIsNone(view.longest(self.note, line=9999))

    def test_the_command(self):
        def said(*argv):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main([str(a) for a in argv]), 0)
            return out.getvalue()
        i = self.note["id"]
        self.assertIn("aren't public", said("list"))
        self.assertIn("(memory)", said("rows", i, 0, 100))
        self.assertEqual(json.loads(said("rows", i, 0, 100, "--json"))["to"], 100)
        self.assertEqual(set(json.loads(said("signals", i, 0, 50, "pc[c]", "--json"))["signals"]), {"pc[0]", "pc[1]"})
        vcd = said("vcd", i, 0, 50, "pc[0]", "issue[0]")
        self.assertRegex(vcd, r"\$var wire \d+ \S+ pc_0 \$end")
        with self.assertRaises(SystemExit):
            cli.main(["rows", "missing", "0", "10"])

    def test_the_page_and_the_agents(self):
        source = (PLANTED / "stream.tva").read_text()
        got = api.API["run"]({"source": source, "name": "stream.tva", "target": "tiny"})
        self.assertEqual(json.loads(json.dumps(got))["run"]["cycles"], self.note["cycles"])
        self.assertEqual(sum(p is None for u in got["strip"] for p in u["pieces"]), 0)
        for bad in ({"source": "nonsense", "name": "a.tva"}, {"source": source, "name": "../../etc"}, {"source": source, "name": "a.tva", "target": "none"}):
            with self.assertRaises(api.Refused):
                api.API["run"](bad)
        for name, body in (("rows", {"id": "x"}), ("rows", {"id": self.note["id"], "from": "1"}), ("signals", {"id": self.note["id"], "names": 3})):
            with self.assertRaises(api.Refused):
                api.API[name](body)
        rec = explain.record_of(self.note)
        found = rtl.look(rec, {"what": "longest", "cause": "memory"})["found"]
        self.assertTrue(rtl.look(rec, {"what": "signals", "from": found["start"], "to": found["end"], "names": " ".join(found["why"]["signals"])})["signals"])
        self.assertTrue(rtl.look(rec, {"what": "pipeline", "from": 0, "to": 100})["rows"])

    def test_the_first_planted_programs(self):
        cases = {c["file"]: c for c in json.loads((PLANTED / "cases.json").read_text())}
        for f in ("iterate.tva", "scale.tva", "triangle.tva", "blend.tva"):
            r = explain.record_of(explain.run(PLANTED / f))
            self.assertEqual((record.main_cause(r), r["unexplained"]), (cases[f]["cause"], 0), f)


if __name__ == "__main__":
    if not READY.ok:
        print(f"Skipping what runs a design: {READY.why} {READY.setup}")
    home = tempfile.mkdtemp(prefix="rtl-test-")
    os.environ["KERNEL_EXPLORER_HOME"] = home
    try:
        unittest.main()
    finally:
        shutil.rmtree(home, ignore_errors=True)
