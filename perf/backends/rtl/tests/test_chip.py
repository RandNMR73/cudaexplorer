"""The chip designer: its tiler against a plain model of the commands, its hardware against products and hand-worked timings, and its calls.
A few minutes the first time, no network. Without Verilator only the first part runs.

    python3 perf/backends/rtl/tests/test_chip.py
    python3 perf/backends/rtl/tests/test_chip.py --held-out     the sizes whose main cause was written down before anything had run
"""
import contextlib
import importlib
import io
import json
import os
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(ROOT / "perf"), str(ROOT / "lower")]
import backends  # noqa: E402
import record  # noqa: E402

rtl = backends.load("rtl")
api, build, chip, design, explain, view = (importlib.import_module("perf_backend_rtl." + n) for n in "api build chip design explain view".split())
ABACUS = design.load("abacus").module
tiler = sys.modules[ABACUS.__name__ + ".tiler"]
READY = rtl.ready()
DEFAULT = {k: p["default"] for k, p in ABACUS.PARAMS.items()}


def obey(m, k, n, s, seed=1):
    """The product by carrying out the commands one by one, in plain Python, with the loads still under way kept apart: a multiply that reads one is wrong."""
    grid, p = s["GRID"], tiler.plan(m, k, n, s)
    rng = random.Random(seed)
    a, b = ([rng.randrange(-128, 128) for _ in range(size)] for size in (m * k, k * n))
    signed = lambda raw: [v - 256 if v > 127 else v for v in raw]                                                             # noqa: E731
    memory = signed(tiler.panels(a, m, k, p["i_n"], grid, True) + tiler.panels(b, k, n, p["j_n"], grid, False))
    pad, coming, reading, sums, out = {}, set(), set(), None, {}
    for op, x, y, count, rows, cols, ends in p["commands"]:
        if op != tiler.MUL and op != tiler.WAIT:
            coming = set()                                              # the mover takes one at a time: this one starts when the last has finished
        if op == tiler.LOAD:
            here = set(range(x, x + count))
            assert not here & reading, "a load writes over what the multiply under way reads"
            assert x + count <= s["PAD_KB"] * 1024 // grid
            for r in range(count):
                pad[x + r] = memory[y + r * grid:y + (r + 1) * grid]
            coming = here
        elif op == tiler.WAIT:
            coming = set()
        elif op == tiler.MUL:
            reading = set(range(x, x + count)) | set(range(y, y + count))
            assert not reading & coming, "a multiply reads what is still being loaded"
            if ends & 1:
                sums = [[0] * grid for _ in range(grid)]
            for step in range(count):
                for r in range(rows):
                    for c in range(cols):
                        sums[r][c] += pad[x + step][r] * pad[y + step][c]
        elif op == tiler.STORE:
            for r in range(count):
                out[y + r * 4 * grid] = list(sums[r])
    got = [v for r in range(m) for j in range(p["j_n"]) for v in out[p["base"]["C"] + ((r // grid) * p["j_n"] + j) * grid * grid * 4 + r % grid * grid * 4][:min(grid, n - j * grid)]]
    return got, [sum(a[i * k + q] * b[q * n + j] for q in range(k)) for i in range(m) for j in range(n)]


class TilerTest(unittest.TestCase):
    def test_any_size_on_any_version_gives_the_product(self):
        rng = random.Random(5)
        done = 0
        while done < 150:
            s = {k: rng.choice(p.get("values") or [1, 40]) for k, p in ABACUS.PARAMS.items()}
            work = [rng.choice([1, 2, 3, 7, 8, 9, 16, 17, 31, 33]) for _ in range(3)]
            with contextlib.suppress(design.Wrong, ValueError):
                ABACUS.configure(s)
                got, want = obey(*work, s)
                self.assertEqual(got, want, (work, s))
                done += 1

    def test_the_reference_is_right_by_hand(self):
        self.assertEqual(ABACUS.reference([1, 2, 3, 4], [5, 6, 7, 8], 2, 2, 2), [19, 22, 43, 50])

    def test_panels_are_loaded_again_only_when_they_must_be(self):
        loads = lambda **o: sum(c[0] == tiler.LOAD for c in tiler.plan(128, 64, 128, {**DEFAULT, **o})["commands"])           # noqa: E731
        self.assertEqual(loads(PAD_KB=32), 32)                          # 16 of each: all fit
        self.assertGreater(loads(PAD_KB=4), 32)
        self.assertGreater(loads(PAD_KB=1), loads(PAD_KB=4))

    def test_what_cannot_work_is_refused_in_words(self):
        for settings, want in (({"GRID": 32, "PAD_KB": 1, "BANKS": 64}, "has 32 rows .* can't be split into 64 banks. Use 32 banks or fewer"), ({"GRID": 9}, "It can be: 2, 4, 8, 16, 32"),
                               ({"MEM_LATENCY": 0}, "can't answer in the cycle it is asked"), ({"SPEED": 2}, "no parameter SPEED"), ({"GRID": "8"}, "whole number"), ({"GRID": True}, "whole number")):
            with self.subTest(settings), self.assertRaisesRegex(ValueError, want):
                chip.full(settings)
        for work, want in (("300x1x1", "1 to 256"), ("0x1x1", "1 to 256"), ("8x8", "should be MxKxN"), ([8, 8], "three whole numbers"), ([8, 8, 1.5], "three whole numbers")):
            with self.subTest(work), self.assertRaisesRegex(ValueError, want):
                chip.planned(work, {})
        with self.assertRaisesRegex(ValueError, "at least 4,194,304 cycles on a 2 x 2 grid"):
            chip.planned("256x256x256", {"GRID": 2})

    def test_one_version_has_one_name(self):
        self.assertEqual(chip.target({"OVERLAP": 1}), "abacus")
        self.assertEqual(chip.target({"GRID": 8, "MEM_BW": 16}), "abacus")
        self.assertEqual(chip.target({"MEM_BW": 32, "GRID": 16}), "abacus+GRID=16,MEM_BW=32")

    def test_where_a_sweep_stops_helping(self):
        def of(*cycles):
            return chip.stops([{"value": 2 ** i, "cycles": c, "loss": None} for i, c in enumerate(cycles)])
        self.assertEqual((of(100, 50, 25, 24.5)["value"], of(100, 50, 25, 24.5)["last"]), (4, False))
        self.assertEqual((of(100, 50, 25)["value"], of(100, 50, 25)["last"]), (4, True))
        self.assertEqual(of(100, 99, 120)["value"], 1)
        self.assertEqual(of(100, None, 50)["value"], 4)                 # one that couldn't run is passed over
        self.assertIsNone(of(100))
        text = chip.show_stops({"param": "GRID", "stops": chip.stops([{"value": g, "cycles": c, "loss": None} for g, c in ((8, 400), (16, 124), (32, 100))])})
        self.assertRegex(text, r"^The last step, GRID 16 to 32, gave 1.24x for 4x the multipliers. 32 is 4.00x faster than 8.$")
        text = chip.show_stops({"param": "OVERLAP", "stops": chip.stops([{"value": g, "cycles": c, "loss": None} for g, c in ((0, 120), (1, 100))])})
        self.assertRegex(text, r"^OVERLAP=1 is 1.20x faster than 0.$")

    def test_a_file_says_one_product(self):
        self.assertEqual(ABACUS.asked("# x\n\nmatmul 3 4 5 seed 9\n"), {"M": 3, "K": 4, "N": 5, "seed": 9, "line": 3})
        for bad in ("", "matmul 3 4", "matmul 1 1 1\nmatmul 1 1 1", "multiply 1 1 1"):
            with self.assertRaises(ValueError):
                ABACUS.asked(bad)


@unittest.skipUnless(READY.ok, f"{READY.why} {READY.setup}")
class HardwareTest(unittest.TestCase):
    def test_cycles_worked_out_by_hand(self):
        """8 x 8 x 8: two loads (1 to start, 40 to the first bytes, the last of 8 rows at 47), the wait, the multiply, 8 steps, 15 cycles for the last to cross,
        the store and its 8 rows of 32 bytes, 16 in a cycle, and the end."""
        load, tile, off = 1 + 39 + 8, 1 + 8 + 15, {"OVERLAP": 0}
        for settings, want in (({}, 2 * load + 1 + tile + 1 + 16 + 1), ({"MEM_LATENCY": 1}, 2 * (load - 39) + 1 + tile + 1 + 16 + 1), ({"MEM_BW": 4}, 2 * (load + 8) + 1 + tile + 1 + 64 + 1),
                               ({"BANKS": 1}, 2 * load + 1 + tile + 8 + 1 + 16 + 1)):
            with self.subTest(settings):
                self.assertEqual(chip.run("8x8x8", {**settings, **off})["cycles"], want)

    def test_cycles_of_overlapping_tiles_worked_out_by_hand(self):
        """One tile: the store may go once row 0 is whole, 8 cycles after the last step's own: 7 cycles before the whole grid is done.
        2 x 2 tiles (16 x 64 x 16): the last two need nothing that isn't there, and no cycle is lost between them."""
        self.assertEqual(chip.run("8x8x8", {"OVERLAP": 0})["cycles"] - chip.run("8x8x8", {"OVERLAP": 1})["cycles"], 15 + 1 - 8)
        r = chip.run("16x64x16", {"MEM_LATENCY": 1, "OVERLAP": 1})
        steps = [i for i, x in enumerate(self.lane(r, "step")) if x][-128:]
        self.assertEqual(steps, list(range(steps[0], steps[0] + 128)))

    def test_short_tiles_go_at_the_pace_of_the_stores(self):
        """Once everything is loaded, a tile takes as long as its steps, or as its store: 8 rows of S cycles and one to ask. Tiles with fewer steps wait."""
        for k, bandwidth, want in ((1, 32, 9), (8, 32, 9), (8, 16, 17), (20, 16, 20), (4, 4, 65)):
            with self.subTest(k=k, bandwidth=bandwidth):
                r = chip.run([64, k, 64], {"MEM_BW": bandwidth, "MEM_LATENCY": 1, "PAD_KB": 256, "OVERLAP": 1})
                last = [i for i, x in enumerate(self.lane(r, "g_last")) if x]
                gaps = [b - a for a, b in zip(last, last[1:])]
                self.assertEqual(max(set(gaps), key=gaps.count), want)          # the usual one; around a load it is longer, or a cycle shorter to catch up
                self.assertGreaterEqual(min(gaps), want - 1)

    @staticmethod
    def unexplained(r):
        """Counted cycle by cycle. The one in a record is what its rounded shares leave of 1, so it can be a millionth off."""
        note = explain.kept(r["id"])
        return explain.split(note, explain.accounted(note))["unexplained"]

    @staticmethod
    def lane(r, name):
        """One signal in every cycle of a run."""
        changes, out = view.signals(explain.kept(r["id"]), [name], 0, r["cycles"])["signals"][name]["changes"], []
        for (at, v), (to, _) in zip(changes, [*changes[1:], (r["cycles"], 0)]):
            out += [v] * (to - at)
        return out

    def test_any_shape_is_right_both_ways(self):
        """K=1, K smaller than the grid, uneven edges, a scratchpad too small for one panel, and random sizes. Overlap is never slower."""
        rng = random.Random(11)
        for settings in ({}, {"MEM_BW": 128, "MEM_LATENCY": 1}, {"PAD_KB": 1, "BANKS": 1, "MEM_BW": 4}, {"GRID": 16, "PAD_KB": 1, "BANKS": 2, "MEM_BW": 128}):
            shapes = [(1, 1, 1), (17, 1, 17), (33, 3, 9), (8, 16, 24), (40, 40, 23), *([rng.randint(1, 50) for _ in "MKN"] for _ in range(5))]
            for work in shapes:
                with self.subTest(work=work, settings=settings):
                    off, on = (chip.run(work, {**settings, "OVERLAP": o}) for o in (0, 1))
                    self.assertLessEqual(on["cycles"], off["cycles"])
                    for r in (off, on):
                        self.assertEqual((sum(r["grid"]), self.unexplained(r)), (r["multiplies"], 0))
                        self.assertLessEqual(max(x["cycles"] for x in r["limits"]), r["cycles"])
                    self.assertEqual(on["fetched"], off["fetched"])

    def test_every_cycle_and_every_multiply_is_accounted_for(self):
        for work, settings in (("1x1x1", {}), ("9x5x17", {}), ("1x200x1", {}), ("40x64x24", {"BANKS": 1}), ("33x70x20", {"GRID": 2, "PAD_KB": 1, "MEM_BW": 1, "MEM_LATENCY": 7}),
                               ("40x3x40", {"OVERLAP": 0}), ("50x33x47", {"GRID": 16, "PAD_KB": 1, "BANKS": 2}), ("65x40x33", {"GRID": 32, "PAD_KB": 1, "BANKS": 32, "MEM_BW": 128, "MEM_LATENCY": 1})):
            with self.subTest(work=work, settings=settings):
                r = chip.run(work, settings)
                self.assertEqual(sum(r["grid"]), r["multiplies"])
                self.assertAlmostEqual(sum(x["cycles"] for x in r["reasons"]), r["cycles"], delta=0.1 * len(r["reasons"]))
                self.assertEqual(self.unexplained(r), 0)
                self.assertAlmostEqual(next(x["share"] for x in r["reasons"] if x["cause"] == "compute"), r["used"], 5)
                self.assertLessEqual(max(x["cycles"] for x in r["limits"]), r["cycles"])
                commands, grid = chip.planned(work, settings)["commands"], r["settings"]["GRID"]
                self.assertEqual(r["fetched"]["loaded"], sum(c[3] * grid for c in commands if c[0] == tiler.LOAD))
                self.assertEqual(next(m["bytes"] for m in r["moves"] if m["from"] == "grid"), sum(c[3] * grid * 4 for c in commands if c[0] == tiler.STORE))
                rec = explain.record_of(explain.kept(r["id"]))
                self.assertEqual(record.problems(rec), [])
                self.assertEqual(rec["metric"]["source"], "simulated")
                self.assertTrue(json.dumps(r))

    def test_a_wrong_product_is_an_error_and_never_a_timing(self):
        """The same design with a multiplier that forgets the sign."""
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "abacus"
            shutil.copytree(design.DESIGNS / "abacus", bad, ignore=shutil.ignore_patterns("__pycache__"))
            f = bad / "grid.sv"
            text = f.read_text()
            self.assertIn("logic signed [7:0] x;", (bad / "types.sv").read_text())
            f.write_text(text.replace("a_in[r][c].x * b_in[r][c].x", "32'($unsigned(a_in[r][c].x)) * 32'($unsigned(b_in[r][c].x))"))
            self.assertNotEqual(text, f.read_text())
            work = Path(tmp) / "w.matmul"
            work.write_text("matmul 8 8 8\n")
            with self.assertRaisesRegex(build.Failed, "of 64 results are wrong. The first is row"):
                rtl.why(backends.Request(path=work, target=str(bad)))
            with mock.patch.object(chip, "NAME", str(bad)), self.assertRaisesRegex(build.Failed, "The product is wrong, so there is no timing"):
                chip.run("8x8x8")

    def test_a_short_tile_must_wait_for_the_way_out(self):
        """Without that wait a tile writes over sums that haven't left. The product shows it, so the wait is needed; and it has a name when it happens."""
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "abacus"
            shutil.copytree(design.DESIGNS / "abacus", bad, ignore=shutil.ignore_patterns("__pycache__"))
            f = bad / "chip.sv"
            text = f.read_text()
            f.write_text(text.replace("assign out_free = !full && out_n <= 16'(m_rows) + 1;", "assign out_free = 1;"))
            self.assertNotEqual(text, f.read_text())
            with mock.patch.object(chip, "NAME", str(bad)), self.assertRaisesRegex(build.Failed, "The product is wrong"):
                chip.run("64x1x64")
        # 9 rows: the second row of tiles is one row high, so its stores are short and only the crossing is left to wait for
        said = [x["detail"] for work, bandwidth in (("9x1x64", 32), ("64x4x64", 16)) for x in chip.run(work, {"OVERLAP": 1, "MEM_BW": bandwidth})["reasons"]]
        self.assertTrue(any("sums aren't ready to go" in x for x in said), said)
        self.assertTrue(any("the last tile's sums are still going out" in x for x in said), said)

    def test_the_advice_can_be_tried(self):
        r = chip.run("64x64x64", {"BANKS": 1, "OVERLAP": 0})
        for cause, change in (("sharing", {"BANKS": 4}), ("dependency", {"OVERLAP": 1})):          # what is set is what the words are about
            self.assertEqual(next(t["set"] for t in r["tries"] if t["cause"] == cause), change)
        self.assertNotIn("OVERLAP", [k for t in chip.run("64x4x64", {"MEM_BW": 32})["tries"] for k in t["set"] or {}])
        self.assertEqual(r["reasons"][0]["cause"], "sharing")
        change = next(t["set"] for t in r["tries"] if t["cause"] == "sharing")
        self.assertLess(chip.run("64x64x64", {**r["settings"], **change})["cycles"], r["cycles"])
        for t in chip.run("8x64x8", {"MEM_LATENCY": 1, "GRID": 32, "PAD_KB": 256, "MEM_BW": 128})["tries"]:
            self.assertTrue(t["set"] is None or chip.full(t["set"]))

    def test_the_command(self):
        def said(*argv):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(chip.main(list(argv)), 0)
            return out.getvalue()
        self.assertIn("simulated", said("run", "8x8x8"))
        self.assertEqual(json.loads(said("run", "8x8x8", "--json"))["source"], "simulated")
        got = json.loads(said("compare", "8x8x8", "default", "BANKS=1", "--json"))
        self.assertEqual(got[1]["cycles"] - got[0]["cycles"], 8)
        self.assertIn("1.00x", said("compare", "8x8x8", "default", "BANKS=1"))
        got = json.loads(said("sweep", "8x8x8", "banks", "--values", "1,4", "--json"))
        self.assertEqual([p["value"] for p in got["points"]], [1, 4])
        self.assertIn("GRID=8", said("show"))
        self.assertIn("mul A 0", said("commands", "8x8x8"))
        self.assertIn("module chip", said("source", "chip.sv"))
        for bad in (["run", "8x8"], ["run", "8x8x8", "GRID"], ["run", "8x8x8", "GRID=9"], ["compare", "8x8x8", "default"], ["sweep", "8x8x8", "NOPE"], ["source", "nope.sv"]):
            with self.subTest(bad), self.assertRaises(SystemExit):
                chip.main(bad)

    def test_the_page(self):
        self.assertEqual(json.loads(json.dumps(api.API["chip_state"]({})))["params"]["GRID"]["default"], 8)
        got = api.API["chip_run"]({"work": [8, 8, 8], "settings": {"BANKS": 1}})
        self.assertEqual(got["settings"]["BANKS"], 1)
        for bad in ({}, {"work": "x"}, {"work": [8, 8, 8], "settings": 3}, {"work": [8, 8, 8], "settings": {"GRID": 9}}, {"work": [8, 8, 8], "settings": {"GRID": "8"}}):
            with self.subTest(bad), self.assertRaises(api.Refused):
                api.API["chip_run"](bad)


def held_out() -> int:
    """How many of the causes written down beforehand were right. Nothing is to be tuned on these sizes. The first set gave 7 of 8 on its first run; the miss
    (64 x 8 x 64) showed that a wait for two things at once was given to the wrong one. The second set was written after that was changed and before it ran.
    Those two are runs without OVERLAP. The third was written before the hardware for OVERLAP was: a cause, and how many times faster than without it."""
    for name, rows in json.loads((design.DESIGNS / "abacus/held_out.json").read_text()).items():
        if sys.argv[-1] in ("--held-out", name):
            held_out_set(name, rows)
    return 0


def held_out_set(name, rows):
    good = near = 0
    for c in rows:
        r = chip.run(c["work"], c["set"])
        good += r["main_cause"] == c["cause"]
        top = ", ".join(f"{k} {v:.0%}" for k, v in sorted({x["cause"]: sum(y["share"] for y in r["reasons"] if y["cause"] == x["cause"]) for x in r["reasons"]}.items(), key=lambda x: -x[1])[:3])
        print(f"{'ok ' if r['main_cause'] == c['cause'] else 'NO '} {'x'.join(map(str, c['work'])):<12} {chip.words(c['set']) or 'default':<48} expected {c['cause']:<11} got {r['main_cause']:<11} {r['cycles']:>9,} cycles: {top}", flush=True)
        if "faster" in c:
            before = chip.run(c["work"], {**c["set"], "OVERLAP": 0})["cycles"]
            (low, high), got = c["faster"], before / r["cycles"]
            near += low <= got <= high
            print(f"      {'ok ' if low <= got <= high else 'NO '} expected {low} to {high} times faster, got {got:.3f}: {before:,} to {r['cycles']:,}", flush=True)
    print(f"{name} set: {good} of {len(rows)} main causes as expected" + (f", {near} of {len(rows)} speed-ups in their range" if "faster" in rows[0] else ""), flush=True)


if __name__ == "__main__":
    home = tempfile.mkdtemp(prefix="chip-test-") if not os.environ.get("KERNEL_EXPLORER_HOME") else None
    if home:
        os.environ["KERNEL_EXPLORER_HOME"] = home
    try:
        if "--held-out" in sys.argv:
            raise SystemExit(held_out())
        unittest.main()
    finally:
        if home:
            shutil.rmtree(home, ignore_errors=True)
