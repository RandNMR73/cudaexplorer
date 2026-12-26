"""Inside a core, against cases whose answer is known: python3 -m unittest explorer_tests/test_core.py

Known because worked out by hand (core/tests/planted, each loop with its answer beside it), or because the hardware's own signals were recorded (core/tests/tiny). Only AnyFunction measures time, and it asks no more than that a time comes back.
The planted loops are followed through a chip with the sizes written below, so the answers don't move when the M3 is measured again.
"""
import contextlib
import copy
import importlib.util
import io
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "cpu")]
import core  # noqa: E402
import cycles  # noqa: E402
import deep  # noqa: E402
import pipe  # noqa: E402
import pipecli  # noqa: E402

PLANTED = ROOT / "core/tests/planted"
CC = "clang" if "clang" in core.tools()["compilers"] else "apple-clang"
SIZES = {"p_rob": 315, "p_names": 650, "p_int": 343, "p_fp": 386, "p_flags": 118, "p_branches": 135, "p_wait_int": 189, "p_some_mul": 64, "p_wait_mem": 70, "p_wait_fp": 174}


def fixed():
    """The M3 file, with the sizes the planted loops were worked out for."""
    got = copy.deepcopy(pipe.chip("apple_m3"))
    for p in got["pipeline"]:
        if p["id"] in SIZES:
            p["size"]["value"] = SIZES[p["id"]]
    return got


def look(file, function, **more):
    source = (PLANTED / file).read_text()
    built = deep.listing(source, function, compiler=CC)
    loop = deep.loops_of(built)[0]
    chip = fixed()
    with unittest.mock.patch.object(pipe, "chip", lambda name=None: chip):
        return pipe.look(built, loop["start"], loop["end"], turns=1, **more)


class Planted(unittest.TestCase):
    def pair(self, fits, full, queue, chain):
        """A turn takes one chain's time when all fits; when it doesn't, nearly that of two, and the queue is what most places are lost to."""
        a, b = look("queues.c", fits), look("queues.c", full)
        for g in (a, b):                                    # every place of every cycle is used or lost to one cause
            self.assertEqual(sum(g["slots"].values()), g["slot_total"])
        self.assertTrue(chain <= a["cycles"] < chain * 1.12, a["cycles"])
        self.assertTrue(chain * 1.85 < b["cycles"] < chain * 2.15, b["cycles"])
        self.assertEqual(max((k for k in b["slots"] if k != "used"), key=lambda k: b["slots"][k]), "back:" + queue)
        self.assertLess(SIZES[queue] - next(q for q in b["queues"] if q["id"] == queue)["most"], 9)       # nine enter together, so up to eight places stay empty

    def test_integers(self):
        self.pair("integers_fit", "integers_full", "p_int", 312)

    def test_flags(self):
        self.pair("flags_fit", "flags_full", "p_flags", 312)

    def test_branches(self):
        self.pair("branches_fit", "branches_full", "p_branches", 312)

    def test_window(self):
        self.pair("window_fits", "window_full", "p_rob", 312)

    def test_names(self):
        self.pair("names_fit", "names_full", "p_names", 312)

    def test_waiting(self):
        self.pair("waiting_fit", "waiting_full", "p_wait_int", 312)

    def test_multiplies(self):
        self.pair("multiplies_fit", "multiplies_full", "p_some_mul", 312)

    def test_addresses(self):
        self.pair("addresses_fit", "addresses_full", "p_wait_mem", 312)

    def test_vectors(self):
        self.pair("vectors_fit", "vectors_full", "p_fp", 182)

    def test_vectors_waiting(self):
        self.pair("vectors_waiting_fit", "vectors_waiting_full", "p_wait_fp", 182)

    def test_handover(self):
        """13 instructions, the last two of which take one place, and the load always comes in a later cycle than the store: only the width counts, 12/9."""
        g = look("handover.c", "far")
        self.assertAlmostEqual(g["cycles"], 12 / 9, 2)
        self.assertIn("named", [s["handed"] for s in look("handover.c", "far", first=8)["life"]])


class Rule(unittest.TestCase):
    def test_hand_over_as_measured(self):
        """The rule through the model: renamed in one cycle costs, in a later one it doesn't. The loops are of 11 or more, so no jump sets the pace."""
        m, chip = pipe._module("model"), fixed()
        nop = {"class": "nop", "uses": [], "defs": [], "removed": True}
        for d, n in ((1, 13), (3, 13), (6, 14), (8, 16), (9, 16), (11, 19)):
            prog = [{"class": "store", "uses": ["x3", "x1"], "defs": [], "data": "x3", "place": ("m", 0, 8)}, *[nop] * (d - 1), {"class": "load", "uses": ["x1"], "defs": ["x3"], "place": ("m", 0, 8), "hand": "steady"},
                    {"class": "int", "uses": ["x3"], "defs": ["x3"]}, *[nop] * (n - d - 3), {"class": "int", "uses": ["x28"], "defs": ["x28"]}]
            prog = [dict(x) for x in prog[:-1]] + [{"class": "branch", "uses": [], "defs": [], "taken": True}]
            got = m.run(chip, "p", prog, 400)["cycles"]
            self.assertAlmostEqual(got, max(n / 9, 1 + 6.02 * max(0, 9 - d) / 9), delta=.35, msg=f"{d} apart in a loop of {n}")


class Truth(unittest.TestCase):
    def test_every_cycle_as_in_the_hardware(self):
        """Five programs on the tiny accelerator: the time, how full its one queue is in each cycle, and why it waits, as its signals said when it was simulated."""
        spec = importlib.util.spec_from_file_location("tiny_truth", ROOT / "core/tests/tiny/truth.py")
        t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(t)
        lines = json.loads((ROOT / "core/tests/tiny/truth.json").read_text())
        for name in t.NAMES:
            with self.subTest(name):
                c = t.compare(name, lines[name])
                self.assertEqual((c["real"], c["same"]), (c["model"], 1))
                for real, mine in c["waits"].values():
                    self.assertAlmostEqual(real, mine, delta=.2)


class Shown(unittest.TestCase):
    def run_(self, *words):
        import cli
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["core", *words])
        self.assertFalse(code)
        return out.getvalue()

    def test_the_core_alone(self):
        text = self.run_("apple_m3")
        for words in ("Retire queue", "Efficiency core".lower(), "not known", "each packs 7"):
            self.assertIn(words, text)
        got = json.loads(self.run_("apple_m3", "--json"))
        self.assertTrue(all(v["kind"] and v["source"] for p in got["pipeline"] for v in p.values() if isinstance(v, dict)))

    def test_one_part(self):
        self.assertIn("Dougall Johnson", self.run_("apple_m3", "--part", "p_rob"))

    def test_a_program(self):
        text = self.run_("apple_m3", str(ROOT / "cpu/examples/dot.c"))
        self.assertIn("modelled", text)
        got = json.loads(self.run_("apple_m3", f"{PLANTED / 'queues.c'}:flags_full", "--json", "--core", "e"))
        self.assertEqual((got["core"], got["kind"], sum(got["slots"].values())), ("e", "modelled", got["slot_total"]))

    def test_refusals(self):
        import cli
        for words, why in ((["no_such_chip"], "Nobody has filled in"), (["apple_m3", str(ROOT / "cpu/examples/dot.c"), "--loop", "9"], "loops")):
            with self.assertRaises(SystemExit) as e:
                with contextlib.redirect_stdout(io.StringIO()):
                    cli.main(["core", *words])
            self.assertIn(why, str(e.exception))

    def test_a_wrong_guess_costs(self):
        built = deep.listing((ROOT / "cpu/examples/dot.c").read_text(), compiler=CC, flags="-O1")
        loop = deep.loops_of(built)[0]
        a, b = (pipe.look(built, loop["start"], loop["end"], "apple_m3", wrong=w) for w in (None, 2))
        self.assertIn("guess", b["slots"])
        self.assertGreater(b["cycles"], a["cycles"])


HAND = """#include <stddef.h>
#include <stdint.h>
void kernel(size_t n, uint64_t *y) {
  for (size_t i = 0; i < n; i++) __asm__ volatile("ldr x9, [%0]\\nadd x9, x9, #1\\nstr x9, [%0]" :: "r"(y) : "x9", "memory");
}
"""


class OneView(unittest.TestCase):
    """`explorer.py cycles`, the page's Cycle by cycle and `explorer.py core` are one model where the chip's parts are known, and the view says which model it used."""

    def build(self, source):
        built = deep.listing(source, compiler=CC)
        return built, deep.loops_of(built)[0]

    def test_the_same_answer(self):
        built, loop = self.build((ROOT / "cpu/examples/saxpy.c").read_text())
        for which in ("p", "e"):
            a, b = cycles.view(built, loop["start"], loop["end"], "apple_m3:" + which), pipe.look(built, loop["start"], loop["end"], "apple_m3", which)
            self.assertEqual((a["cycles"], a["cpu"]["id"]), (b["cycles"], "apple_m3:" + which))
            self.assertIn("core/model.py", a["model"])
            self.assertEqual(len(a["steps"]), 3 * a["instructions"])
            for s in a["steps"]:
                self.assertTrue(s["in"] <= s["could"] <= s["start"] <= s["end"] <= s["out"], s)

    def test_other_chips_keep_the_older_model(self):
        built, loop = self.build((ROOT / "cpu/examples/saxpy.c").read_text())
        self.assertIsNone(cycles.through("measured-costs"))
        self.assertIsNone(cycles.through("neoverse-v2"))
        if core.tools().get("mca") or (core.LLVM / "llvm-mca").exists():
            self.assertIn("llvm-mca", cycles.view(built, loop["start"], loop["end"], "neoverse-v2")["model"])
        with self.assertRaises(core.Refused):
            cycles.through("apple_m3:x")

    def test_a_chip_nobody_checked_only_gets_drawn(self):
        """The boards' cores say what instructions cost too, but the model hasn't been compared with them."""
        self.assertIsNone(cycles.through("pi4"))
        self.assertEqual([c["id"] for c in pipe.chips() if c["programs"]], ["apple_m3"])
        with self.assertRaises(core.Refused):
            pipe.look(self.build(HAND)[0], 0, 1, "pi4")

    def test_the_longest_chain(self):
        built, loop = self.build((ROOT / "cpu/examples/dot.c").read_text())
        got = cycles.view(built, loop["start"], loop["end"], "apple_m3")
        text = {r["row"]: r["text"] for r in got["rows"]}
        self.assertTrue(got["chain"]["rows"])
        self.assertTrue(all(text[i].startswith("fadd") for i in got["chain"]["rows"]), [text[i] for i in got["chain"]["rows"]])

    def test_two_steady_states(self):
        built, loop = self.build(HAND)
        up, behind = (pipe.look(built, loop["start"], loop["end"], "apple_m3", behind=b) for b in (False, True))
        self.assertEqual(up["states"]["cycles"][0], up["cycles"])
        self.assertAlmostEqual(up["states"]["cycles"][1], behind["cycles"], delta=.1)
        self.assertLess(up["cycles"] * 2, behind["cycles"])
        self.assertEqual((up["states"]["shown"], behind["states"]["shown"]), (0, 1))
        self.assertIsNone(pipe.look(built, loop["start"], loop["end"], "apple_m3", "e")["states"])          # an efficiency core always waits
        with unittest.mock.patch.object(cycles, "compare", lambda *a: {"cycles": behind["cycles"] + .02}):
            c = pipe.compare({}, built, loop["start"], loop["end"], up)
        self.assertEqual((c["state"], c["unexplained"]), (1, 0))

    def test_an_efficiency_core_says_it_is_unchecked(self):
        built, loop = self.build((ROOT / "cpu/examples/saxpy.c").read_text())
        got = cycles.view(built, loop["start"], loop["end"], "apple_m3:e")
        self.assertTrue(got["unchecked"])
        self.assertIn("error", cycles.beside({}, built, loop["start"], loop["end"], got))


WAYS = """#include <stdint.h>
//@ n = 1024
int32_t third(const int32_t *a, int n) {        // jumps in one turn of three
  int32_t s = 0;
  for (int i = 0; i < n; i++) { if (i % 3 == 0) __asm__ volatile("mul %w0, %w0, %w1" : "+r"(s) : "r"(i)); __asm__ volatile("" : "+r"(s)); }
  return s;
}
int32_t dice(const int32_t *a, int n) {         // the harness fills a with 0 to 63
  int32_t s = 0;
  for (int i = 0; i < n; i++) if (a[i] > 31) { s += a[i]; __asm__ volatile("" : "+r"(s)); }
  return s;
}
"""


@unittest.skipUnless(core.on_this_mac("arm-native"), "needs an ARM Mac")
class Ways(unittest.TestCase):
    """Which way the branches in a loop really go, recorded from one call."""

    def path(self, function, **more):
        import memory
        import paths
        call = {"source": WAYS, "function": function, "compiler": CC, "target": "arm-native", "flags": "-O3", "lang": "c"}
        built = deep.listing(**call)
        loop = deep.loops_of(built)[0]
        index = [i for i in range(loop["start"], loop["end"] + 1) if "text" in built["rows"][i]]
        ops = [pipe.arm64.decode(built["rows"][i]["text"]) for i in index]
        got = memory.trace(**call, path=True)
        return call, built, loop, ops, paths.walk(ops, index, built["rows"], got["path"]), paths

    def test_a_known_path(self):
        *_, ops, turns, _ = self.path("third")
        mul = next(i for i, op in enumerate(ops) if op.name == "mul")
        ways = [any(i == mul for i, _ in t) for t in turns]
        late = 0 if ways[0] else 1                          # a loop entered halfway has its first whole turn at i = 1, and at the end one that only leaves
        self.assertEqual(ways[:1023], [(i + late) % 3 == 0 for i in range(1023)])
        self.assertIn(len(turns), (1023, 1024))

    def test_through_the_core(self):
        call, built, loop, ops, turns, paths = self.path("dice")
        self.assertEqual(len(turns), 1024)
        g = pipe.look(built, loop["start"], loop["end"], args=call, real=True)
        self.assertEqual(g["path"]["of"], 1024)
        self.assertEqual(sum(g["slots"].values()), g["slot_total"])
        ran = [r["runs"] for r in g["rows"]]
        self.assertTrue(any(.3 < x < .7 for x in ran) and 1 in ran, ran)        # what is in the branch runs about half the time, the rest always
        self.assertAlmostEqual(sum(ran), g["instructions"], delta=.1)

    def test_guesses(self):
        """A pattern is learned, a coin isn't: unless it is the same coins again."""
        import random
        paths = self.path("dice")[-1]
        r = random.Random(1)
        ops = [pipe.arm64.decode("tbz\tw0, #0, L1")]
        coin = [[(0, r.random() < .5)] for _ in range(4000)]
        self.assertLess(len(paths.wrong(ops, [[(0, i % 7 == 0)] for i in range(4000)])[0]), 60)
        self.assertTrue(1700 < len(paths.wrong(ops, coin)[0]) < 2300)
        self.assertLess(len(paths.wrong(ops, coin, room=65536)[0]), 100)


ANY = """typedef struct { float x, y; int hits; } Point;
float heavy(const Point *p, int count) {
  float s = 0;
  for (int i = 0; i < count; i++) s += p[i].x * p[i].y;
  return s;
}
int letters(const char *text, char c) {
  int n = 0;
  for (; *text; text++) n += *text == c;
  return n;
}
"""


@unittest.skipUnless(sys.platform == "darwin" and core.on_this_mac("arm-native"), "needs this Mac")
class AnyFunction(unittest.TestCase):
    """Functions as people write them: a struct pointer in and a float out, a string and a char. Nothing here is called `kernel`, and every way in measures the call too."""
    NAMES = (("heavy", 4), ("letters", 9))

    def seen(self, name, cycles_, check):
        self.assertGreater(cycles_, 0)
        self.assertNotIn("error", check, name)
        self.assertGreater(check["cycles"], 0)
        self.assertGreater(check["turns"], 1)

    def test_the_commands(self):
        import cli
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp, "any.c")
            file.write_text(ANY)
            for name, line in self.NAMES:
                for words in (["core"], ["core", "--real"], ["cycles"]):
                    out = []
                    for more in ([], ["--json"]):
                        text = io.StringIO()
                        with contextlib.redirect_stdout(text):
                            self.assertFalse(cli.main([words[0], f"{file}:{name}", *words[1:], "--compiler", CC, "--run", *more]))
                        out.append(text.getvalue())
                    self.assertIn(f"{name}, the loop at line {line}", out[0])
                    self.assertIn("measured", out[0])
                    got = json.loads(out[1])
                    self.seen(name, got["cycles"], got["check"])

    def test_the_page(self):
        import server
        calls = deep.api(server.build_args)
        for name, line in self.NAMES:
            built = core.compile_kernel(ANY, compiler=CC, function=name)
            loop = next(x for x in built["loops"] if line in x["lines"])
            body = {"source": ANY, "function": name, "compiler": CC, "start": loop["start"], "end": loop["end"], "run": True}
            for call, more in (("pipe", {}), ("pipe", {"real": True}), ("cycles", {}), ("cycles", {"cpu": "measured-costs"})):
                got = calls[call]({**body, **more})
                self.seen(name, got["cycles"], got["check"])
                self.assertIn(line, {r["line"] for r in got["rows"]})

    def test_a_short_call_says_so(self):
        c = {"cycles": 38.0, "turns": 16}
        self.assertIn("only 16 turns", pipe.weigh(c, {"cycles": 42.0})["says"])
        self.assertNotIn("only", pipe.weigh({**c, "turns": 4096}, {"cycles": 42.0})["says"])

    def test_calls_that_overlap_are_not_the_models_fault(self):
        """A sum of 256 floats took 8.72 cycles a turn where its chain needs 10.64. Of 16,384 it took 10.89."""
        got = {"cycles": 10.64, "instructions": 28, "holds": pipe.holds(pipe.chip("apple_m3"), "p")}
        self.assertEqual(got["holds"], 315 * 7)
        self.assertIn("can start while the last one", pipe.weigh({"cycles": 8.72, "turns": 64}, got)["says"])
        self.assertIn("really goes faster", pipe.weigh({"cycles": 8.72, "turns": 4096}, got)["says"])        # 2% of the call could overlap, and 18% is missing
        self.assertIn("really goes faster", pipe.weigh({"cycles": 8.72, "turns": 64}, {**got, "holds": None})["says"])


if __name__ == "__main__":
    unittest.main()
