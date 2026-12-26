"""The chips by name: python3 -m unittest explorer_tests/test_chips.py   (about a minute, most of it emulators)

Builds and models real kernels for every chip in cpu/processors, then runs some in Bochs, QEMU and Rosetta 2 and compares them with this Mac.
A test whose emulator isn't installed is skipped.
"""
import contextlib
import io
import json
import struct
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "cpu")]
import across  # noqa: E402
import catalog  # noqa: E402
import cli  # noqa: E402
import core  # noqa: E402
import emulate  # noqa: E402

CPU = ROOT / "cpu/examples"
BREW = core.tools()["compilers"].get("clang", {}).get("path") == str(core.LLVM / "clang")
SAXPY = (CPU / "saxpy.c").read_text()


def able(ident):
    return unittest.skipUnless(BREW and core.TARGETS[ident]["runs"], f"nothing here runs {ident}")


class Data(unittest.TestCase):
    """The data files hang together, so a chip added by hand is caught here and not on the page."""

    def test_every_chip_is_whole(self):
        for k, c in catalog.CHIPS.items():
            self.assertLessEqual({"id", "name", "maker", "arch", "cpu", "flags", "vector", "bits", "runs_in"}, set(c), k)
            self.assertTrue(c["runs_in"] and all(catalog.RUNNERS[r]["arch"] == c["arch"] for r in c["runs_in"]), k)
            self.assertIn(c["cpu"], catalog.MADE["chips"][c["arch"]], f"{k}: run python3 cpu/processors/tables.py")
            self.assertEqual(core.check_flags(" ".join(c["flags"])), c["flags"])
        self.assertEqual(catalog.MADE["chips"]["arm64"]["apple-m3"]["table"], "Cyclone (Apple A7, 2013)", "run python3 cpu/processors/tables.py")

    def test_a_scheduler_takes_only_what_its_units_can_do(self):
        for name in ("zen4", "zen5", "sapphire-rapids", "granite-rapids", "neoverse-v2", "apple_m1", "apple_m2", "apple_m4"):
            chip = json.loads((ROOT / f"chips/{name}.json").read_text())
            units = {p["id"]: set(p["takes"]) for p in chip["pipeline"] if p["kind_of"] == "unit"}
            queues = [p for p in chip["pipeline"] if p.get("held") == ["renamed", "issued"]]
            self.assertTrue(queues, name)
            for q in queues:                                # an op waits in one of them for good, so one of its own units must take it
                self.assertLessEqual(set(q["takes"]), set().union(*(units[u] for u in q["next"])), f"{name}: {q['id']}")
            self.assertEqual({u for q in chip["pipeline"] if q["kind_of"] == "queue" for u in q.get("next", [])} & set(units), set(units), f"{name}: a unit that nothing feeds")

    def test_a_borrowed_table_is_said_in_the_chip_file(self):
        for name, whose in (("zen5", "Zen 4's"), ("granite-rapids", "Sapphire Rapids'")):
            chip = json.loads((ROOT / f"chips/{name}.json").read_text())
            self.assertFalse(core.TARGETS[name]["own"])
            self.assertIn(f"has no timing table for this chip and uses {whose}", chip["about"])
            self.assertNotIn("llvm-mca", json.dumps(chip["work"]))

    def test_whose_table_each_chip_uses(self):
        own = lambda k: (core.TARGETS[k]["own"], core.TARGETS[k]["table"])  # noqa: E731
        self.assertEqual(own("zen4"), (True, "AMD Zen 4"))
        self.assertEqual(own("zen5"), (False, "AMD Zen 4"))
        self.assertEqual(own("granite-rapids"), (False, "Intel Sapphire Rapids"))
        self.assertEqual(own("grace"), (True, "Neoverse V2"))            # the same core under another name
        self.assertEqual(own("veyron-v1"), (False, None))
        for k in catalog.CHIPS:
            self.assertEqual(bool(core.TARGETS[k]["warn"]), not core.TARGETS[k]["own"] or "doubt" in core.TARGETS[k], k)

    def test_the_labels_from_before_stay(self):
        by = {m["id"]: m for rows in core.MODELS.values() for m in rows}
        self.assertEqual((by["znver5"]["table"], by["apple-m3"]["table"]), ("Zen 4", "Cyclone (Apple A7, 2013)"))
        self.assertIn("Zen 4 table", by["znver5"]["warn"])
        self.assertEqual(len(by), sum(map(len, core.MODELS.values())))

    @unittest.skipUnless(BREW, "needs Homebrew's LLVM")
    def test_chips_with_one_table_get_one_answer(self):
        """llvm-mca agrees with what tables.py read out of the library: a borrowed table answers exactly as its owner does."""
        text = "vmovups (%rsi), %ymm0\nvfmadd213ps (%rdx), %ymm1, %ymm0\nvmovups %ymm0, (%rdx)\nvdivps %ymm1, %ymm0, %ymm3\n"
        ask = lambda cpu: subprocess.run([core.LLVM / "llvm-mca", "-mtriple=x86_64", f"-mcpu={cpu}"], input=text, capture_output=True, text=True, check=True).stdout  # noqa: E731
        said = {cpu: ask(cpu) for cpu in catalog.MADE["chips"]["x86_64"]}
        for cpu, x in catalog.MADE["chips"]["x86_64"].items():
            self.assertEqual(said[cpu], said[x["of"]], cpu)
        self.assertEqual(len(set(said.values())), len({x["of"] for x in catalog.MADE["chips"]["x86_64"].values()}))


@unittest.skipUnless(BREW, "needs Homebrew's LLVM")
class Compare(unittest.TestCase):
    def test_every_chip_builds_and_says_where_its_number_is_from(self):
        got = across.table(SAXPY)
        self.assertEqual([r["id"] for r in got["rows"]], list(catalog.CHIPS))
        for r in got["rows"]:
            self.assertNotIn("error", r, r["id"])
            self.assertEqual(r["timing"]["kind"], "modelled")
            self.assertEqual("per_element" in r["timing"], r["id"] != "veyron-v1", r["id"])
        by = {r["id"]: r for r in got["rows"]}
        self.assertEqual((by["zen4"]["elements"], by["zen4"]["vector"]["bits"]), (64, 512))
        self.assertEqual((by["sapphire-rapids"]["vector"]["bits"], by["sapphire-rapids-512"]["vector"]["bits"], by["sapphire-rapids-512"]["elements"]), (256, 512, 64))
        self.assertIn("without any drop in clock speed", by["sapphire-rapids-512"]["note"])
        self.assertEqual((by["neoverse-v1"]["elements"], by["a64fx"]["elements"], by["sifive-x280"]["elements"]), (16, 64, 32))       # these grow with the chip's vectors

    def test_a_loop_the_compiler_left_scalar(self):
        rows = {r["id"]: r for r in across.table((CPU / "dot.c").read_text(), ["zen4", "zen1"])["rows"]}
        self.assertEqual((rows["zen4"]["elements"], rows["zen4"]["vector"]["bits"]), (8, 0))
        self.assertGreater(rows["zen4"]["timing"]["per_element"], 3)            # each addition waits for the last

    def test_the_command(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["across", str(CPU / "saxpy.c"), "--chip", "amd", "--json"]), 0)
        self.assertEqual({r["maker"] for r in json.loads(out.getvalue())["rows"]}, {"AMD"})
        with self.assertRaisesRegex(SystemExit, "no chip zen9"):
            cli.main(["across", str(CPU / "saxpy.c"), "--chip", "zen9"])


@unittest.skipUnless(BREW, "needs Homebrew's LLVM")
class Places(unittest.TestCase):
    """What a build uses decides where it may run."""

    def used(self, name, target, flags="-O3"):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            return emulate.uses(emulate._asm(tmp, (CPU / name).read_text(), "clang", target, flags, "c"))

    def test_zen_builds_fit_the_bochs_model(self):
        for name in ("saxpy.c", "dot.c", "gemm.c", "int8_dot.c"):
            for target in ("zen4", "zen5"):
                used = self.used(name, target)
                self.assertTrue({"avx512f", "avx"} & set(used), (name, target))
                self.assertEqual(emulate.lacks("bochs-sapphire-rapids", used), {}, (name, target))

    def test_what_a_place_lacks_is_named(self):
        self.assertIn("avx512f", emulate.lacks("rosetta", self.used("saxpy.c", "zen4")))
        source = "#include <immintrin.h>\n#include <stddef.h>\nvoid kernel(size_t n, int *y) { __mmask16 a, b; _mm512_2intersect_epi32(_mm512_loadu_si512(y), _mm512_set1_epi32(3), &a, &b); y[0] = a + b; }"
        with self.assertRaisesRegex(core.Refused, "avx512vp2intersect"):
            emulate.choose(source, core.plan(source), "clang", "zen5", "-O3", "c")

    def test_a_call_into_the_system_is_named(self):
        source = "#include <math.h>\n#include <stddef.h>\nvoid kernel(size_t n, float *y) { for (size_t i = 0; i < n; i++) y[i] = sinf(y[i]); }"
        with self.assertRaisesRegex(core.Refused, "calls sinf"):
            core.run(source, "neoverse-n1", n=64)


@unittest.skipUnless(BREW, "needs Homebrew's LLVM")
class Steps(unittest.TestCase):
    def test_riscv_goes_down_to_bytes(self):
        import lower
        got = {f["id"]: f for f in lower.compiled(SAXPY, "clang", "sifive-x280")["forms"]}
        self.assertEqual((got["asm"]["origin"], got["bytes"]["origin"]), ("emitted", "decoded"))
        self.assertIn("vfmacc.vf", got["asm"]["text"])
        self.assertRegex(got["bytes"]["text"], r"beqz\s+a0, \.LBB")            # and not address 0, which the file holds until it is linked
        self.assertNotIn("R_RISCV", got["bytes"]["text"])


@unittest.skipUnless(BREW, "needs Homebrew's LLVM")
class CloseUp(unittest.TestCase):
    def test_the_command_uses_the_chip_it_built_for(self):
        for target, label in (("sifive-p670", "SiFive P670"), ("zen4", "AMD Zen 4"), ("neoverse-v2", "Neoverse V2")):
            r = subprocess.run([sys.executable, "explorer.py", "cycles", "cpu/examples/saxpy.c", "--target", target], cwd=ROOT, capture_output=True, text=True)
            self.assertIn(label, r.stdout, r.stderr)

    """Cycle by cycle and the memory map, on builds for chips this Mac isn't."""

    def test_a_riscv_loop_says_what_it_waited_for(self):
        import cycles
        import deep
        built = deep.listing(SAXPY, target="sifive-p670")
        loop = deep.loops_of(built)[0]
        got = cycles.look(built, loop["start"], loop["end"], "sifive-p670")
        said = {built["rows"][s["row"]]["op"]: [w["text"] for w in s["waits"]] for s in got["steps"] if s["turn"] == 0}
        self.assertEqual(got["kind"], "modelled")
        self.assertTrue(any("v12 from vfmacc.vv, this turn" in w for w in said["vse32.v"]), said)

    def test_riscv_registers(self):
        import cycles
        rw = lambda t: tuple(map(set, cycles._reads_writes(t, "riscv64", "intel")))         # noqa: E731
        self.assertEqual(rw("vfmacc.vf\tv10, fa0, v8"), ({"v10", "fa0", "v8", "vl"}, {"v10"}))
        self.assertEqual(rw("vse32.v\tv10, (a5)"), ({"v10", "a5", "vl"}, set()))
        self.assertEqual(rw("sh2add\ta5, a3, a1"), ({"a3", "a1"}, {"a5"}))
        self.assertEqual(rw("vsetvli\ta4, a0, e32, m2, ta, ma"), ({"a0"}, {"a4", "vl"}))
        self.assertEqual(rw("bnez\ta0, .LBB0_2"), ({"a0"}, set()))
        self.assertEqual(rw("vsseg2e32.v\tv8, (a5)"), ({"v8", "a5", "vl"}, set()))
        self.assertEqual(rw("vsub.vv\tv8, v9, v10"), ({"v9", "v10", "vl"}, {"v8"}))

    def test_only_this_macs_own_builds_are_measured_or_recorded(self):
        import cycles
        import memory
        self.assertEqual([t for t in core.TARGETS if core.on_this_mac(t)], ["arm-native", "arm-v8"])
        with self.assertRaisesRegex(core.Refused, "this Mac's own core"):
            memory.trace(SAXPY, target="neoverse-v1")
        self.assertIn("error", cycles.compare({"source": SAXPY, "target": "neoverse-v1"}, {}, 0, 0, {}))


class Fair(unittest.TestCase):
    """How two results are compared."""
    REAL = core.plan("//@ tolerance = 1e-3\nvoid kernel(size_t n, float *y) { }")
    WHOLE = core.plan("//@ tolerance = 1e-3\nvoid kernel(size_t n, int *y) { }")

    def test_floats_have_the_sources_tolerance_and_whole_numbers_have_none(self):
        f, i = (lambda *v: struct.pack("<2f", *v)), (lambda *v: struct.pack("<2i", *v))
        self.assertTrue(emulate.compare(self.REAL, 2, f(1, 2), f(1, 2.001))["ok"])
        self.assertFalse(emulate.compare(self.REAL, 2, f(1, 2), f(1, 2.1))["ok"])
        self.assertFalse(emulate.compare(self.REAL, 2, f(1, 2), f(1, float("nan")))["ok"])
        self.assertFalse(emulate.compare(self.WHOLE, 2, i(1, 200000), i(1, 200001))["ok"])


class Run(unittest.TestCase):
    """One of each kind of machine, on the same kernel."""

    def simulated(self, ident, vector_bytes, name="saxpy.c", flags="-O3"):
        source = (CPU / name).read_text()
        got = core.run(source, ident, flags=flags)
        self.assertEqual((got["kind"], got["vector_bytes"]), ("simulated", vector_bytes))
        self.assertTrue(got["native"]["ok"], got["native"])
        self.assertTrue(got["reference"]["ok"] if "reference" in got else True)
        self.assertFalse({"cycles", "ns", "ghz", "ipc"} & set(got), "an emulator has no time to give")
        row = across.one(source, ident, flags)
        self.assertTrue(row["nested"] or across.agrees(got["instructions_per_element"], row["loop"], row["elements"], row["nested"]), (got["instructions_per_element"], row["loop"], row["elements"]))
        return got

    @able("zen4")
    def test_avx512(self):
        self.simulated("zen4", 0)
        self.simulated("zen5", 0, "int8_dot.c")
        self.simulated("zen5", 0, "gemm.c")

    @able("neoverse-v1")
    def test_sve(self):
        self.simulated("neoverse-v1", 32)
        self.simulated("a64fx", 64, "dot.c", "-O3 -ffast-math")

    @able("neoverse-n2")
    def test_sve2(self):
        self.simulated("neoverse-n2", 16, "int8_dot.c")

    @able("sifive-x280")
    def test_riscv(self):
        self.simulated("sifive-x280", 64)
        self.simulated("sifive-p670", 16, "dot.c")

    @able("neoverse-n1")
    def test_an_instruction_the_chip_lacks_stops_it(self):
        with self.assertRaisesRegex(core.Refused, r"doesn't have: “rdvl x\d+"):
            core.run('#include <stddef.h>\nvoid kernel(size_t n, float *y) { long v; __asm__(".arch armv8-a+sve\\nrdvl %0, #1" : "=r"(v)); y[0] = v; }', "neoverse-n1", n=16)

    @able("zen4")
    def test_a_wrong_answer_is_called_wrong(self):
        source = "#include <stddef.h>\nvoid kernel(size_t n, int *y) {\n#ifdef __AVX512F__\n  y[3] = 9;\n#else\n  y[3] = 8;\n#endif\n}"
        self.assertFalse(core.run(source, "zen4", n=16)["native"]["ok"])

    @unittest.skipUnless(core.tools()["rosetta"], "Rosetta 2 isn't installed")
    def test_avx2_in_rosetta(self):
        got = emulate.translated(SAXPY, "zen3")
        self.assertEqual((got["kind"], got["native"]["ok"]), ("translated", True))
        self.assertNotIn("cycles", got)


if __name__ == "__main__":
    unittest.main()
