"""Inside a core, against cases whose answer is known: python3 -m unittest explorer_tests/test_core.py

Known because worked out by hand (core/tests/planted, each loop with its answer beside it), or because the hardware's own signals were recorded (core/tests/tiny). Nothing here measures time.
The planted loops are followed through a chip with the sizes written below, so the answers don't move when the M3 is measured again.
"""
import contextlib
import copy
import importlib.util
import io
import json
import sys
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "cpu")]
import core  # noqa: E402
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
    built = deep.listing(deep.as_kernel(source, function), function, compiler=CC)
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
        a, b = (pipe.look(built, loop["start"], loop["end"], "apple_m3", wrong=w) for w in (None, 4))
        self.assertIn("guess", b["slots"])
        self.assertGreater(b["cycles"], a["cycles"])


if __name__ == "__main__":
    unittest.main()
