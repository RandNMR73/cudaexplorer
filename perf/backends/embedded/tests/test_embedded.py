"""The readers for boards, on recordings made up by hand (made_up/) and on text the real header prints. No board was used, and no
grade follows from any of this.

    python3 perf/backends/embedded/tests/test_embedded.py
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(ROOT / "perf"), str(ROOT / "embedded"), str(ROOT / "cpu")]
import backends  # noqa: E402
import emcore as e  # noqa: E402
import emrun  # noqa: E402
import record  # noqa: E402

MADE = HERE / "made_up"
PLANTED = HERE.parent / "planted"
CASES = json.loads((PLANTED / "cases.json").read_text())


def why(path):
    return backends.why(backends.Request(path=Path(path)))


def shares(rec):
    return {c["id"]: c["share"] for c in rec["causes"]}


class MadeUp(unittest.TestCase):
    """Whether the rules do what they say. Whether they are true of a board is another matter."""

    def test_every_one_is_labelled(self):
        for f in MADE.glob("*.boardlog"):
            rec = why(f)
            self.assertEqual(record.problems(rec), [], f.name)
            self.assertIn("made up", rec["answer"])
            self.assertIn("made up", rec["caveats"][0])
            self.assertTrue(any("real hardware" in c for c in rec["caveats"]))
            self.assertTrue(all(a["predicted"] is None for a in rec["advice"]))

    def test_a_meters_reading_is_used_and_nothing_is_said_without_one(self):
        old = MADE / "pi3_hops.boardlog"
        self.assertEqual(why(old)["energy"]["kind"], "unknown")
        with tempfile.TemporaryDirectory() as d:
            new = Path(d) / "pi3.boardlog"
            new.write_text(old.read_text().replace("\nstat\n", "\nenergy 2.5 0.812 the whole board, from a USB meter\nstat\n", 1))
            e = why(new)["energy"]
        self.assertEqual((e["joules"], e["kind"], e["source"], e["covers"]), (2.5, "measured", "recorded", "the whole board, from a USB meter"))
        self.assertAlmostEqual(e["watts"]["average"], 2.5 / 0.812)

    def test_pi3_waits_for_memory(self):
        rec = why(MADE / "pi3_hops.boardlog")
        got = shares(rec)
        self.assertEqual(rec["causes"][0]["id"], "memory")
        self.assertAlmostEqual(got["memory"], .75 + .01, places=2)
        self.assertAlmostEqual(got["dependency"], .05, places=2)
        self.assertAlmostEqual(got["compute"], .1, places=2)
        self.assertAlmostEqual(rec["unexplained"], .09, places=2)
        self.assertEqual((rec["lines"][0]["file"], rec["lines"][0]["line"], rec["lines"][0]["share"]), ("hops.c", 11, .812))
        self.assertTrue(any("slowed down while" in c for c in rec["caveats"]))
        self.assertTrue(any("re0" in c for c in rec["caveats"]), "an event that wasn't counted is named")
        self.assertEqual((rec["metric"]["low"], rec["metric"]["high"], rec["metric"]["source"]), (99e7, 101e7, "recorded"))

    def test_pi5_names_the_branch(self):
        rec = why(MADE / "pi5_filter.boardlog")
        self.assertEqual(rec["causes"][0]["id"], "branch")
        self.assertAlmostEqual(rec["unexplained"], .2, places=2)
        self.assertTrue(any("can't say which" in c for c in rec["caveats"]), "a full back end without misses isn't given a cause")

    def test_pi4_leaves_most_unexplained(self):
        rec = why(MADE / "pi4_columns.boardlog")
        self.assertEqual(shares(rec), {"compute": .1})
        self.assertAlmostEqual(rec["unexplained"], .9, places=3)
        self.assertIn("doesn't say why", rec["answer"])

    def test_flash_waits_need_both_runs(self):
        rec = why(MADE / "stm32_mixer.boardlog")
        self.assertEqual(shares(rec), {"frontend": .4})
        self.assertAlmostEqual(rec["unexplained"], .6, places=3)
        with tempfile.TemporaryDirectory() as tmp:
            text = "\n".join(t for t in (MADE / "stm32_mixer.boardlog").read_text().splitlines() if not t.startswith("run ram"))
            Path(tmp, "a.boardlog").write_text(text)
            rec = why(Path(tmp, "a.boardlog"))
            self.assertEqual((rec["causes"], rec["unexplained"]), ([], 1))
            self.assertTrue(any("from flash only" in c for c in rec["caveats"]))

    def test_what_is_wrong_is_said(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp, "a.boardlog")
            for text, want in (("hello", "isn't a recording"), ("boardlog 1\nkind mcu\nboard toaster\n", "names no board"), ("boardlog 1\nkind mcu\nboard pico\ntoo_long flash\nend\n", "smaller n"),
                               ("boardlog 1\nkind pi\nboard pi4\nstat\n<not supported>,,cycles:u,0,0.00,,\n", "no cycle counts")):
                f.write_text(text)
                with self.assertRaisesRegex(ValueError, want):
                    why(f)
        with self.assertRaisesRegex(RuntimeError, "no board here"):
            backends.why(backends.Request(path=PLANTED / "gain.c"), "embedded")


class Header(unittest.TestCase):
    """embedded/record/cycles.h: it builds for every core, and its text is what the reader takes."""

    def test_builds_for_every_microcontroller(self):
        if not (e.core.LLVM / "clang").exists():
            self.skipTest("no Homebrew LLVM")
        code = ('extern int say(const char *, ...);\n#define BOARDLOG_PRINT say\n#include "cycles.h"\nextern void kernel(int);\nvoid all(void) {\n boardlog_begin("pico", "a.c", "kernel", 1, 2);\n'
                ' BOARDLOG_TIME("flash", kernel(1));\n BOARDLOG_SAMPLE(kernel(1));\n boardlog_end();\n}\n')
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.c").write_text(code)
            for ident, b in e.boards().items():
                if b["kind"] == "cpu":
                    continue
                r = subprocess.run([e.tool("clang"), "--target=" + b["build"]["triple"], *b["build"]["flags"], "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(ROOT / "embedded/record"), "-c", "a.c", "-o", "a.o"],
                                   cwd=tmp, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, ident + r.stderr)

    def test_reader_takes_its_text(self):
        """With a made-up timer, on this Mac: 1000 cycles a call from "flash", 600 from "ram"."""
        cc = shutil.which("clang", path="/usr/bin") or shutil.which("cc")
        if not cc:
            self.skipTest("no compiler")
        code = ('#include <stdint.h>\nstatic uint32_t t;\n#define BOARDLOG_NOW() t\n#include "cycles.h"\nint main(void) {\n boardlog_begin("stm32f407", "a.c", "kernel", 8, 168000000);\n'
                ' BOARDLOG_TIME("flash", t += 1000);\n BOARDLOG_TIME("ram", t += 600);\n BOARDLOG_SAMPLE(t++);\n boardlog_end();\n}\n')
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.c").write_text(code)
            subprocess.run([cc, "-I", str(ROOT / "embedded/record"), "a.c", "-o", "a"], cwd=tmp, check=True)
            text = subprocess.run([str(Path(tmp, "a"))], capture_output=True, text=True, check=True).stdout
            Path(tmp, "a.boardlog").write_text(text)
            rec = why(Path(tmp, "a.boardlog"))
        self.assertEqual(shares(rec), {"frontend": .4})
        self.assertEqual(rec["workload"]["inputs"], {"n": 8})

    def test_pi_script(self):
        script = ROOT / "embedded/record/pi_record.sh"
        self.assertEqual(subprocess.run(["bash", "-n", str(script)]).returncode, 0)
        text = script.read_text()
        for core, part in (("pi3", "0xd03"), ("pi4", "0xd08"), ("pi5", "0xd0b")):
            b = e.board(core)
            self.assertEqual(b["recording"]["part"], part)
            line = next(t for t in text.splitlines() if f"board={core};" in t)
            for group in re.findall(r'"(r[^"]+)"', line):
                self.assertLessEqual(len(group.split(",")), 4, "with cycles and instructions, six counters at most")


class Samples(unittest.TestCase):
    """Addresses in a real program, linked here for a board, land in the right routine and on the right line."""

    def test_where_the_samples_are(self):
        b = e.board("pico")
        if not e.linker() or not (e.core.LLVM / "clang").exists():
            self.skipTest("no linker for these chips")
        for name, sort, cause in (("gain", "float", "overhead"), ("normalize", "divide", "divide"), ("packet", "unaligned", "overhead"), ("checksum", "own", "compute")):
            source = (PLANTED / (name + ".c")).read_text()
            with tempfile.TemporaryDirectory() as tmp:
                emrun._link(b, b["build"]["opt"], tmp, e.plan(source, b, b["build"]["opt"]))
                at = emrun.symbols(tmp)
                shutil.copy(Path(tmp, "run.elf"), Path(tmp, "a.elf"))
                routine = next((v for k, v in at.items() if (e.helper(k) or [""])[0] == sort), None)
                pcs = {routine: 90, at["kernel"]: 10} if routine else {at["kernel"] + 2 * i: 1 for i in range(40)}
                Path(tmp, "a.boardlog").write_text("boardlog 1\nmade_up yes\nkind mcu\nboard pico\nfunction kernel\nrun flash warm 1000\nrun ram warm 1000\n"
                                                   + "".join(f"pc {a:#x} {n}\n" for a, n in pcs.items()) + "end\n")
                got = shares(why(Path(tmp, "a.boardlog")))
                self.assertIn(cause, got, name)
                if routine:
                    self.assertAlmostEqual(got[cause], .9, places=2)


class Planted(unittest.TestCase):
    def test_each_shows_its_trouble_and_the_fix_removes_it(self):
        """What the listing alone can show. The rest needs a board, which is why there is no grade."""
        if not (e.core.LLVM / "clang").exists():
            self.skipTest("no Homebrew LLVM")
        want = {"gain.c": "float", "normalize.c": "divide", "energy.c": "long", "packet.c": "unaligned", "volume.c": "float"}
        for c in CASES:
            built = e.compile_kernel((PLANTED / c["file"]).read_text(), c["board"])
            self.assertTrue(built["ok"], c["file"])
            inside = {r["soft"] for i, r in enumerate(built["rows"]) if r.get("soft") and any(x["start"] <= i <= x["end"] for x in built["loops"])}
            if c["file"] in want:
                self.assertIn(want[c["file"]], inside, c["file"])
                fixed = e.compile_kernel((PLANTED / c["fixed"]).read_text(), c["board"])
                self.assertFalse({r["soft"] for i, r in enumerate(fixed["rows"]) if r.get("soft") and any(x["start"] <= i <= x["end"] for x in fixed["loops"])}, c["fixed"])
            elif c["cause"] == "compute":
                self.assertEqual(built["notes"], [])
        mixer = [e.compile_kernel((PLANTED / f).read_text(), "stm32f407")["flash"] for f in ("mixer.c", "mixer_fixed.c")]
        self.assertGreater(mixer[0]["loop"]["worst"], 100)
        self.assertIsNone(mixer[1]["loop"])

    def test_the_fix_gives_the_same_results(self):
        for c in CASES:
            if "fixed" not in c or c["file"] == "hops.c":             # hops_fixed reads another table on purpose
                continue
            slow, fast = ((PLANTED / c[k]).read_text() for k in ("file", "fixed"))
            calls, left = e.callplan, []
            for s in (slow, fast):
                p = e.plan(s, e.board(c["board"]), "-O2")
                left.append(calls.mac(p, calls.packed(p, calls.sized(p, min(p["n"], 256))), "target"))
            got = calls.compare(p, *left)
            self.assertTrue(got["same"] or got["max"] is not None and got["max"] <= (p["tolerance"] or 1e-6), (c["file"], got))


if __name__ == "__main__":
    unittest.main()
