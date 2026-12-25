"""Cycle by cycle and the memory map, against cases whose answer can be worked out by hand: python3 -m unittest explorer_tests/test_deep.py

The cases are in explorer_tests/deep; each says at its top what the answer is and why. Nothing here measures time, so a busy Mac doesn't matter.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "cpu")]
import anyfn  # noqa: E402
import arm64  # noqa: E402
import core  # noqa: E402
import cycles  # noqa: E402
import deep  # noqa: E402
import memory  # noqa: E402

CASES = ROOT / "explorer_tests/deep"
CC = "clang" if "clang" in core.tools()["compilers"] else "apple-clang"
# round costs, so that the answers are exact and don't move when a Mac is calibrated again
COSTS = {"chip": "a chip with round costs", "file": "this test", "atomic": 7, "lat": {"int": 1, "mul": 3, "fadd": 3, "fmul": 4, "fma": 4, "vint": 2, "fdiv64": 10, "fdiv32": 8, "fsqrt": 13, "sdiv": 7, "load": 4, "forward": 5},
         "ports": {"int": 6, "fp": 4, "load": 3, "store": 2, "width": 9, "fdiv": 1, "sdiv": 0.5}}


def fnv(data):
    d = 0xcbf29ce484222325
    for b in data:
        d = (d ^ b) * 0x100000001b3 & (1 << 64) - 1
    return d


def look(name, **more):
    built = deep.listing((CASES / f"{name}.c").read_text(), compiler=CC)
    loop = deep.loops_of(built)[0]
    with unittest.mock.patch.object(cycles, "costs", lambda: COSTS):
        return built, cycles.look(built, loop["start"], loop["end"], **more)


class Cycles(unittest.TestCase):
    def ops(self, built, got):
        return [built["rows"][r]["op"] for r in got["chain"]["rows"]]

    def test_a_chain(self):
        built, got = look("chain")
        self.assertAlmostEqual(got["cycles"], 16, 2)
        self.assertEqual((got["limit"]["id"], self.ops(built, got)), ("chain", ["fmul"] * 4))
        steps = [s for s in got["steps"] if built["rows"][s["row"]]["op"] == "fmul"]
        self.assertEqual([s["start"] for s in steps[:8]], [0, 4, 8, 12, 16, 20, 24, 28])
        self.assertIn("d0"[1:], steps[4]["waits"][0]["reg"])
        self.assertIn("the turn before", steps[4]["waits"][0]["text"])

    def test_a_full_unit(self):
        built, got = look("divider")
        self.assertAlmostEqual(got["cycles"], 8, 2)
        self.assertEqual(got["limit"]["id"], "fdiv")
        divides = [s for s in got["steps"] if built["rows"][s["row"]]["op"].startswith("fdiv")]
        self.assertEqual([s["start"] for s in divides], list(range(24)))                    # one after the other, over three turns
        last = divides[7]["waits"][-1]
        self.assertEqual((last["kind"], last["unit"], last["from"], last["to"]), ("unit", "fdiv", 0, 7))

    def test_a_load_that_waits_for_a_store(self):
        for name in ("forward", "prefix"):                  # the same place, written the same way, then another way
            built, got = look(name)
            self.assertAlmostEqual(got["cycles"], 6, 2, name)                               # 5 through the store and 1 to add
            self.assertEqual(got["limit"]["id"], "chain", name)
            self.assertEqual(got["doubts"], [cycles.FORWARD], name)
            self.assertEqual([round(x, 1) for x in got["range"]], [1, 6.7], name)           # an M3 doesn't always wait, so the view gives both ends
            load = [s for s in got["steps"] if built["rows"][s["row"]]["op"].startswith("ld")][1]
            self.assertEqual([w["kind"] for w in load["waits"]], ["store"], name)
            self.assertEqual(built["rows"][load["waits"][0]["row"]]["op"], "str", name)
        built, got = look("apart")                          # the place beside it: no wait
        self.assertAlmostEqual(got["cycles"], 1, 2)
        self.assertFalse([w for s in got["steps"] for w in s["waits"] if w["kind"] == "store"])

    def test_too_many_instructions(self):
        _, got = look("front")
        self.assertAlmostEqual(got["cycles"], 4, 2)
        self.assertEqual(got["limit"]["id"], "front end")

    def test_what_takes_a_floating_point_unit(self):
        """Measured on an M3, sixteen a turn: fadd and fmov of a constant 4.0 cycles, zeroing and copying 2.0."""
        kinds = [arm64.decode(t).kind for t in ("fadd.4s\tv0, v16, v16", "fmov.4s\tv0, #0.25", "movi.4s\tv0, #10", "movi.2d\tv0, #0000000000000000", "mov.16b\tv0, v16")]
        self.assertEqual(kinds, ["fp", "fp", "fp", "none", "none"])

    def test_every_cycle_of_a_turn_has_a_cause(self):
        for name in ("chain", "divider", "forward", "prefix", "apart", "front"):
            _, got = look(name)
            self.assertAlmostEqual(sum(x["cycles"] for x in got["held"]), got["cycles"], 1, name)

    def test_nothing_starts_before_it_can(self):
        """Over the examples: data before start, a unit does one thing at a time, and leaving is in order."""
        for f in sorted((ROOT / "cpu/examples").glob("*.c")):
            built = deep.listing(f.read_text(), compiler=CC)
            for loop in deep.loops_of(built):
                ops = [arm64.decode(r["text"]) for r in built["rows"][loop["start"]:loop["end"] + 1] if "text" in r]
                m = cycles.machine(COSTS)
                steps, busy = cycles.schedule(ops, m, 30), {}
                for a, b in zip(steps, steps[1:]):
                    self.assertLessEqual(a["out"], b["out"])
                    self.assertLessEqual(a["in"], b["in"])
                for s in steps:
                    self.assertTrue(s["in"] <= s["could"] <= s["start"] <= s["end"] <= s["out"], (f.name, s))
                    if s["unit"] is not None and ops[s["i"]].slots == 1:
                        at = (ops[s["i"]].kind, s["unit"], s["start"])
                        self.assertNotIn(at, busy)
                        busy[at] = s
                per_turn = {}
                for s in steps:
                    per_turn[s["in"]] = per_turn.get(s["in"], 0) + 1
                self.assertLessEqual(max(per_turn.values()), 2 * m["width"])                # a compare and its branch count as one

    def test_the_view_never_calls_a_schedule_measured(self):
        _, got = look("chain")
        self.assertEqual((got["kind"], got["sources"]["schedule"]["kind"], got["sources"]["costs"]["kind"]), ("modelled", "modelled", "measured"))
        self.assertTrue(all(x["source"] for x in got["sources"].values()))

    @unittest.skipUnless(core.tools()["mca"], "llvm-mca isn't installed")
    def test_llvms_chips(self):
        for target, cpu in (("arm-native", "neoverse-v2"), ("x86-v3", "znver4")):
            built = deep.listing((ROOT / "cpu/examples/dot.c").read_text(), target=target)
            loop = deep.loops_of(built)[0]
            got = cycles.look(built, loop["start"], loop["end"], cpu)
            self.assertEqual(got["kind"], "modelled")
            self.assertTrue(got["chain"]["rows"], target)                                   # dot.c is one long sum
            named = [w for s in got["steps"] for w in s["waits"] if w["kind"] == "operand"]
            self.assertGreater(sum(w["row"] is not None for w in named) / len(named), 0.9, target)
            self.assertRaises(core.Refused, cycles.look, built, loop["start"], loop["end"], "no-such-chip")


class Memory(unittest.TestCase):
    def trace(self, name, change=None, **more):
        source = (CASES / f"{name}.c").read_text()
        for a, b in (change or {}).items():
            self.assertIn(a, source)
            source = source.replace(a, b)
        got = memory.trace(source, compiler=CC, **more)
        self.assertFalse(got["cut"])
        return got

    def test_a_stride(self):
        got = self.trace("stride")
        row = next(r for r in got["rows"] if r["array"] == "x")
        self.assertEqual((row["count"], row["pattern"]["kind"], row["strides"]), (1024, "stride", [{"bytes": 64, "share": 1.0}]))
        x = got["arrays"][0]
        line = got["machine"]["line"]
        self.assertEqual((x["lines"], x["pages"], x["used"]), (1024 * 64 // line, 4, 4096))
        self.assertEqual(got["loops"][0]["turns"], 1024)

    def test_a_random_walk(self):
        """The same walk here, with a plain list for the lines, against the tree in memtrace.h."""
        got = self.trace("random")
        line, s, seen, bins, first = got["machine"]["line"], 1, [], {}, 0
        for _ in range(20000):
            s = (s * 1664525 + 1013904223) & 0xffffffff
            at = (s >> 16) * 8 // line
            if at in seen:
                d = seen.index(at)                          # how many others came since
                bins[d.bit_length()] = bins.get(d.bit_length(), 0) + 1
                seen.pop(d)
            else:
                first += 1
            seen.insert(0, at)
        self.assertEqual((got["arrays"][0]["lines"], got["reuse"]["first"]), (len(seen), first))
        self.assertEqual({i: b["touches"] for i, b in enumerate(got["reuse"]["bins"]) if b["touches"]}, bins)
        self.assertEqual(next(r for r in got["rows"] if r["array"] == "x")["pattern"]["kind"], "scattered")

    def test_just_inside_and_just_outside_the_first_cache(self):
        box = core.machine()
        if (box["l1d"], box["line"]) != (131072, 128):
            self.skipTest("the case is laid out for a first cache of 1,024 lines of 128 bytes")
        for n, l1, l2 in ((1024, 1024, 0), (1025, 0, 1025)):
            v = self.trace("twice", n=n)["levels"]
            self.assertEqual((v["first"], v["l1"], v["l2"], v["beyond"]), (n, l1, l2, 0))
            v = self.trace("twice", n=n, warm=True)["levels"]                                # the second call finds what the first left
            self.assertEqual((v["first"], v["l1"], v["l2"]), (0, 2 * l1, 2 * l2))

    def test_false_sharing(self):
        got = self.trace("counters")
        self.assertEqual((got["shared"]["other_bytes"], got["shared"]["same_bytes"]), (1, 0))
        s = got["sharing"][0]
        self.assertEqual((s["array"], s["offset"], s["kind"], sorted((t["from"], t["to"], t["writes"]) for t in s["threads"])), ("y", 0, "false sharing", [(0, 7, 1000), (8, 15, 1000)]))
        self.assertEqual(self.trace("counters", {"gap = 1": "gap = 16"})["shared"]["written_by_two"], 0)
        got = self.trace("counters", {"gap = 1": "gap = 0"})["shared"]                       # one counter for both
        self.assertEqual((got["other_bytes"], got["same_bytes"]), (0, 1))

    def test_the_picture_says_what_was_new(self):
        """A stride never comes back: one new line for every second read, and nothing past a cache."""
        t = self.trace("stride")["threads"][0]
        self.assertEqual(sum(c[5] + c[6] for c in t["grid"]), 0)
        self.assertGreaterEqual(sum(c[7] for c in t["grid"]), 512)

    def test_a_loop_without_memory_has_its_turns_counted(self):
        got = self.trace("chain")
        self.assertEqual((got["accesses"], [x["turns"] for x in got["loops"]]), (0, [4096]))

    def test_every_form_of_address(self):
        got = self.trace("every_form", count=200)
        at, x, y = {}, got["arrays"][0]["at"], got["arrays"][1]["at"]
        for _, row, addr, _ in got["threads"][0]["seen"]:
            at.setdefault(row, []).append(addr)
        want = {"ldr\ts0, [x1, #4]": x + 4, "ldr\td1": x + 16, "ldr\ts2": x - 4, "ldp\tq3": x, "ldr\th5": x + 34, "ld4": x + 34, "ld1r": x + 34, "str\ts0, [x17": y + 8, "stur\tq3": y + 61,
                "strb": y + 1, "ldadd": y, "ldaxr": y}
        for start, place in want.items():
            r = next(r for r in got["rows"] if r["text"].startswith(start))
            self.assertEqual(at[r["row"]], [place], r["text"])
        size = {r["text"].split("\t")[0]: r["size"] for r in got["rows"]}
        self.assertEqual([size[k] for k in size if k in ("ld4.4s", "ld1r.2d", "strb", "ldadd")], [64, 8, 1, 4])
        copied = next(r for r in got["rows"] if r["does"] == "copies")
        self.assertEqual(copied["bytes"], 800)              # 100 floats read and written

    def test_recording_changes_nothing(self):
        """What the kernel computes while it is recorded is what it computes alone, bit for bit."""
        for f in [*sorted((ROOT / "cpu/examples").glob("*.c")), CASES / "every_form.c"]:
            source = f.read_text()
            p = core.plan(source)
            n = min(p["n"], 256)
            with tempfile.TemporaryDirectory() as tmp:
                core._build(tmp, source, p, CC, "arm-native", "-O3", "c")
                core._execute(tmp, "kernel", ["dump", n, 1, 1, "kernel.bin", *core._given(p, n)], 30)
                plain = Path(tmp, "kernel.bin").read_bytes()
            digests = memory.trace(source, compiler=CC, n=n)["digest"]
            off = 0
            for b, count, digest in zip([x for x in p["params"] if x["role"] == "buffer"], core.counts(p, n)[0], digests):
                if b["out"]:
                    size = count * core.TYPES[b["type"]][1]
                    self.assertEqual(digest, fnv(plain[off:off + size]), f"{f.name} {b['name']}")
                    off += size

    def test_other_compilers_and_flags(self):
        source, want = (ROOT / "cpu/examples/gemm.c").read_text(), None
        for name in core.tools()["compilers"]:
            for flags in ("-O3", "-O1"):
                got = memory.trace(source, compiler=name, flags=flags)
                lines = [(a["name"], a["lines"], a["used"]) for a in got["arrays"] if a["type"]]
                want = want or lines
                self.assertEqual(lines, want, f"{name} {flags}")                             # however it is built, it touches the same data

    def test_cpp_threads(self):
        source = """#include <thread>
#include <cstdint>
#include <cstddef>
//@ n = 500
void kernel(size_t n, uint64_t *y) {
  auto work = [=](int k) { for (size_t i = 0; i < n; i++) ++*(volatile uint64_t *)(y + k); };
  std::thread a(work, 0), b(work, 1);
  a.join(); b.join();
  y[2] = y[0] + y[1];
}"""
        got = memory.trace(source, compiler=CC, lang="c++")
        self.assertEqual([(s["array"], s["kind"]) for s in got["sharing"] if s["array"] == "y" and s["writers"] > 1], [("y", "false sharing")])

    def test_a_function_of_ones_own(self):
        source = (CASES / "named.c").read_text()
        got = memory.trace(source, compiler=CC, function="total_mass", n=4096)
        self.assertEqual(got["accesses"], 512)
        self.assertEqual(memory.trace(source, compiler=CC, function="total_mass")["accesses"], anyfn.MOST // 8)      # count is made up as large as fits, and it reads one float of eight
        self.assertEqual([(a["name"], a["used"] / a["fetched"]) for a in got["arrays"]], [("points", 0.125)])      # one float of eight
        self.assertRaises(core.Refused, memory.trace, source, compiler=CC, function="nothing_here")

    def test_what_cannot_be_recorded_says_so(self):
        with self.assertRaisesRegex(core.Refused, "ARM builds"):
            memory.trace((CASES / "stride.c").read_text(), target="x86-v3")
        with self.assertRaisesRegex(core.Refused, "smaller n"):
            memory.trace((CASES / "stride.c").read_text(), compiler=CC, n=2_000_000)


class Commands(unittest.TestCase):
    def test_json_on_the_oldest_python(self):
        old = "/usr/bin/python3" if Path("/usr/bin/python3").exists() else sys.executable
        for verb, key in (("cycles", "steps"), ("memory", "rows")):
            for where in (f"{CASES}/stride.c", f"{CASES}/named.c:total_mass"):
                got = subprocess.run([old, str(ROOT / "explorer.py"), verb, where, "--compiler", CC, "--json"], env=os.environ | {"KERNEL_EXPLORER_HOME": tempfile.gettempdir()}, capture_output=True, text=True, timeout=60)
                self.assertEqual(got.returncode, 0, got.stderr)
                self.assertTrue(json.loads(got.stdout)[key])

    def test_text(self):
        for verb in ("cycles", "memory"):
            got = subprocess.run([sys.executable, str(ROOT / "explorer.py"), verb, f"{CASES}/chain.c", "--compiler", CC], capture_output=True, text=True, timeout=60)
            self.assertEqual(got.returncode, 0, got.stderr)
            self.assertIn("modelled", got.stdout)


if __name__ == "__main__":
    unittest.main()
