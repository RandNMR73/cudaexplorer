"""The embedded explorer. `python3 embedded/tests/test_boards.py Listing Boards Steps` is quick; Emulator starts QEMU many times.

Parts that need Homebrew's LLVM, QEMU or a linker are skipped without them.
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "embedded"), str(ROOT / "cpu"), str(ROOT / "lower")]
import emapi  # noqa: E402
import emcore as e  # noqa: E402
import emrun  # noqa: E402

LLVM = (e.core.LLVM / "clang").exists()
EXAMPLES = {f.stem: f.read_text() for f in (ROOT / "embedded/examples").glob("*.c")}
SUM = "#include <stddef.h>\n#include <stdint.h>\nvoid kernel(size_t n, const uint32_t *restrict x, uint32_t *restrict y) {\n  for (size_t i = 0; i < n; i++) y[i] = x[i] + 1;\n}\n"


class Boards(unittest.TestCase):
    def test_files_are_right(self):
        files = {f.stem for f in (ROOT / "embedded/boards").glob("*.json")}
        self.assertEqual(files, set(e.boards()))
        for ident, b in e.boards().items():
            self.assertEqual(e.problems(b), [], ident)
            self.assertTrue(b["timing"]["source"] and (b["code"]["runs"] == "memory" or b["code"]["source"]), ident)
            self.assertTrue(all(len(x["source"]) > 12 for x in b["facts"]), ident)

    def test_mistakes_are_named(self):
        b = json.loads(json.dumps(e.board("pico")))
        b["facts"][0]["source"] = ""
        b["facts"].append({"unit": "nowhere", "name": "x", "value": None, "unit_of": "", "kind": "unknown", "source": "s", "note": ""})
        text = "; ".join(e.problems(b))
        for want in ("needs a kind and a source", "there is no such unit", "says why"):
            self.assertIn(want, text)
        with self.assertRaisesRegex(e.Refused, "There is no board"):
            e.board("toaster")

    def test_shared_copies_are_current(self):
        """chips/*.json is written by `python3 explorer.py embedded chips`."""
        import cli
        for ident, b in e.boards().items():
            got = json.loads((ROOT / "chips" / f"{ident}.json").read_text())
            self.assertEqual(got, cli.shared(b), "run python3 explorer.py embedded chips")


class Inside(unittest.TestCase):
    """The memory levels and the parts of the core, in the shared formats. Those formats have checkers of their own, on the branches that hold them."""

    def values(self, x):
        for k, v in x.items():
            if isinstance(v, dict) and "kind" in v:
                yield k, v
                for o in v.get("others", ()):
                    yield k, o

    def test_every_number_has_a_source(self):
        for ident, b in e.boards().items():
            got = e.inside(b)
            for x in got["memory"] + got["pipeline"] + got["work"]:
                for k, v in [*self.values(x), *(("case", c) for c in x.get("cases", ()) if "note" in c)]:
                    if any(h in v["source"] for h in ("forum.", "semiaccurate", "tomshardware", "androidauthority")):
                        self.assertTrue(v.get("weak") and v.get("by"), (ident, x["id"], k, "the press and forums are weak sources"))
                for k, v in self.values(x):
                    self.assertTrue(v["source"].startswith("https://"), (ident, x["id"], k))
                    self.assertIn(v["kind"], ("documented", "modelled", "unknown"), "nothing here was measured on a board of ours")
                    self.assertEqual(v["value"] is None, v["kind"] == "unknown", (ident, x["id"], k))
                    self.assertTrue(v["value"] is not None or v.get("note"), (ident, x["id"], k, "says why it isn't known"))
                for c in x.get("cases", ()):
                    self.assertTrue(c["says"] in ("joined", "removed", "kept", "unknown") and c["source"].startswith("https://"), (ident, x["id"]))

    def test_the_drawing_holds_together(self):
        for ident, b in e.boards().items():
            got = e.inside(b)
            levels, parts = {x["id"]: x for x in got["memory"]}, {x["id"]: x for x in got["pipeline"]}
            self.assertTrue(all(x.get("next") is None or x["next"] in levels for x in levels.values()), ident)
            self.assertTrue(set(got.get("start", {}).values()) <= set(levels), ident)
            self.assertTrue(all(n in parts for x in parts.values() for n in x.get("next") or ()), ident)
            self.assertEqual({x["stage"] for x in parts.values()}, {"front", "middle", "back", "end"}, ident)
            self.assertTrue({x["kind"] for x in levels.values()} >= {"main"} and all(x.get("name") for x in [*levels.values(), *parts.values()]), ident)

    def test_facts_and_levels_agree(self):
        """A board's cache sizes stand in two places, for two pages."""
        scale = {"bytes": 1, "KB": 1024, "MB": 1 << 20, "GB": 1 << 30}
        for ident, b in e.boards().items():
            levels = {x["id"]: x for x in e.inside(b)["memory"]}
            for unit in ("l1i", "l1d", "l2", "l3", "xip"):
                fact, level = e.value(b, unit, "size"), levels.get(unit, {}).get("size")
                if fact and level:
                    self.assertEqual(fact, level["value"] * scale[level["unit"]], (ident, unit))

    def test_where_there_is_no_cache(self):
        for ident in ("pico", "pico2", "pico2-riscv", "stm32f407"):
            self.assertTrue(any("no cache" in x or "no data cache" in x for x in e.inside(e.board(ident))["notes"]), ident)


@unittest.skipUnless(LLVM, "no Homebrew LLVM")
class Listing(unittest.TestCase):
    def test_every_board_builds_every_example(self):
        for ident in e.boards():
            for name, source in EXAMPLES.items():
                got = e.compile_kernel(source, ident)
                self.assertTrue(got["ok"], (ident, name))
                rows = [r for r in got["rows"] if "text" in r]
                self.assertTrue(all("at" in r for r in rows), (ident, name, "each instruction has its address"))
                self.assertTrue(any(r["line"] for r in rows) and got["loops"], (ident, name))
                self.assertGreater(got["memory"]["code"], 0)
                self.assertIn("kernel", got["memory"]["stack"])

    def test_cplusplus_and_errors(self):
        got = e.compile_kernel("#include <stddef.h>\nvoid kernel(size_t n, const float *x, float *y) { for (size_t i = 0; i < n; i++) y[i] = 2 * x[i]; }\n", "pico2-riscv", lang="c++")
        self.assertEqual(got["functions"][0]["name"], "kernel")
        bad = e.compile_kernel(SUM.replace("+ 1", "+ q"), "pico")
        self.assertEqual((bad["ok"], bad["problems"][0]["line"]), (False, 4))
        with self.assertRaises(e.Refused):
            e.compile_kernel(SUM, "pico", "-O2 -fplugin=x")

    def test_what_costs_more_than_it_looks(self):
        sorts = lambda name, board: [x["sort"] for x in e.compile_kernel(EXAMPLES[name], board)["notes"]]  # noqa: E731
        self.assertEqual(sorts("fir_float", "pico"), ["float"])
        self.assertEqual(sorts("fir_float", "pico2"), [])
        self.assertEqual(sorts("divide", "pico"), ["divide"])
        self.assertEqual(sorts("divide", "stm32f407"), [])
        self.assertEqual(sorts("energy64", "pico"), ["long"])
        self.assertEqual(sorts("unaligned", "pico"), ["unaligned"])
        self.assertEqual(sorts("unaligned", "teensy41"), [])
        for name in ("__aeabi_fmul", "__muldf3", "__aeabi_uidivmod", "__aeabi_lmul", "sqrtf"):
            self.assertTrue(e.helper(name), name)
        for name in ("kernel", "memory_pool", None):
            self.assertIsNone(e.helper(name))

    def test_documented_time_adds_up(self):
        """A loop short enough to add up by hand from Arm's table 3-1: ldr 2, adds 1, str 2, adds 1, subs 1, bne taken 2."""
        b = e.board("pico")
        rows = [{"label": ".LBB0_1"}] + [{"text": t, "op": t.split("\t")[0], "line": 1, "vec": None} for t in
                                         ("ldr\tr3, [r1]", "adds\tr3, r3, #1", "str\tr3, [r2]", "adds\tr1, r1, #4", "subs\tr0, r0, #1", "bne\t.LBB0_1")]
        built = {"rows": rows, "loops": [{"start": 0, "end": 6}]}
        t = e.timing(b, built)
        self.assertEqual((t["kind"], t["cycles"], t["most"], t["complete"], t["text_cycles"]), ("documented", 9, 9, True, "9"))
        rows.insert(1, {"text": "bl\t__aeabi_fadd", "op": "bl", "line": 1, "vec": None})
        t = e.timing(b, {"rows": rows, "loops": [{"start": 0, "end": 7}]})
        self.assertEqual((t["complete"], t["most"], t["call_count"]), (False, None, 1))
        self.assertTrue(t["text_cycles"].startswith("at least "), "a time without its calls is a lower bound")
        self.assertIn("__aeabi_fadd", t["text"])

    def test_borrowed_tables_say_so(self):
        for ident in ("pi4", "pi5", "pico2"):
            t = e.timing(e.board(ident), e.compile_kernel(SUM, ident))
            self.assertEqual((t["kind"], t["own"]), ("modelled", False))
            self.assertTrue(t["warn"])
        with self.assertRaisesRegex(e.Refused, "can't see inside a call"):
            e.timing(e.board("stm32f407"), e.compile_kernel(EXAMPLES["fir_float"].replace("float", "double"), "stm32f407"))

    def test_too_cheap_a_divide_is_named(self):
        """LLVM 23's Cortex-M4 table starts a divide every cycle; Arm's manual says 2 to 12."""
        built = e.compile_kernel(EXAMPLES["divide"], "stm32f407")
        t, n = e.timing(e.board("stm32f407"), built), sum(r.get("op", "").startswith("udiv") for r in built["rows"][built["loops"][0]["start"]:built["loops"][0]["end"] + 1])
        self.assertEqual((t["cycles"], t["most"]), (round(t["model"] + n), round(t["model"] + 11 * n)), "the headline has Arm's 2 to 12 cycles in it")
        self.assertIn("2 to 12 cycles each", t["low"][0]["text"])
        t = e.timing(e.board("pico2"), e.compile_kernel(EXAMPLES["divide"], "pico2"))
        self.assertIn("2 to 11 cycles each", t["low"][0]["text"])
        self.assertEqual(e.timing(e.board("stm32f407"), e.compile_kernel(SUM, "stm32f407"))["low"], [])

    def test_elements(self):
        """The compiler's own count of source iterations in one pass, and asking for it changes no code."""
        for ident, factor in (("pico2-riscv", 1), ("pico", 4), ("pi5", 4)):
            t = e.timing(e.board(ident), e.compile_kernel(EXAMPLES["divide"], ident))
            self.assertEqual((t["elements"], t["each"]), (factor, round(t["cycles"] / factor, 2)))
        self.assertEqual(e.compile_kernel(EXAMPLES["fir_float"], "pico")["loops"][0]["elements"], 64)
        self.assertEqual(e.compile_kernel(SUM, "pico", "-O1")["loops"][0]["elements"], 1)
        self.assertEqual([e.stands_for(d) for d in (0, 1, 2)], [1, 1, 1])
        for ident, b in e.boards().items():
            code = []
            with tempfile.TemporaryDirectory() as tmp:
                Path(tmp, "k.c").write_text(EXAMPLES["fir_q15"])
                for more in ([], ["-fdebug-info-for-profiling"]):
                    subprocess.run([*e.command(b, "c", b["build"]["opt"]), "-g1", *more, "-c", "k.c", "-o", "k.o"], cwd=tmp, check=True)
                    subprocess.run([e.tool("llvm-objcopy"), "-O", "binary", "--only-section=.text*", "k.o", "k.bin"], cwd=tmp, check=True)
                    code.append(Path(tmp, "k.bin").read_bytes())
            self.assertTrue(code[0] and code[0] == code[1], ident)

    def test_every_board_is_sorted(self):
        rows = emapi.compare({"source": EXAMPLES["divide"], "lang": "c"})["rows"]
        known = [r["timing"]["each"] for r in rows if r.get("timing") and r["timing"]["each_most"]]
        self.assertEqual(known, sorted(known))
        self.assertEqual([r["board"] for r in rows[len(known):]], ["pico"], "lower bounds come last")

    def test_any_function(self):
        node = "struct node { int v; struct node *next; };\nint total(const struct node *l) { int t = 0; while (l) { t += l->v; l = l->next; } return t; }\n"
        for ident in e.boards():
            got = e.compile_kernel(node, ident)
            t = e.timing(e.board(ident), got)
            self.assertEqual((got["function"], got["loops"][0]["function"], t["whole"]), ("total", "total", False), ident)
            self.assertIn("total, line 2. Made up: l[256].", got["plan"]["says"])
        got = e.compile_kernel("int sq(int x) { return x * x; }", "pico")
        t = e.timing(e.board("pico"), got)
        self.assertTrue(t["whole"] and got["loops"][0]["elements"] is None and t["text_each"] is None)
        got = e.compile_kernel("namespace dsp { static float half(float x) { return x / 2; } }", "pico2", lang="c++")
        self.assertEqual(got["functions"][0]["name"], "half")

    def test_a_reason_is_given_once(self):
        """What is wrong with the file is no news nine times."""
        for source, want in (("int f(int x) { return y; }", "undeclared identifier"), ("void f(int *x, int (*g)(int)) { *x = g(1); }", "make up a function"), ("int f(int x) { return x; }\nint g(int x) { return x; }", "FILE:FUNCTION: f, g")):
            with self.assertRaisesRegex(e.Refused, want) as got:
                emapi.compare({"source": source, "lang": "c"})
            self.assertEqual(str(got.exception).count(want), 1)
        self.assertEqual(emapi.compile_({"source": "int f(int x) { return x; }\nint g(int x) { return x; }"})["choose"], ["f", "g"])

    def test_flash(self):
        got = e.compile_kernel(SUM, "stm32f407")["flash"]
        self.assertEqual((got["kind"], got["width"], got["cycles"]), ("modelled", 16, 5))
        self.assertEqual(got["loop"]["worst"], got["loop"]["reads"] * 5)
        self.assertIsNone(e.compile_kernel(SUM, "pi5")["flash"])
        self.assertIn("RAM", e.compile_kernel(SUM, "teensy41")["flash"]["text"])
        ram = SUM.replace("void kernel", '__attribute__((section(".time_critical.k"))) void kernel')
        self.assertIn("from RAM", e.compile_kernel(ram, "pico")["flash"]["text"])

    def test_command_line(self):
        r = subprocess.run([sys.executable, str(ROOT / "explorer.py"), "embedded", str(ROOT / "embedded/examples/divide.c"), "--board", "pico", "--no-run", "--json"], capture_output=True, text=True)
        got = json.loads(r.stdout)
        self.assertEqual((r.returncode, got["timing"]["kind"], got["run_error"]), (0, "documented", "You asked for no run."))
        r = subprocess.run([sys.executable, str(ROOT / "explorer.py"), "embedded", str(ROOT / "embedded/examples/divide.c"), "--all"], capture_output=True, text=True)
        self.assertTrue(all(x in r.stdout for x in e.boards()))
        self.assertTrue(r.stdout.startswith("kernel, line "))
        for ident in e.boards():
            for what in ("memory", "core"):
                r = subprocess.run([sys.executable, str(ROOT / "explorer.py"), "embedded", what, ident], capture_output=True, text=True)
                self.assertEqual((r.returncode, "https://" in r.stdout), (0, True), r.stderr)


@unittest.skipUnless(LLVM, "no Homebrew LLVM")
class Steps(unittest.TestCase):
    def test_forms(self):
        import lowering
        for ident in ("pico", "pico2-riscv", "pi5"):
            got = emapi.lower({"source": EXAMPLES["divide"], "board": ident, "lang": "c", "flags": None})
            self.assertEqual(lowering.problems(got) if hasattr(lowering, "problems") else [], [], ident)
            self.assertEqual([f["id"] for f in got["forms"]][:4], ["source", "preprocessed", "ast", "ir"])
            self.assertEqual(got["forms"][-1]["id"], "bytes")
            self.assertTrue(any(x["from"] == "asm" and x["to"] == "bytes" for x in got["links"]), ident)
            self.assertTrue(got["missing"])


def can_run():
    return LLVM and e.linker() and shutil.which("qemu-system-arm", path="/opt/homebrew/bin:/usr/local/bin:/usr/bin")


class Log(unittest.TestCase):
    def test_an_interrupted_instruction_counts_once(self):
        """Lines QEMU 11.2 wrote when it was paused while it logged: the instruction at 7e0 was logged twice and ran once."""
        line = "Trace 0: 0x300014480 [00800408/00000000080007e0/00000010/ff020201] kernel\n"
        stop = "Stopped execution of TB chain before 0x300014480 [00000000080007e0] kernel\n"
        self.assertEqual(emrun.ran([line, stop, line, line.replace("7e0/", "7e4/")]), {0x80007e0: 1, 0x80007e4: 1})


@unittest.skipUnless(can_run(), "no QEMU, or no linker for these chips")
class Emulator(unittest.TestCase):
    def test_every_board_is_right(self):
        for ident, b in e.boards().items():
            for name, source in EXAMPLES.items():
                got = emrun.run(source, ident)
                self.assertTrue(got["mac"]["ok"], (ident, name, got["mac"]))
                self.assertEqual((got["kind"], got["ran"]["kind"]), ("simulated", "simulated"))
                self.assertGreater(got["ran"]["kernel"], 0)
                self.assertEqual(bool(got["ran"]["library"]), any(x["sort"] in ("float", "divide", "long") for x in e.compile_kernel(source, ident)["notes"]), (ident, name))
                self.assertFalse({"seconds", "cycles", "time"} & set(got) | {"seconds", "cycles", "time"} & set(got["ran"]), "never a time")

    def test_code_placed_in_ram(self):
        got = emrun.run(SUM.replace("void kernel", '__attribute__((section(".RamFunc"), noinline)) void kernel'), "stm32f407")
        self.assertTrue(got["mac"]["ok"] and got["ran"]["kernel"] > 0)

    def test_counts_are_exact(self):
        """The loop's instructions times its passes, and a few around it."""
        source = "//@ n = 40\n" + SUM
        built = e.compile_kernel(source, "pico", "-O1")
        loop = built["loops"][0]
        got = emrun.run(source, "pico", "-O1")["ran"]
        self.assertEqual(got["n"], 40)
        inside = sum(v for k, v in got["rows"]["kernel"].items() if any(r.get("at") == k for r in built["rows"][loop["start"]:loop["end"] + 1]))
        self.assertEqual(inside, 40 * loop["instructions"])

    def test_elements_against_what_ran(self):
        """Passes of each inner loop times the elements each does, against the source's own count at n = 64."""
        for ident in e.boards():
            for name, each in (("divide", 1), ("unaligned", 1), ("energy64", 1), ("fir_float", 16), ("fir_q15", 16)):
                built = e.compile_kernel(EXAMPLES[name], ident)
                got = emrun.share(EXAMPLES[name], ident, rows=True)
                ran, total = got["rows"]["kernel"], 0
                for x in built["loops"]:
                    if x["inner"] and x["function"] == "kernel":
                        passes = max(ran.get(r["at"], 0) for r in built["rows"][x["start"]:x["end"] + 1] if r.get("at") is not None)      # the last pass can leave before the closing branch
                        total += passes * x["elements"]
                self.assertEqual(total, each * got["n"], (ident, name))

    def test_any_function(self):
        """Lists, text, a struct by value, 64-bit numbers and a returned pointer, on a core of each kind."""
        for source in ("struct node { int v; struct node *next; };\nstruct node *turn(struct node *l) { struct node *p = 0; while (l) { struct node *n = l->next; l->next = p; p = l; l = n; } return p; }",
                       "#include <string.h>\nsize_t words(const char *s) { size_t n = 0; for (size_t i = 0; i < strlen(s); i++) n += s[i] == ' '; return n; }",
                       "typedef struct { double re, im; } cx; cx mul(cx a, cx b) { cx r = { a.re * b.re - a.im * b.im, a.re * b.im + a.im * b.re }; return r; }",
                       "long long sum(const long long *x, unsigned count) { long long t = 0; while (count--) t += *x++ / 3; return t; }"):
            for ident in ("pico", "pico2-riscv", "teensy41", "pi5"):
                got = emrun.run(source, ident)
                self.assertTrue(got["mac"]["ok"], (ident, source, got["mac"]))
                self.assertGreater(got["ran"]["kernel"], 0)

    def test_what_only_the_chip_can_do(self):
        got = emrun.run("void f(int count) { while (count--) *(volatile unsigned *)0x40014000 = 1; }", "pico")
        self.assertIsNone(got["mac"]["ok"])
        self.assertIn("0x40014000", got["mac"]["why"])
        with self.assertRaisesRegex(e.Refused, "f needs printf, which"):
            emrun.run('#include <stdio.h>\nvoid f(int x) { printf("%d", x); }', "pico")

    def test_wrong_results_are_found(self):
        source = SUM.replace("x[i] + 1", "x[i] + sizeof(void *)")
        self.assertFalse(emrun.run(source, "pico")["mac"]["ok"])

    def test_faults_and_limits(self):
        odd = SUM.replace("x[i] + 1", "*(volatile const uint32_t *)((const char *)x + 4 * i + 1)")
        with self.assertRaisesRegex(e.Refused, r"at line \d+.*(isn't aligned|bad address)"):
            emrun.run(odd, "pico")
        with self.assertRaisesRegex(e.Refused, "still running"):
            was, emrun_go = 20, emrun._go
            try:
                emrun._go = lambda b, tmp, program, inputs, timeout, trace=None: emrun_go(b, tmp, program, inputs, 2, trace)
                emrun.run(SUM.replace("y[i] = x[i] + 1", "{ volatile int k = 1; while (k) {} }"), "pico")
            finally:
                emrun._go = emrun_go
        big = emrun.run("//@ n = 1000000\n" + SUM, "pico")
        self.assertLess(big["n"], 1000000)
        self.assertIn("needs more memory", big["notes"][0])

    def test_it_is_boxed_in(self):
        """The program inside can ask the emulator to open any file. The sandbox answers no."""
        secret = Path(tempfile.mkdtemp(dir=Path.home() / ".cache" if (Path.home() / ".cache").is_dir() else Path.home()))
        try:
            (secret / "a.txt").write_text("private")
            source = SUM.replace("void kernel", f'''static int sys(int op, void *p) {{ register int a __asm__("r0") = op; register void *b __asm__("r1") = p; __asm__ volatile("bkpt 0xab" : "+r"(a) : "r"(b) : "memory"); return a; }}
void kernel''').replace("for (size_t", f'''static const char path[] = "{secret}/a.txt"; uint32_t ask[3] = {{(uint32_t)(uintptr_t)path, 0, sizeof path - 1}}; uint32_t got = sys(1, ask) == -1 ? 7 : 9;
  for (size_t''').replace("x[i] + 1", "got")
            b, p = e.board("pico"), e.plan("//@ x = n\n//@ y = n\n" + source, e.board("pico"), "-O1")
            with tempfile.TemporaryDirectory(prefix="emb-") as tmp:
                emrun._link(b, "-O1", tmp, p)
                raw, _ = emrun._dumped(emrun._go(b, tmp, emrun.emulator(b), e.callplan.packed(p, e.callplan.sized(p, 4)) + b"t", 20)[0])
                left = [v for k, v in struct.iter_unpack("<cq", raw) if k == b"i"]
                self.assertEqual(set(left), {7})
        finally:
            shutil.rmtree(secret)


class Helpers(unittest.TestCase):
    def test_page_script_parses(self):
        node = shutil.which("node", path="/opt/homebrew/bin:/usr/local/bin:/usr/bin")
        if not node:
            self.skipTest("no node")
        self.assertEqual(subprocess.run([node, "--check", str(ROOT / "embedded/web/app.js")], capture_output=True).returncode, 0)

    def test_soft_library(self):
        """runtime/soft.c gives this Mac's own bits, on edge cases and a few million random numbers."""
        with tempfile.TemporaryDirectory() as tmp:
            exe = os.path.join(tmp, "t")
            subprocess.run(["/usr/bin/clang", "-O2", "-w", str(HERE / "soft_test.c"), "-o", exe], check=True)
            self.assertEqual(subprocess.run([exe], capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
