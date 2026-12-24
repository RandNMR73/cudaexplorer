"""The embedded explorer. `python3 embedded/tests/test_boards.py Listing Boards Steps` is quick; Emulator starts QEMU many times.

Parts that need Homebrew's LLVM, QEMU or a linker are skipped without them.
"""
import json
import os
import shutil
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
            self.assertEqual(got, {k: b[k] for k in cli.SHARED}, "run python3 explorer.py embedded chips")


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
        self.assertEqual((t["most"], t["text_cycles"]), (None, f"at least {e.tidy(round(t['model']))}"))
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
        self.assertEqual([r["board"] for r in rows[len(known):]], ["pico2", "pico"], "lower bounds come last")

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
            b, p = e.board("pico"), e.core.plan(source)
            with tempfile.TemporaryDirectory(prefix="emb-") as tmp:
                lengths = emrun._link(b, "-O1", tmp, source, p, 4, "kernel", "c")
                raw, _, _ = emrun._go(b, tmp, emrun.emulator(b), b"".join(emrun.fill("uint32_t", n, i + 1) for i, n in enumerate(lengths)), 20)
                self.assertEqual(emrun._outputs(p, lengths, raw)[0][:4], (7).to_bytes(4, "little"))
        finally:
            shutil.rmtree(secret)


class Helpers(unittest.TestCase):
    def test_page_script_parses(self):
        node = shutil.which("node", path="/opt/homebrew/bin:/usr/local/bin:/usr/bin")
        if not node:
            self.skipTest("no node")
        self.assertEqual(subprocess.run([node, "--check", str(ROOT / "embedded/web/app.js")], capture_output=True).returncode, 0)

    def test_buffers_match_the_mac(self):
        """fill() here and in cpu/harness.h must make the same bits: the copy kernel's output on this Mac is the input."""
        for kind in ("float", "double", "int32_t", "uint8_t", "int64_t"):
            source = f"#include <stddef.h>\n#include <stdint.h>\nvoid kernel(size_t n, const {kind} *restrict x, {kind} *restrict y) {{ for (size_t i = 0; i < n; i++) y[i] = x[i]; }}\n"
            p = e.core.plan(source)
            self.assertEqual(emrun.on_this_mac(source, p, 100, "-O1", "c"), emrun.fill(kind, 100, 1), kind)

    def test_soft_library(self):
        """runtime/soft.c gives this Mac's own bits, on edge cases and a few million random numbers."""
        with tempfile.TemporaryDirectory() as tmp:
            exe = os.path.join(tmp, "t")
            subprocess.run(["/usr/bin/clang", "-O2", "-w", str(HERE / "soft_test.c"), "-o", exe], check=True)
            self.assertEqual(subprocess.run([exe], capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
