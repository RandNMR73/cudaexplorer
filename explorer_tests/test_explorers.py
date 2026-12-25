"""The CPU and Tenstorrent explorers: python3 -m unittest explorer_tests/test_explorers.py   (about a minute)

Compiles and runs real kernels on this Mac. The Tenstorrent tests need `python3 explorer.py tt-setup` once and are skipped without it.
"""
import array
import contextlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "cpu"), str(ROOT / "tt"), str(ROOT / "tt/audit")]
import core  # noqa: E402
import drawn  # noqa: E402
import hazards  # noqa: E402
import pycore  # noqa: E402
import server  # noqa: E402
import ttcore  # noqa: E402

CPU, TT = ROOT / "cpu/examples", ROOT / "tt/examples"
CC = "clang" if "clang" in core.tools()["compilers"] else "apple-clang"


class Cpu(unittest.TestCase):
    def test_same_kernel_on_both_architectures(self):
        source, made = (CPU / "dot.c").read_text(), {}
        for target, kind in (("arm-native", "measured"), ("x86-v3", "translated")):
            got = core.run(source, target, CC)
            self.assertEqual(got["kind"], kind)
            self.assertTrue(got["reference"]["ok"])
            self.assertGreater(got["cycles"], 0)
            made[target] = got["output"]
        self.assertLess(core.agree(core.plan(source), *made.values())["max"], 1e-4)

    def test_listing_maps_lines_and_finds_the_vector_loop(self):
        for target, reg in (("arm-native", r"\bv\d|\bq\d"), ("x86-v3", "ymm")):
            got = core.compile_kernel((CPU / "saxpy.c").read_text(), CC, target)
            loop = got["loops"][0]
            body = got["rows"][loop["start"]:loop["end"] + 1]
            self.assertTrue(any(r.get("vec") and re.search(reg, r["text"]) for r in body), target)
            self.assertTrue(loop["lines"])

    def test_c_examples_build_as_cpp(self):
        for f in sorted(CPU.glob("*.c")):
            self.assertTrue(core.compile_kernel(f.read_text(), CC, "arm-native", lang="c++")["rows"], f.name)

    def test_a_kernel_with_too_many_buffers_is_refused(self):
        kernel = lambda k: "#include <stddef.h>\nvoid kernel(size_t n, %s) { b0[0] = 1; }" % ", ".join(f"float *b{i}" for i in range(k))
        with self.assertRaisesRegex(core.Refused, "more than 46"):
            core.plan(kernel(47))
        for k in (16, 17, 40):                              # past 16 the call is made the way it is for any other function
            self.assertGreater(core.run(kernel(k), "arm-native", CC, n=16)["cycles"], 0, k)

    def test_numbers_follow_n(self):
        """A number written with n is worked out for the size that runs, not the one in the source."""
        source = """#include <stddef.h>
#include <stdint.h>
//@ n = 4096
//@ length = n
void kernel(size_t n, int64_t length, double *y) { for (size_t i = 0; i < n; i++) y[i] = (double)length; }"""
        for n in (256, 4096):
            got = core.run(source, "arm-native", CC, n=n)["output"]
            self.assertEqual(set(array.array("d", got["bytes"])), {float(got["n"])})
        p = core.plan(source)
        self.assertEqual([core._given(p, n) for n in (1, 300)], [[1, "1.0"], [300, "300.0"]])      # what each point of a sweep is given

    def test_cpp_runs_with_its_standard_library(self):
        source = """#include <stddef.h>
#include <string>
void kernel(size_t n, float *y) { std::string s(n, 'x'); s += std::to_string(n); for (size_t i = 0; i < n; i++) y[i] = (float)s.size(); }"""
        for target in ("arm-native", "x86-v3"):
            got = core.run(source, target, CC, lang="c++", n=64)["output"]["bytes"]
            self.assertEqual(set(array.array("f", got)), {66.0})
        for name, tool in core.tools()["compilers"].items():
            if tool["kind"] != "clang":
                self.assertEqual(set(array.array("f", core.run(source, "arm-native", name, lang="c++", n=64)["output"]["bytes"])), {66.0}, name)

    def test_avx512_has_no_time_here(self):
        """Rosetta 2 doesn't run it. An emulator may, and then only the result and the count come back; without one it is refused."""
        if not core.TARGETS["x86-v4"]["runs"]:
            with self.assertRaises(core.Refused):
                core.run((CPU / "saxpy.c").read_text(), "x86-v4", CC)
            return
        got = core.run((CPU / "saxpy.c").read_text(), "x86-v4", CC)
        self.assertEqual((got["kind"], got["native"]["ok"], "cycles" in got), ("simulated", True, False))

    def test_flags_that_reach_outside_are_refused(self):
        for bad in ("-fplugin=x.dylib", "-I/etc", "-o /tmp/x", "@args", "-Xclang -load", "-include /etc/passwd"):
            with self.assertRaises(core.Refused, msg=bad):
                core.check_flags(bad)

    def test_kernels_have_no_network_and_no_home(self):
        code = '#include <stdio.h>\n#include <stdlib.h>\n#include <stddef.h>\nvoid kernel(size_t n, float *y) { FILE *f = fopen("%s", "r"); if (!f) abort(); y[0] = fgetc(f); }'
        with self.assertRaisesRegex(core.Refused, "SIGABRT"):
            core.run(code % __file__, "arm-native", CC)


class Python(unittest.TestCase):
    def setUp(self):
        self.both = next((k for k, t in pycore.interpreters().items() if len(t["archs"]) == 2), None)
        self.any = next((k for k, t in pycore.interpreters().items() if "arm64" in t["archs"]), None)

    def test_a_kernel_that_resizes_its_output_is_refused(self):
        for change in ("y.pop()", "y.append(0.0)", "del y[:]"):
            source = f"#@ n = 64\n#@ out y: f32[n]\ndef kernel(n, y):\n    {change}\ndef reference(n, y):\n    pass\n"
            with self.assertRaisesRegex(core.Refused, "must not resize", msg=change):
                pycore.run(source, self.any, "py-arm")
        p = core.plan("#include <stddef.h>\nvoid kernel(size_t n, float *y) { y[0] = 1; }")
        with self.assertRaisesRegex(core.Refused, "should hold 16 bytes"):
            core._compare(b"\0" * 16, b"\0" * 12, p, 4)

    def test_one_interpreter_on_both_architectures(self):
        if not self.both:
            self.skipTest("no universal Python here")
        source, made = (CPU / "saxpy.py").read_text(), []
        for target, kind in (("py-arm", "measured"), ("py-x86", "translated")):
            got = pycore.run(source, self.both, target, n=1024)
            self.assertEqual(got["kind"], kind)
            self.assertTrue(got["reference"]["same"])
            self.assertGreater(got["python"]["per_element"], 5)
            made.append(got["output"]["bytes"])
        self.assertEqual(*made)

    def test_the_processor_instructions_under_the_bytecode(self):
        source = ("#@ n = 8\n#@ x: f32[n]\n#@ out y: f32[n]\ndef twice(v):\n    return v * 2.0 if v > 40 else v\n"
                  "def kernel(n, x, y):\n    for i in range(n):\n        y[i] = twice(x[i])\n")
        seen = 0
        for tool, t in pycore.interpreters().items():
            for target, multiply in (("py-arm", "fmul"), ("py-x86", "mulsd")):
                if pycore.TARGETS[target]["arch"] not in t["archs"]:
                    continue
                with self.subTest(python=t["version"], target=target):
                    if t["path"].startswith(("/usr/bin", "/Applications/Xcode", "/Library/Developer")) and target == "py-arm":
                        with self.assertRaisesRegex(core.Refused, "Apple's own Python"):
                            pycore.steps(source, tool, target)
                        continue
                    got = pycore.steps((CPU / "saxpy.py").read_text(), tool, target, n=8)
                    self.assertEqual((got["n"], got["over"], got["differs"]), (8, False, []))
                    self.assertFalse([c for c in got["code"] if c["text"] == "?"])
                    times = next(o for at, o in got["ops"]["kernel"].items() if "MULTIPLY" in got["became"]["kernel"][at])
                    self.assertEqual(times["times"], 8)
                    self.assertEqual(sum(got["code"][i]["text"].split("\t")[0] == multiply for i in times["path"]), 1)
                    helper = pycore.steps(source, tool, target)
                    self.assertEqual(helper["differs"], [])
                    self.assertEqual(max(o["times"] for o in helper["ops"]["twice"].values()), 8)
                    seen += 1
        self.assertGreater(seen, 0)

    def test_same_numbers_as_the_c_harness(self):
        py = pycore.run((CPU / "saxpy.py").read_text(), self.any, "py-arm", n=256)["output"]["bytes"]
        c = core.run((CPU / "saxpy.c").read_text(), "arm-native", CC, n=256)["output"]["bytes"]
        a = pycore.plan((CPU / "saxpy.py").read_text())
        self.assertLess(core._compare(py, c, a, 256)["max"], 1e-6)

    def test_listing_counts_and_loop(self):
        got = pycore.compile_kernel((CPU / "saxpy.py").read_text(), self.any, "py-arm")
        self.assertEqual(got["functions"][0]["name"], "kernel")
        self.assertEqual(len(got["loops"][0]["lines"]), 2)

    def test_errors_name_the_users_line(self):
        got = pycore.compile_kernel("def kernel(n)\n    pass\n", self.any, "py-arm")
        self.assertEqual(got["problems"][0]["line"], 1)
        with self.assertRaisesRegex(core.Refused, "Line 3: IndexError"):
            pycore.run("#@ x: f32[n]\ndef kernel(n, x):\n    x[n] = 1\n", self.any, "py-arm")
        with self.assertRaisesRegex(core.Refused, "PermissionError"):
            pycore.run(f"def kernel(n):\n    open({__file__!r}).read()\n", self.any, "py-arm")
        with self.assertRaisesRegex(core.Refused, "what z is"):
            pycore.plan("def kernel(n, z): pass")


class Hazards(unittest.TestCase):
    """The rules of "Instruction scheduling" in SFPMAD.md, on instruction words laid out as the docs draw them."""
    def test_early_reads(self):
        def mad(_):
            return "SFPMAD", 0x84 << 24 | 1 << 4              # writes L1

        def reader(chip, name, vc=0, vd=0, mod=0, vb=0):
            return name, vb << 12 | vc << 8 | vd << 4 | mod
        self.assertEqual(hazards.writes(*mad("wh")), {1})
        cases = [("SFPMOV", dict(vc=1), [1], []), ("SFPMOV", dict(vc=2, vd=1), [], []), ("SFPIADD", dict(vc=2, vd=1), [1], [1]),
                 ("SFPIADD", dict(vc=1, vd=2), [1], []), ("SFPSWAP", dict(vc=1, vd=2, mod=1), [1], [1]), ("SFPSWAP", dict(vc=1, vd=2), [1], []),
                 ("SFPSHFT", dict(vc=2, vd=1, mod=5), [], []), ("SFPAND", dict(vb=1, vc=2, vd=3, mod=1), [1], [1]), ("SFPNOP", {}, [], [])]
        for name, f, wh, bh in cases:
            self.assertEqual(hazards.early("wh", mad("wh"), reader("wh", name, **f)), wh, (name, f))
            self.assertEqual(hazards.early("bh", mad("bh"), reader("bh", name, **f)), bh, (name, f))


@unittest.skipUnless(ttcore.status()["ready"], "python3 explorer.py tt-setup hasn't run")
class Tenstorrent(unittest.TestCase):
    def test_a_refused_mode_is_flagged_and_its_neighbours_are_not(self):
        word = lambda op, **f: ttcore.isa("wh")[op]["opcode"] << 24 | sum(v << {"mod1": 0, "vd": 4, "imm5": 3, "rnd": 21}[k] for k, v in f.items())
        stops = lambda chip, op, **f: (ttcore.flag(chip, op, word(op, **f)) or {}).get("text") == "ttsim refuses this mode"
        self.assertTrue(stops("wh", "SFPCONFIG", mod1=0, vd=15))
        self.assertFalse(stops("wh", "SFPCONFIG", mod1=0, vd=11))
        self.assertTrue(stops("wh", "SFPCONFIG", mod1=10, vd=3))
        self.assertTrue(stops("wh", "SFP_STOCH_RND", mod1=1, imm5=0, rnd=1))
        self.assertFalse(stops("wh", "SFP_STOCH_RND", mod1=1, imm5=0, rnd=0))
        for chip in ttcore.CHIPS:                          # every mode the audit saw refused is one a word can spell
            for op, x in ttcore.audit()["chips"][chip].items():
                if "modes" in x:                           # outside the Vector Unit the audit says which bits make the mode
                    for mode in x.get("refused", []):
                        word = sum(int(v.split("=")[1]) << low for v, (_, low, _) in zip(mode.split(), x["modes"]))
                        self.assertEqual(ttcore.modes(chip, op, word | 0xff << 24), mode, f"{op} on {chip}")
                    continue
                spelled = {ttcore.modes(chip, op, m | r << 21 | i) for m in range(256) for r in range(4) for i in (0, 1 << 16, 2 << 16, 4 << 16, 8 << 16, 1 << 12, 1 << 13, 3 << 12)
                           } | {ttcore.modes(chip, op, m << 16) for m in range(16)}
                self.assertLessEqual(set(x.get("refused", [])), spelled, f"{op} on {chip}")

    def test_examples_on_both_chips(self):
        want = {"square": lambda x: x * x + 1, "early_read": lambda x: x ** 3, "leaky_relu": lambda x: x if x >= 0 else x * 0.10009765625}
        for chip in ttcore.CHIPS:
            for name, f in want.items():
                got = ttcore.run((TT / f"{name}.c").read_text(), chip)
                self.assertIsNone(got["error"])
                self.assertEqual(got["kind"], "simulated")
                x, y = got["buffers"]
                for a, b in zip(x["values"], y["values"]):
                    self.assertAlmostEqual(b, f(a), delta=1e-5 * max(1, abs(b)), msg=f"{name} on {chip} at {a}")
            total = ttcore.run((TT / "two_cores.c").read_text(), chip)["buffers"][-1]["values"]
            self.assertEqual(total, [sum(i * i for i in range(-32, 32))])

    def test_the_early_read_is_flagged_where_the_chip_would_be_wrong(self):
        source = (TT / "early_read.c").read_text()
        self.assertEqual([len(ttcore.compile_kernel(source, c)["early"]) for c in ("wh", "bh")], [1, 0])
        self.assertEqual(ttcore.compile_kernel((TT / "square.c").read_text(), "wh")["early"], [])

    def test_every_listed_instruction_leads_to_the_atlas(self):
        for chip in ttcore.CHIPS:
            for f in sorted(TT.glob("*.c")):
                for r in ttcore.compile_kernel(f.read_text(), chip)["rows"]:
                    if "text" in r:
                        self.assertRegex(r["atlas"] or "", r"^/atlas/tt/\w+#f=" if r["vec"] else r"^/atlas/tt-riscv/\w+$", (chip, f.name, r["text"]))

    def test_a_refused_mode_is_flagged_and_does_stop(self):
        source = '#include "tensix.h"\nvoid math(void) { TTI_SFPMAD(0, 0, 10, 1, 4); TT_SFPNOP(); }\n'
        for chip in ttcore.CHIPS:
            built = ttcore.compile_kernel(source, chip)
            self.assertIn("ttsim refuses this mode", [r["flag"]["text"] for r in built["rows"] if r.get("flag")])
            self.assertEqual(built["unchecked"], ["SFPNOP"])
            self.assertEqual(ttcore.run(source, chip)["error"]["op"], "SFPMAD")

    def test_a_missing_instruction_is_flagged(self):
        name = next(k for k, v in ttcore.audit()["chips"]["wh"].items() if v["state"] == "missing" and k in ttcore.isa("wh"))
        self.assertEqual(ttcore.flag("wh", name, ttcore.isa("wh")[name]["opcode"] << 24)["text"], "Not in ttsim")

    def test_audit_is_for_the_pinned_versions_and_covers_every_instruction(self):
        audit = ttcore.audit()
        self.assertEqual((audit["ttsim"], audit["docs"]), (ttcore.TTSIM, ttcore.DOCS))
        for chip in ttcore.CHIPS:
            self.assertEqual(set(audit["chips"][chip]), set(ttcore.isa(chip)))
            self.assertTrue(all(x["notes"] for x in audit["chips"][chip].values()))

    @unittest.skipUnless(drawn.python(), "the documentation's encoding table needs Python 3.10 or later, and none was found")
    def test_the_comparison_finds_planted_errors(self):
        import compare
        bad = compare.compare("bh", 200, planted=True)
        self.assertTrue([op for op, rows in bad.items() if any(r["differ"] for r in rows)])
        good = compare.compare("bh", 200)
        self.assertEqual([op for op, rows in good.items() if any(r["differ"] for r in rows)], [])

    @unittest.skipUnless(drawn.python(), "the documentation's encoding table needs Python 3.10 or later, and none was found")
    def test_the_other_units_comparison_finds_an_error_in_every_instruction(self):
        import units
        for chip in ttcore.CHIPS:                          # one error in each instruction's model, all in one build
            differs = {op: sum(r["differ"] for r in rows) for op, rows in units.compare(chip, 300, planted=units.PLANTED).items()}
            self.assertLessEqual(set(differs), set(units.PLANTED))
            self.assertEqual({op for op, n in differs.items() if not n}, units.UNREACHED[chip])
        good = units.compare("wh", 100)
        self.assertEqual([op for op, rows in good.items() if any(r["differ"] for r in rows)], [])


class Diagrams(unittest.TestCase):
    """The documentation's table of encodings needs Python 3.10. Nothing here needs Tenstorrent's files."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.folder = Path(d.name)
        self.docs = self.folder / "docs"
        (self.docs / "Diagrams/Src").mkdir(parents=True)
        self.write("def bits(x: int | None = None):\n    return x\nDIAGRAMS = {'NOP': (((24, 8, '0x02'), (0, 24, 'Imm', {'y': 1})), 32, 0)}\n")

    def write(self, text):
        (self.docs / "Diagrams/Src/Bits32.py").write_text(text)

    def fake(self, name, does):
        p = self.folder / name
        p.write_text("#!/bin/sh\n" + does + "\n")
        p.chmod(0o755)
        return str(p)

    def old(self, *found):
        """This Python as 3.9, with only these others on the computer."""
        for what in (unittest.mock.patch.object(drawn.sys, "version_info", (3, 9, 6)), unittest.mock.patch.object(drawn, "candidates", lambda: list(found))):
            what.start()
            self.addCleanup(what.stop)

    @unittest.skipUnless(drawn.python(), "no Python 3.10 or later was found")
    def test_an_old_python_borrows_a_newer_one(self):
        newer = drawn.python()
        self.old(self.fake("gone", "exit 127"), self.fake("python3", "exit 1"), str(self.folder / "missing"), newer)
        self.assertEqual(drawn.python(), newer, "names that don't start, or start something old, are passed over")
        self.assertEqual(drawn.diagrams(self.docs), {"NOP": [[[24, 8, "0x02"], [0, 24, "Imm", {"y": 1}]], 32, 0]})
        self.assertEqual([p.name for p in (self.docs / "Diagrams/Src").iterdir()], ["Bits32.py"], "nothing is written among the documents")

    def test_without_a_newer_python_it_says_what_is_missing(self):
        self.old(self.fake("python3", "exit 1"))
        self.assertIsNone(drawn.python())
        with self.assertRaises(drawn.NoDiagrams) as said:
            drawn.diagrams(self.docs)
        for words in ("need Python 3.10 or later", "This is 3.9", "Install one", "The explorer itself doesn't need it"):
            self.assertIn(words, str(said.exception))

    def test_the_command_ends_with_that_message_and_no_traceback(self):
        code = """import pathlib, runpy, sys
folder, script = map(pathlib.Path, sys.argv[1:3])
sys.path[:0] = [str(script.parent), str(script.parents[1])]
import drawn, ttcore
drawn.python, ttcore.HOME, ttcore.docs = lambda: None, folder, lambda: folder / "docs"
sys.argv = [str(script), "bh"]
runpy.run_path(str(script), run_name="__main__")"""
        r = subprocess.run([sys.executable, "-B", "-c", code, str(self.folder), str(ROOT / "tt/audit/compare.py")], capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, "Traceback" in r.stderr), (1, False), r.stderr)
        self.assertIn("need Python 3.10 or later", r.stderr)

    @unittest.skipUnless(drawn.python(), "no Python 3.10 or later was found")
    def test_a_table_that_cannot_be_read_says_why(self):
        self.write("raise ValueError('half a file')\n")
        with self.assertRaises(drawn.NoDiagrams) as said:
            drawn.diagrams(self.docs)
        self.assertIn("ValueError: half a file", str(said.exception))


def oldest():
    """A Python 3.9 on this computer, such as the one Apple's tools bring: other programs start the explorer with it."""
    for p in ("/usr/bin/python3", shutil.which("python3.9")):
        if p and Path(p).exists() and subprocess.run([p, "-c", "import sys; print(sys.version_info[:2])"], capture_output=True, text=True).stdout.strip() == "(3, 9)":
            return p
    return None


class OldPython(unittest.TestCase):
    """Bolt runs explorer.py on the Mac's own Python, 3.9. Newer syntax in one file once took its whole page down."""
    PARTS = ("amd", "calls", "chip", "cpu", "embedded", "gpu", "isa", "launch", "lower", "perf", "rtl", "tt", "studio/recorded")

    def test_starting_needs_no_explorer(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "cpu").mkdir()
            for f in ("explorer.py", "cpu/control.py"):         # nothing else is there to import
                shutil.copy(ROOT / f, Path(d) / f)
            got = subprocess.run([oldest() or sys.executable, str(Path(d) / "explorer.py"), "status", "--json"], env=os.environ | {"KERNEL_EXPLORER_HOME": d}, capture_output=True, text=True, timeout=60)
            self.assertEqual((got.returncode, got.stderr, json.loads(got.stdout)["running"]), (0, "", False))

    @unittest.skipUnless(oldest(), "there is no Python 3.9 here")
    def test_every_file_compiles(self):
        files = [ROOT / "explorer.py", *(f for d in self.PARTS for f in (ROOT / d).rglob("*.py") if not {"tests", "examples", "planted"} & set(f.relative_to(ROOT).parts))]
        self.assertGreater(len(files), 40)
        code = "import sys\nfor f in sys.argv[1:]:\n    try: compile(open(f, encoding='utf-8').read(), f, 'exec')\n    except SyntaxError as e: print(f'{f}:{e.lineno}: {e.msg}')"
        self.assertEqual(subprocess.run([oldest(), "-c", code, *map(str, files)], capture_output=True, text=True, timeout=60).stdout, "")

    @unittest.skipUnless(oldest(), "there is no Python 3.9 here")
    def test_every_page_opens(self):
        with tempfile.TemporaryDirectory() as home, socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = str(s.getsockname()[1])
            s.close()
            go = lambda *a: subprocess.run([oldest(), str(ROOT / "explorer.py"), "--port", port, *a], env=os.environ | {"KERNEL_EXPLORER_HOME": home}, capture_output=True, text=True, timeout=60)  # noqa: E731
            try:
                self.assertEqual(go("start").stdout.strip(), f"http://127.0.0.1:{port}/cpu/")
                key = json.loads((Path(home) / "state.json").read_text())["key"]
                for page in json.loads(go("status", "--json").stdout)["pages"].values():
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}{page.split('#')[0]}", timeout=60) as r:
                        self.assertEqual(r.status, 200, page)
                for page in ("cpu", "tt", "amd", "rtl", "chip", "atlas", "embedded", "launch"):
                    call = {"atlas": "find"}.get(page, "state")
                    req = urllib.request.Request(f"http://127.0.0.1:{port}/{page}/api/{call}", b'{"q": "add"}', {"Content-Type": "application/json", "X-Explorer-Key": key})
                    with urllib.request.urlopen(req, timeout=60) as r:
                        self.assertTrue(json.loads(r.read()), page)
            finally:
                go("stop")

    def test_a_broken_page_is_alone(self):
        def fault():
            raise SyntaxError("unmatched")
        with unittest.mock.patch.dict(server.BROKEN, clear=True), contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(server.part("tt", fault))
            self.assertIn("SyntaxError: unmatched", server.BROKEN["tt"])
            httpd, _ = server.make(0)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                with self.assertRaises(urllib.error.HTTPError) as got:
                    urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_port}/tt/", timeout=60)
                with got.exception as err:
                    self.assertEqual((err.code, b"unmatched" in err.read()), (500, True))
                with urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_port}/cpu/", timeout=60) as r:
                    self.assertEqual(r.status, 200)
            finally:
                httpd.shutdown()
                httpd.server_close()


class Background(unittest.TestCase):
    def test_it_watches_all_code_it_may_load(self):
        """A folder left out would let an update go unnoticed: the explorer would keep running the old code."""
        import control
        got = {str(f.relative_to(ROOT)) for f in control.code()}
        for f in ("explorer.py", "cache/model.py", "chips/book.py", "forensics/forensic.py", "isa/engine.py", "studio/recorded/serve.py"):
            self.assertIn(f, got)
        self.assertEqual([f for f in got if "tests" in Path(f).parts], [])
        ask = ("import sys, json; sys.path.insert(0, 'cpu'); import server, cli; [call({}) for page, name in (('chips', 'about'), ('atlas', 'about')) for call in [server.PAGES[page][1].get(name)] if call];"
               "print(json.dumps(sorted({m.__file__ for m in list(sys.modules.values()) if getattr(m, '__file__', None)})))")
        r = subprocess.run([sys.executable, "-c", ask], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        loaded = {str(Path(f).relative_to(ROOT)) for f in json.loads(r.stdout.splitlines()[-1]) if Path(f).is_relative_to(ROOT)}
        self.assertGreater(len(loaded), 10)
        self.assertEqual(loaded - got, set())
        with tempfile.TemporaryDirectory() as tmp:
            for f in ("new_page/api.py", "new_page/tests/test_api.py", "torchgraph/x.py", ".hidden/x.py"):
                Path(tmp, f).parent.mkdir(parents=True, exist_ok=True)
                Path(tmp, f).touch()
            self.assertEqual([str(f.relative_to(tmp)) for f in control.code(Path(tmp))], ["explorer.py", "new_page/api.py"])

    def test_it_says_when_it_is_older_than_the_code(self):
        """On a port and a state folder of its own, so the explorer someone is using is left alone."""
        with tempfile.TemporaryDirectory() as home, socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = str(s.getsockname()[1])
            s.close()
            go = lambda *a: subprocess.run([sys.executable, str(ROOT / "explorer.py"), "--port", port, *a], env=os.environ | {"KERNEL_EXPLORER_HOME": home}, capture_output=True, text=True, timeout=60)  # noqa: E731
            state = Path(home) / "state.json"
            try:
                first = go("start")
                self.assertEqual((first.stdout.strip(), first.stderr), (f"http://127.0.0.1:{port}/cpu/", ""))
                pid = json.loads(state.read_text())["pid"]
                os.utime(state, (1, 1))                      # as if the code had changed since
                again = go("start")
                self.assertIn("explorer.py restart", again.stderr)
                self.assertEqual(json.loads(state.read_text())["pid"], pid)
                self.assertTrue(json.loads(go("status", "--json").stdout)["outdated"])
                self.assertEqual(go("restart").stdout.strip(), f"http://127.0.0.1:{port}/cpu/")
                self.assertNotEqual(json.loads(state.read_text())["pid"], pid)
                self.assertFalse(json.loads(go("status", "--json").stdout)["outdated"])
            finally:
                pid = json.loads(state.read_text())["pid"]
                self.assertEqual(go("stop").stdout.strip(), "Stopped.")
                self.assertRaises(ProcessLookupError, os.kill, pid, 0)


class Server(unittest.TestCase):
    def test_every_page_lists_the_same_hardware(self):
        root = Path(__file__).resolve().parents[1]
        bars = {str(p.relative_to(root)): re.findall(r'href="(/[a-z]+/)', nav[1])
                for p in sorted(root.glob("*/web/*.html")) if (nav := re.search(r'<nav class="kinds"[^>]*>(.*?)</nav>', p.read_text(), re.S))}
        self.assertGreater(len(bars), 7)
        self.assertEqual([p for p in (str(p.relative_to(root)) for p in sorted(root.glob("*/web/index.html"))) if p not in bars], [], "without the bar there is no way back to the other explorers")
        for page, links in bars.items():
            self.assertEqual(links, bars["cpu/web/index.html"], page)

    @classmethod
    def setUpClass(cls):
        cls.httpd, cls.key = server.make(0)
        cls.port = cls.httpd.server_port
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def ask(self, path, body=None, **headers):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", None if body is None else json.dumps(body).encode(), headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as err:
            with err:
                return err.code, err.read()

    def test_pages(self):
        for page in ("/profile/", "/cpu/", "/timeline/", "/tt/", "/amd/", "/rtl/", "/chip/", "/embedded/", "/forensics/", "/launch/", "/roofline/"):
            code, got = self.ask(page)
            self.assertEqual(code, 200)
            self.assertIn(self.key.encode(), got)
            for asset in re.findall(rb'(?:src|href)="([\w.]+)"', got):
                self.assertEqual(self.ask(page + asset.decode())[0], 200, asset)

    def test_tenstorrent_reports_need_no_simulator(self):
        good, call = {"X-Explorer-Key": self.key}, "/tt/api/"
        code, page = self.ask("/tt/chip.html")
        self.assertEqual(code, 200)
        for asset in re.findall(rb'(?:src|href)="([\w.]+)"', page):
            self.assertEqual(self.ask("/tt/" + asset.decode())[0], 200, asset)
        for r in json.loads(self.ask(call + "reports", {}, **good)[1])["reports"]:
            for run in json.loads(self.ask(call + "programs", {"report": r["report"]}, **good)[1])["programs"]:
                for view in ("grid", "core", "noc", "memory"):
                    code, got = self.ask(call + view, {"report": r["report"], "run": f"@{run['at']}"}, **good)
                    self.assertEqual((code, json.loads(got)["source"]), (200, "recorded"))
        self.assertTrue(json.loads(self.ask(call + "noc", {"report": "noc-allgather"}, **good)[1])["links"])
        for body in ({}, {"report": "nowhere"}, {"report": "blackhole-matmul", "x": "1", "y": 2}, {"report": "blackhole-matmul", "x": 0, "y": 0}):
            self.assertEqual(self.ask(call + "core", body, **good)[0], 422, body)

    def test_compiler_steps(self):
        good = {"X-Explorer-Key": self.key}
        body = {"source": (CPU / "saxpy.c").read_text(), "lang": "c", "compiler": CC, "target": "arm-native", "flags": "-O2", "name": "mine.c"}
        code, got = self.ask("/cpu/api/lower", body, **good)
        got = json.loads(got)
        self.assertEqual((code, got["subject"]["file"], got["forms"][-1]["id"]), (200, "mine.c", "bytes"))
        code, got = self.ask("/cpu/api/lower", body | {"source": body["source"].replace("x[i]", "zz[i]")}, **good)
        self.assertEqual((code, b"mine.c:14:" in got), (422, True), got)

    def test_who_may_call(self):
        self.assertEqual(self.ask("/cpu/api/draft", {"source": "x"})[0], 403)
        good = {"X-Explorer-Key": self.key}
        self.assertEqual(self.ask("/cpu/api/draft", {"source": "x"}, **good)[0], 200)
        self.assertEqual(self.ask("/cpu/api/draft", {"source": "x"}, Origin="https://example.com", **good)[0], 403)
        self.assertEqual(self.ask("/cpu/", None, Host="evil.example")[0], 403)
        self.assertEqual(self.ask("/tt/api/run", {"source": 3}, **good)[0], 422)
        self.assertEqual(self.ask("/amd/api/compile", {"source": 3}, **good)[0], 422)
        for path in ("/tt/../ttcore.py", "/tt/%2e%2e/ttcore.py", "/cpu/..%2fserver.py", "/amd/../amdcore.py"):
            self.assertNotEqual(self.ask(path)[0], 200, path)


if __name__ == "__main__":
    unittest.main()
