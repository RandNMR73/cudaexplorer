"""The closer views of a saved report, and the chip facts: python3 perf/backends/tt/tests/test_views.py   (a few seconds, no card)

The logs written here hold numbers chosen by the test, to show that what a log has is drawn and what it lacks is said.
"""
import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "perf"), str(ROOT / "tt"), str(Path(__file__).resolve().parent)]
import backends  # noqa: E402

backends.load("tt")
import chip_facts  # noqa: E402
import made  # noqa: E402
import ttcore  # noqa: E402
from perf_backend_tt import chips, logs, memory, views  # noqa: E402

XY = (1, 1)


def streamed(folder, pops):
    """A log as the streaming profiler writes it: buffer 0 is pushed at 200 and 400 by NC, waited for and popped by T0."""
    log = made.Log(folder, arch="blackhole", mhz=1350)
    log.core(XY, 100, 1100)

    def mark(risc, number, t, buffer):
        log.row(XY, risc, number, t, buffer, 1, "", "TS_DATA", file="streaming")
    log.zone(XY, "TRISC_0", "SYNC-CB-WAIT", 110, 210, 1, file="streaming")
    mark("TRISC_0", 1008, 111, 0)
    for t in (200, 400):
        mark("NCRISC", 1000, t, 0)
    for t in pops:
        mark("TRISC_0", 1010, t, 0)
    log.save()


class Views(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name)

    def test_recorded_examples_are_labelled_and_complete(self):
        for what in ("blackhole-matmul", "wormhole-n300"):
            for run in views.runs(views.report(what)):
                got = views.grid(what, f"@{run['at']}")
                self.assertEqual((got["source"], len(got["cores"])), ("recorded", run["cores"]))
                kinds = {(t["x"], t["y"]): t["is"] for t in got["tiles"]}
                for c in got["cores"]:
                    self.assertEqual(kinds[c["x"], c["y"]], "tensix")
                    self.assertAlmostEqual(sum(k["share"] for k in c["causes"]) + c["unexplained"], 1, places=6)
                    one = views.core(what, f"@{run['at']}", (c["x"], c["y"]))
                    self.assertEqual((one["units"], one["buffers"]), ([], []))
                    self.assertLessEqual({"buffers", "counters", "units", "waits"}, {r["id"] for r in one["record"]})

    def test_the_grid_says_how_many_cores_are_missing(self):
        self.assertIn("ran on 110 cores and this log has the RISC-V times of 33", " ".join(views.grid("blackhole-matmul")["notes"]))

    def test_layout_has_the_documented_number_of_each_tile(self):
        for arch, want in (("wormhole_b0", {"tensix": 80, "dram": 18, "ethernet": 16, "pcie": 1, "arc": 1}),
                           ("blackhole", {"tensix": 140, "dram": 24, "ethernet": 14, "pcie": 2, "arc": 1, "security": 1, "l2cpu": 4})):
            tiles = list(chips.tiles(chips.CHIPS[arch]).values())
            self.assertEqual({k: tiles.count(k) for k in set(tiles) - {""}}, want)

    def test_a_buffer_fills_and_empties(self):
        streamed(self.folder, pops=(300, 500))
        got = views.core(str(self.folder), xy=XY)
        zero = 50
        b = got["buffers"][0]
        self.assertEqual((b["pushes"], b["pops"], b["too_empty"]), ([200 - zero, 400 - zero], [300 - zero, 500 - zero], [[110 - zero, 210 - zero, "T0"]]))
        self.assertEqual(b["level"], [[0, 0], [150, 1], [250, 0], [350, 1], [450, 0]])
        self.assertEqual(b["level_source"], "modelled")
        wait = next(z for l in got["lanes"] if l["id"] == "TRISC_0" for z in l["zones"])
        self.assertEqual((wait["is"], wait["buffer"]), ("front", 0))
        self.assertNotIn("buffers", {r["id"] for r in got["record"]})

    def test_no_level_is_made_up_when_pushes_and_pops_differ(self):
        for pops in ((500,), (150, 500)):       # fewer pops than pushes; a pop before anything was pushed
            with self.subTest(pops=pops), tempfile.TemporaryDirectory() as t:
                streamed(t, pops)
                self.assertIsNone(views.core(t, xy=XY)["buffers"][0]["level"])

    def test_the_same_number_in_an_ordinary_log_is_no_buffer(self):
        log = made.Log(self.folder)
        log.core(XY, 100, 1100)
        log.row(XY, "BRISC", 1000, 200, 0, 1, "", "TS_DATA")
        log.save()
        self.assertEqual(views.core(str(self.folder), xy=XY)["buffers"], [])

    def test_units_are_totals_and_own_zones_are_on_the_timeline(self):
        log = made.Log(self.folder)
        log.core(XY, 100, 1100, counters={"FPU_COUNTER": 700, "SFPU_COUNTER": 100})
        log.zone(XY, "TRISC_1", "my matmul", 300, 600, 1, line=12, file="compute.cpp")
        log.save()
        got = views.core(str(self.folder), xy=XY)
        self.assertEqual([(u["id"], u["busy"], u["of"]) for u in got["units"]], [("matrix", 700, 1000), ("vector", 100, 1000)])
        self.assertEqual([(z["name"], z["end"] - z["start"]) for l in got["lanes"] for z in l["zones"]], [("my matmul", 300)])
        self.assertIn("units", {r["id"] for r in got["record"]})

    def test_barriers_of_a_trace_from_the_same_run(self):
        log = made.Log(self.folder)
        log.core(XY, 100, 1100)
        log.save()
        made.trace(self.folder, [made.event("READ", XY, 200, (0, 0), 1024), made.event("READ_BARRIER_START", XY, 210), made.event("READ_BARRIER_END", XY, 700)])
        got = views.core(str(self.folder), xy=XY)
        self.assertEqual([(z["name"], z["start"], z["end"]) for l in got["lanes"] for z in l["zones"]], [("READ_BARRIER", 160, 650)])
        links = views.noc(str(self.folder))["links"]
        self.assertEqual({(l["noc"], l["x"], l["y"], *l["to"], l["bytes"]) for l in links}, {(0, 0, 0, 1, 0, 1024), (0, 1, 0, 1, 1, 1024)})     # right, then down

    def test_links_add_up_to_bytes_times_hops(self):
        got = views.noc("noc-allgather")
        self.assertEqual((got["source"], got["arch"]), ("recorded", "wormhole_b0"))
        chip = chips.CHIPS["wormhole_b0"]
        want = 0
        for e in logs.noc_trace(views.SAVED / "noc_allgather.json"):
            if e["bytes"] and e["dst"] and not e["type"].startswith(("FABRIC", "SEMAPHORE")):
                a, b = (e["dst"], e["src"]) if e["type"].startswith("READ") else (e["src"], e["dst"])
                want += e["bytes"] * chip.hops(a, b, e["noc"])
        self.assertEqual(sum(l["bytes"] for l in got["links"]), want)
        self.assertTrue(any("modelled" in n for n in got["notes"]))

    def test_a_report_without_a_trace_draws_no_links(self):
        got = views.noc("blackhole-matmul")
        self.assertEqual((got["links"], [r["id"] for r in got["record"]]), ([], ["noc"]))

    def test_plain_words_for_what_cannot_be_shown(self):
        for call, words in ((lambda: views.grid("nowhere"), "Recorded examples"), (lambda: views.grid("noc-allgather"), "NoC trace alone"), (lambda: views.grid("blackhole-matmul", "9"), "No program 9"),
                            (lambda: views.core("blackhole-matmul", None, (0, 0)), "no core 0,0")):
            with self.assertRaisesRegex(logs.BadLog, words):
                call()

    def test_commands(self):
        for argv in (["grid"], ["core", "--core", "1,2"], ["noc"], ["grid", "wormhole-n300", "--run", "2048"], ["noc", "blackhole-matmul"], ["grid", "--list"], ["grid", "blackhole-matmul", "--list"]):
            for more in ([], ["--json"]):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(views.main(argv + more), 0)
                if more:
                    json.loads(out.getvalue())
                elif "--list" not in argv:
                    self.assertIn("recorded", out.getvalue())
        for argv in (["core", "--core", "1"], ["grid", "nowhere"]):
            with self.assertRaises(SystemExit) as stop:
                views.main(argv)
            self.assertIsInstance(stop.exception.code, str)


class Facts(unittest.TestCase):
    def test_files_match_their_source_and_the_shared_format(self):
        for chip in chip_facts.NAMES:
            got = json.loads(chip_facts.path(chip).read_text(encoding="utf-8"))
            self.assertEqual(got, chip_facts.build(chip), "run python3 tt/chip_facts.py")
            self.assertEqual((got["id"], got["kind"]), (chip, "accelerator"))
            ids = [u["id"] for u in got["units"]]
            self.assertEqual(len(ids), len(set(ids)))
            self.assertLessEqual({u["parent"] for u in got["units"]}, {None, *ids})
            names = [(f["unit"], f["name"]) for f in got["facts"]]
            self.assertEqual(len(names), len(set(names)))
            self.assertEqual({u for u, _ in names}, set(ids) - {"arc", "security"}, "a unit without a fact")
            for f in got["facts"]:
                with self.subTest(chip=chip, fact=f["name"]):
                    self.assertIn(f["unit"], ids)
                    self.assertIn(f["kind"], ("documented", "modelled", "unknown"))         # nobody has measured one here
                    self.assertTrue(f["source"].startswith("https://github.com/tenstorrent/"))
                    self.assertNotIn("ttsim", json.dumps(f))
                    self.assertEqual(f["value"] is None, f["kind"] == "unknown")
                    self.assertTrue(f["note"] or f["kind"] == "documented")
            for c in got["curves"]:
                self.assertIn(c["unit"], ids)
                self.assertTrue(c["kind"] and c["source"] and c["points"])

    def test_every_fact_is_on_the_page_it_cites(self):
        docs = ttcore.HOME / f"tt-isa-{ttcore.DOCS['commit'][:12]}"
        if not docs.is_dir():
            self.skipTest("Tenstorrent's documentation isn't here")
        self.assertEqual(chip_facts.check(docs), [])
        before = chip_facts.BOTH[0]
        chip_facts.BOTH[0] = (*before[:5], "words that aren't there", before[6])
        try:
            self.assertEqual(len(chip_facts.check(docs)), 1)
        finally:
            chip_facts.BOTH[0] = before
        real = chip_facts.memory
        try:
            chip_facts.memory = lambda chip: [m | ({"size": m["size"] | {"words": "words that aren't there"}} if m["id"] == "l1" else {}) for m in real(chip)]
            self.assertEqual(len(chip_facts.check(docs)), 2, "one for each chip")
        finally:
            chip_facts.memory = real


class Memory(unittest.TestCase):
    """The memory view, on one real memory report and on others written here."""
    ALL = [(x, y) for x in range(2) for y in range(2)]

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.folder = Path(t.name)

    def report(self, programs, **k):
        log = made.Log(self.folder)
        for i, p in enumerate(programs):
            log.core(XY, 1000 * i + 100, 1000 * i + 900, run=p["run"])
        log.save()
        made.names(self.folder, [(p["run"], p["op"]) for p in programs])
        made.memory(self.folder / "db.sqlite", programs, **k)
        return str(self.folder)

    MATMUL = {"op": "Matmul", "run": 7, "tensors": [(1_400_000, 4096, None, "input"), (1_300_000, 8192, [(0, 0)], "output")], "buffers": [(100_000, 6144, [(0, 0), (1, 0)]), (106_144, 2048, [(0, 0)])]}

    def test_every_byte_is_accounted_for_once(self):
        got = views.memory(self.report([self.MATMUL]))["l1"]
        self.assertEqual(sorted(tuple(c) for m in got["maps"] for c in m["cores"]), sorted(self.ALL))
        for m in got["maps"]:
            at = 0
            for p in m["pieces"]:
                self.assertEqual(p["start"], at)
                at = p["end"]
            self.assertEqual((at, sum(m["bytes"].values())), (got["size"], got["size"]))
        first = got["maps"][0]
        self.assertEqual((first["cores"], first["bytes"]["tensor"], first["bytes"]["buffer"], first["ran"]), ([[0, 0]], 12288, 8192, True))
        self.assertEqual([(p["name"], p.get("role")) for p in first["pieces"] if p["kind"] == "tensor"], [("Tensor 2", "output"), ("Tensor 1", "input")])
        self.assertEqual({tuple(map(tuple, m["cores"])): m["bytes"]["buffer"] for m in got["maps"]}, {((0, 0),): 8192, ((1, 0),): 6144, ((0, 1), (1, 1)): 0})

    def test_a_launch_from_the_cache_leaves_no_gap_called_free(self):
        got = views.memory(self.report([self.MATMUL | {"buffers": None}]))
        self.assertFalse(got["l1"]["buffers"])
        self.assertEqual({p["kind"] for m in got["l1"]["maps"] for p in m["pieces"]}, {"system", "tensor", "unknown"})
        self.assertIn(memory.NO_BUFFERS, got["notes"])

    def test_programs_are_matched_by_number_or_by_name_and_order_or_not_at_all(self):
        two = [self.MATMUL, self.MATMUL | {"run": 9, "buffers": [(100_000, 4096, [(0, 0)])]}]
        for numbered in (True, False):
            self.report(two, numbered=numbered) if numbered else (self.setUp(), self.report(two, numbered=False))
            for run, size in ((7, 8192), (9, 4096)):
                got = views.memory(str(self.folder), str(run))
                self.assertEqual(got["l1"]["maps"][0]["bytes"]["buffer"], size)
                self.assertEqual(any("matched by its name" in n for n in got["notes"]), not numbered)
        self.setUp()
        self.report(two[:1], numbered=False)
        made.names(self.folder, [(7, "Softmax")])
        got = views.memory(str(self.folder))
        self.assertIsNone(got["l1"])
        self.assertTrue(any("doesn't say which operation" in n for n in got["notes"]))

    def test_without_pages_the_cores_come_from_the_shard_grid(self):
        got = views.memory(self.report([self.MATMUL], pages=False))["l1"]
        self.assertEqual([m["cores"] for m in got["maps"] if any(p.get("role") == "output" for p in m["pieces"])], [[[0, 0]]])

    def test_a_memory_report_alone(self):
        path = str(made.memory(self.folder / "db.sqlite", [self.MATMUL]))
        for what in (path, str(self.folder)):
            got = views.memory(what)
            self.assertEqual((got["arch"], got["run"]["cycles"], got["l1"]["maps"][0]["bytes"]["buffer"]), ("wormhole_b0", None, 8192))
            self.assertIn("L1 by address", views.memory_text(got))
        self.assertEqual([o["op"] for o in views.operations(path)], ["ttnn.matmul"])
        with self.assertRaises(logs.BadLog):
            views.memory(path, "99")
        (self.folder / "other.sqlite").write_text("no database")
        with self.assertRaises(logs.BadLog):
            views.memory(str(self.folder / "other.sqlite"))

    def pieces(self, got, xy):
        return next(m["pieces"] for m in got["l1"]["maps"] if list(xy) in m["cores"])

    def test_a_real_report_is_drawn_where_its_own_tables_say(self):
        """The recorded Blackhole report, which files its circular buffers under another number for the chip than all else."""
        con = sqlite3.connect(str(views.SAVED / "blackhole_matmul/db.sqlite"))
        self.addCleanup(con.close)
        for run, op in (("3072", 8), ("4096", 15)):
            got = views.memory("blackhole-matmul", run)
            want = {(x, y, a, a + n) for x, y, a, n in con.execute("SELECT core_x, core_y, address, chunk_size FROM buffer_chunks WHERE operation_id = ?", (op,))}
            drawn = {(x, y, p["start"], p["end"]) for m in got["l1"]["maps"] for x, y in m["cores"] for p in m["pieces"] if p["kind"] == "tensor"}
            self.assertEqual(drawn, want)
            self.assertEqual(len({(x, y) for x, y, *_ in drawn}), 110)
            self.assertFalse([p for m in got["l1"]["maps"] for p in m["pieces"] if p.get("over")])
        got = views.memory("blackhole-matmul", "3072")
        graph = json.loads(con.execute("SELECT captured_graph FROM captured_graph WHERE operation_id = 8").fetchone()[0])
        made = [n["params"] for n in graph if n["node_type"] == "circular_buffer_allocate"]
        self.assertEqual({p["device_id"] for p in made}, {0})
        self.assertEqual([(p["start"], p["end"] - p["start"]) for p in self.pieces(got, (7, 7)) if p["kind"] == "buffer"], [(int(p["address"]), int(p["size"])) for p in made])
        self.assertEqual([p for p in self.pieces(got, (8, 7)) if p["kind"] == "buffer"], [])
        self.assertEqual([(p["name"], p["role"]) for p in self.pieces(got, (0, 0)) if p["kind"] == "tensor"], [("Tensors 54 and 55", "input and output"), ("Tensor 43", "input"), ("Tensor 40", "input")])

    def test_sizes_worked_out_agree_with_the_recorded_ones(self):
        got = views.memory("blackhole-matmul", "4096")
        fullest = {p["role"]: max(q["end"] - q["start"] for m in got["l1"]["maps"] for q in m["pieces"] if q.get("role") == p["role"]) for m in got["l1"]["maps"] for p in m["pieces"] if p["kind"] == "tensor"}
        size = {s["name"]: s["each"] for s in got["sizes"] if s["kind"] == "tensor"}
        self.assertEqual((size["Input 0"], size["Output 0"]), (fullest["input"], fullest["output"]))
        self.assertIn(memory.NO_BUFFERS, got["notes"], "the matmul wasn't from the cache and has none recorded all the same")

    def test_a_memory_report_alone_opens_on_the_chip_in_use(self):
        got = views.memory(str(views.SAVED / "blackhole_matmul/db.sqlite"), "8")
        self.assertEqual((got["run"]["chip"], got["l1"]["maps"][0]["bytes"]["tensor"], got["l1"]["maps"][0]["bytes"]["buffer"]), (1, 233472, 458752))
        self.assertTrue(any("Its device logs call it 0" in n for n in got["notes"]))

    def test_buffers_filed_under_a_chip_nobody_names_are_not_guessed(self):
        path = made.memory(self.folder / "db.sqlite", [self.MATMUL])
        with sqlite3.connect(str(path)) as con:
            text = con.execute("SELECT captured_graph FROM captured_graph").fetchone()[0]
            nodes = json.loads(text)
            for n in nodes:
                if n["node_type"] == "circular_buffer_allocate":
                    n["params"]["device_id"] = 5
            con.execute("UPDATE captured_graph SET captured_graph = ?", (json.dumps(nodes),))
        con.close()
        got = views.memory(str(path))
        self.assertFalse(got["l1"]["buffers"])
        self.assertTrue(any("filed under chip 5" in n for n in got["notes"]))

    def test_two_chips_that_swap_numbers_and_differ_are_not_guessed(self):
        path = made.memory(self.folder / "db.sqlite", [self.MATMUL])
        with memory.Book(path) as book:
            book.physical = lambda: {0: 1, 1: 0}
            a, b = [{"address": 1}], [{"address": 2}]
            self.assertEqual(book.buffers({"freed": {0, 1}, "buffers": {0: a, 1: a}}, 0), (a, ""))
            got, why = book.buffers({"freed": {0, 1}, "buffers": {0: a, 1: b}}, 0)
            self.assertEqual((got, "two ways" in why), ([], True))

    def test_more_than_memory_can_move_is_never_a_share_of_its_peak(self):
        run, chip = types.SimpleNamespace(), chips.CHIPS["blackhole"]
        one = {"name": "Input 0", "place": "dram", "bytes": 512_004_096}
        got = memory.flows(run, None, chip, chip.clock, 44_936, {}, [one])["dram"]
        self.assertEqual([(t["bytes"], t["of_peak"]) for t in got], [(512_004_096, None)])
        self.assertIsNone(memory.used("dram", got))

    def test_an_example_without_a_memory_report_has_sizes_but_no_addresses(self):
        self.assertIsNone(views.memory("wormhole-n300")["l1"])
        got = views.memory("blackhole-matmul")
        self.assertEqual(got["source"], "recorded")
        size = {s["name"]: s for s in got["sizes"]}
        self.assertEqual((size["Kernel of B"]["bytes"], size["Kernel of B"]["source"]), (3268, "recorded"))
        # 8 x 512 x 1024 values of 2 bytes; 12,288 tiles of 1,088 bytes over 110 cores, 112 on the fullest
        self.assertEqual((size["Input 0"]["bytes"], size["Output 0"]["bytes"], size["Output 0"]["each"], size["Output 0"]["source"]), (8 * 512 * 1024 * 2, 12288 * 1088, 112 * 1088, "modelled"))
        dram = next(m for m in got["levels"] if m["id"] == "dram")["traffic"]
        self.assertEqual([(t["bytes"], t["source"]) for t in dram], [((3072 + 96) * 1088, "modelled")])
        self.assertAlmostEqual(dram[0]["of_peak"], (3072 + 96) * 1088 / got["run"]["seconds"] / 512e9, places=9)
        self.assertLessEqual({"noc", "counters", "l1"}, {r["id"] for r in got["record"]})
        self.assertIn("layout", {r["id"] for r in views.memory("wormhole-n300")["record"]})

    def test_a_trace_gives_the_bytes_between_levels(self):
        got = {m["id"]: m["traffic"] for m in views.memory("noc-allgather")["levels"]}
        self.assertEqual([t["bytes"] for t in got["dram"][:2]], [5440, 0])
        self.assertEqual(sum(t["bytes"] for t in got["dram"][2:]), 5440)
        used = {m["id"]: m["used"] for m in views.memory("noc-allgather")["levels"]}
        self.assertEqual((used["dram"], used["l1"], used["dst"]), (got["dram"][0]["of_peak"], max(t["of_peak"] for t in got["l1"]), None))
        self.assertTrue(all(t["source"] == "recorded" for t in got["dram"] + got["l1"]))

    def test_counters_say_busy_and_never_bytes(self):
        log = made.Log(self.folder, arch="blackhole", mhz=1350)
        log.core(XY, 100, 1100, counters={"UNPACK0_BUSY_THREAD0": 250, "PACKER_BUSY": 100})
        log.save()
        got = {m["id"]: m["traffic"] for m in views.memory(str(self.folder))["levels"]}
        self.assertEqual([(t["busy"], t["bytes"]) for i in ("srca", "dst") for t in got[i]], [(0.25, None), (0.1, None)])
        self.assertEqual(got["srcb"], [])

    def test_the_levels_say_what_is_a_cache(self):
        self.assertEqual({m["id"]: m["each"] for m in memory.levels(chips.CHIPS["blackhole"]) if m["each"] > 1},
                         {"icache_big": 3, "icache_small": 2, "dcache": 5, "local_big": 2, "local_small": 3, "cpu_l2": 4, "cpu_l1d": 4, "cpu_l1i": 4, "cpu_tlb2": 4, "cpu_dtlb": 4, "cpu_itlb": 4})
        for chip in chip_facts.NAMES:
            levels = {m["id"]: m for m in chip_facts.build(chip)["memory"]}
            self.assertEqual(levels["l1"]["kind"], "scratchpad")
            self.assertEqual("dcache" in levels, chip == chip_facts.BH)
            for m in levels.values():
                self.assertIn(m["kind"], ("cache", "scratchpad", "buffer", "tlb", "main"))
                self.assertTrue(m["next"] is None or m["next"] in levels)
                self.assertLessEqual(set(m), {"id", "name", "kind", "next", "about", "holds", "for", "count", "shared_by", "size", "line", "ways", "sets", "banks", "write", "inclusive", "replacement",
                                              "latency", "bandwidth", "misses_in_flight", "coherent"}, "cache/FORMAT.md has no other fields")
                self.assertGreaterEqual(m["count"]["value"], 1)
                for key, v in chip_facts.values(m):
                    self.assertLessEqual(set(v), {"value", "unit", "kind", "source", "note"})
                    self.assertIn(v["kind"], ("documented", "modelled", "unknown"))
                    self.assertTrue(v["source"])
                    if v["value"] is None:
                        self.assertTrue(v["kind"] == "unknown" and v["note"], (chip, m["id"], key))
                if m["kind"] == "cache" and "sets" in m:
                    self.assertEqual(m["size"]["value"], m["sets"]["value"] * m["ways"]["value"] * m["line"]["value"])


if __name__ == "__main__":
    unittest.main()
