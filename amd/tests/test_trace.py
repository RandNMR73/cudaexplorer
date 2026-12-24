"""Runs written down step by step: python3 -m unittest amd/tests/test_trace.py   (the runs need `explorer.py amd-setup`)"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "amd")]
import amdapi  # noqa: E402
import amdcore  # noqa: E402
import amdemu  # noqa: E402
import amdtrace as t  # noqa: E402

READY = not amdemu.missing()
MUCH = (t.STEPS, t.ADDRESSES)
STRIDES = """kernel void k(global const float *restrict x, global float *restrict y, global uint *restrict one) {
  uint i = get_global_id(0);
  y[i] = x[i * 8];
  one[get_group_id(0)] = 1;
}"""
UNEVEN = """kernel void k(global uint *y) {
  uint i = get_global_id(0), n = i % 64, s = 1;
  for (uint j = 0; j < n; j++) s = s * 3 + y[i];
  y[i] = s;
}"""


def run(source, chip="gfx942", much=MUCH, **inputs):
    got = amdemu.run(source, chip, inputs=inputs, trace=much)
    return got, t.simulated(got)


@unittest.skipUnless(READY, "the emulator isn't set up: python3 explorer.py amd-setup")
class Simulated(unittest.TestCase):
    def test_every_step_is_written_down(self):
        """The trace adds up to the counts that the emulator keeps apart from it, on every chip."""
        for chip in amdemu.CHIPS:
            for f in sorted((ROOT / "amd/examples").glob("*.cl")):
                got = amdemu.run(f.read_text(), chip, trace=MUCH)
                tr = t.simulated(got)
                self.assertTrue(tr.whole)
                self.assertEqual(sorted(map(len, tr.steps)), sorted(n for _, n in got["each_wave"]), f.name)
                self.assertNotIn(-1, {r for s in tr.steps for r in s})
                rows = {}
                for s in tr.steps:
                    for r in s:
                        rows[r] = rows.get(r, 0) + 1
                self.assertEqual(rows, {r: a["runs"] for r, a in got["at"].items()})
                self.assertEqual(sum(bin(m).count("1") for w in tr.lanes for m in w), sum(a["lanes"] for a in got["at"].values()))
                self.assertEqual({tr.rows[s[-1]]["op"] for s in tr.steps}, {"s_endpgm"})

    def test_a_trace_changes_nothing(self):
        for source in (STRIDES, UNEVEN):
            a, b = (amdemu.run(source, keep=True, trace=m) for m in (None, MUCH))
            self.assertEqual([x.get("after") for x in a["args"]], [x.get("after") for x in b["args"]])
            self.assertEqual((a["instructions"], a["bytes_touched"]), (b["instructions"], b["bytes_touched"]))

    def test_strides_and_lines(self):
        _, tr = run(STRIDES, x=1024 * 8, y=1024, one=16)
        got = t.accesses(tr)
        at = {(x["place"], x["how"]): x for x in got["instructions"]}
        x, y = at["x", "r"], at["y", "w"]
        self.assertEqual((x["strides"], x["pattern"], x["lines"], x["lines_needed"]), ([[32, 16 * 63]], "32 bytes apart", 16, 2))      # 64 lanes, 8 floats apart: 2 KB, of which 256 bytes are used
        self.assertEqual((y["pattern"], y["lines"], y["lines_needed"], y["shared"]), ("side by side", 2, 2, 0))
        one = next(b for b in got["buffers"] if b["name"] == "one")
        self.assertEqual((one["touched"], one["fought"], one["same_bytes"], one["most_waves"]), (1, 1, 0, 16))                         # 16 waves write their own word on one line
        self.assertEqual({b["name"]: b["shared"] for b in got["buffers"]}, {"x": 0, "y": 0, "one": 1})
        first = t.wave(tr, 3)
        reads = [a for s in first["steps"] for a in s.get("access", []) if a["place"] == "x"]
        self.assertEqual([(a["first"], a["lanes"]) for a in reads], [(tr.waves[3]["group"] * 64 * 32, 64)])
        p = t.picture(tr, "y")
        self.assertEqual((p["from"], p["to"], p["each"]), (0, 4096, 128))
        self.assertEqual([[b for b, v in enumerate(w) if v] for w in p["waves"]], [[2 * w["group"], 2 * w["group"] + 1] for w in tr.waves])
        self.assertEqual({v for w in p["waves"] for v in w}, {0, 2})
        self.assertEqual(sum(p["sharers"]), 32)

    def test_lanes_go_off_one_by_one(self):
        """Lane n leaves the loop after n turns, so the loads in it run with 63, 62, ... 1 lanes."""
        _, tr = run(UNEVEN + "", y=128, grid=128)
        load = [x["row"] for x in t.accesses(tr)["instructions"] if x["how"] == "r" and x["place"] == "y"]
        on = [bin(m).count("1") for r, m in zip(tr.steps[0], tr.lanes[0]) if r in load]
        self.assertEqual(sorted(set(on)), [n for n in range(1, 65) if n in on])
        self.assertEqual(on, sorted(on, reverse=True))
        self.assertLess(t.waves(tr)["waves"][0]["lanes_on"], 0.8)
        self.assertEqual(len(t.waves(tr)["paths"]), 1)

    def test_a_wait_holds_what_the_compiler_says(self):
        """On a straight path, following the wave's own steps gives what amdcore.waits reads in the listing."""
        for chip in amdemu.CHIPS:
            _, tr = run(STRIDES, chip)
            steps, held = tr.steps[0], t.waits(tr, 0)
            self.assertTrue(held)
            for n, h in held.items():
                self.assertEqual(sorted({steps[s] for _, s in h["held"]}), tr.rows[steps[n]]["waits"], chip)

    def test_a_wait_in_a_loop_holds_this_turn_only(self):
        for chip in amdemu.CHIPS:
            _, tr = run((ROOT / "amd/examples/histogram.cl").read_text(), chip)
            page = t.wave(tr, 0, 0, 5000)["steps"]
            loads = [s for s in page if any(a["place"] == "keys" for a in s.get("access", []))]
            told = [(x["step"], s) for s in page for x in s.get("waits", []) if x["text"].startswith("global_load")]
            self.assertEqual([s["step"] for s in loads], [n for n, _ in told], chip)                                                    # each load is waited for once
            self.assertEqual({s["first_use"] is not None for _, s in told}, {True})
            meets = [s["meets"] for s in page if s.get("meets")]
            self.assertEqual(meets, [[w["id"] for w in tr.waves if w["group"] == tr.waves[0]["group"] and w["id"]]] * len(meets))
            self.assertTrue(meets)

    def test_a_long_run_says_it_was_cut(self):
        got, tr = run(STRIDES, much=(50, 100))
        self.assertFalse(tr.whole)
        self.assertEqual(sum(map(len, tr.steps)), 50)
        self.assertRegex(" ".join(t.waves(tr)["notes"]), "Only the first 50 of .*without their addresses")
        t.accesses(tr), t.strip(tr)

    def test_no_time_is_claimed(self):
        _, tr = run(STRIDES)
        for doc in (t.waves(tr), t.wave(tr, 0), t.accesses(tr), t.strip(tr), t.picture(tr, "x")):
            self.assertEqual((doc["source"], doc["order"]), ("simulated", "steps"))
            self.assertNotRegex(json.dumps(doc), r'"(cycles|start|stall|ns|time)"')

    def test_calls(self):
        ask = {"source": STRIDES, "inputs": {"y": 1024}}
        got = amdapi.waves(ask)
        self.assertEqual(len(got["strip"]["strips"]), len(got["waves"]))
        page = amdapi.wave({**ask, "wave": 1, "from": 2, "count": 3})
        self.assertEqual([s["step"] for s in page["steps"]], [2, 3, 4])
        n = next(s["step"] for s in t.wave(amdapi._trace(ask), 1)["steps"] if any(a["place"] == "x" for a in s.get("access", [])))
        self.assertEqual(len(amdapi.step({**ask, "wave": 1, "step": n})["access"][0]["each"]), 64)
        self.assertEqual(amdapi.memory({**ask, "buffer": "y"})["picture"]["buffer"], "y")
        for bad in ({"wave": 99}, {"wave": "1"}, {"wave": -1}):
            with self.assertRaises(amdcore.Refused):
                amdapi.wave({**ask, **bad})
        with self.assertRaises(amdcore.Refused):
            amdapi.step({**ask, "wave": 0, "step": 10 ** 9})


def recording(folder):
    """Two waves of a small loop as rocprofv3 lays them out. Made up: AMD publishes no real one."""
    code = [["; k", 0, 9, "", 1, 0, 0, 0, 0, 0], ["s_load_dwordx2 s[0:1], s[4:5], 0x0", 0, 10, "a.cpp:3", 1, 0, 2, 8, 0, 0], ["s_waitcnt lgkmcnt(0)", 0, 11, "a.cpp:3", 1, 8, 2, 400, 392, 0],
            ["global_load_dword v1, v0, s[0:1]", 0, 12, "a.cpp:4", 1, 12, 2, 8, 0, 0], ["s_waitcnt vmcnt(0)", 0, 14, "a.cpp:5", 1, 20, 2, 1600, 1592, 0], ["v_add_u32_e32 v1, 1, v1", 0, 15, "a.cpp:5", 1, 24, 2, 8, 0, 0], ["s_endpgm", 0, 16, "a.cpp:6", 1, 28, 2, 8, 0, 0]]
    (folder / "code.json").write_text(json.dumps({"code": code, "header": "ISA, _, LineNumber, Source, Codeobj, Vaddr, Hit, Latency, Stall, Idle"}))
    for simd, start, slow in ((0, 1000, 700), (1, 1100, 900)):
        steps = [[start, 1, 0, 4, 10], [start + 4, 9, 196, 200, 11], [start + 204, 4, 0, 4, 12], [start + 208, 9, slow - 4, slow, 14], [start + 208 + slow, 6, 0, 4, 15], [start + 212 + slow, 9, 0, 4, 16]]
        (folder / f"se0_sm{simd}_sl2_wv0.json").write_text(json.dumps({"wave": {"instructions": steps}}))
    return folder


class Recorded(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = recording(Path(tmp.name))

    def test_real_cycles(self):
        tr = t.recorded(self.folder)
        got = t.waves(tr)
        self.assertEqual((got["source"], got["order"], got["kernel"], got["chip"]), ("recorded", "cycles", "k", None))
        self.assertEqual([(w["start"], w["cycles"], w["cycles_waiting"], w["steps"]) for w in got["waves"]], [(0, 916, 900, 6), (100, 1116, 1100, 6)])
        wait = t.wave(tr, 1)["steps"][3]
        self.assertEqual((wait["start"], wait["cycles"], wait["stall"], [x["step"] for x in wait["waits"]], wait["first_use"]["step"]), (208, 900, 896, [2], 4))
        self.assertNotIn("lanes", wait)
        s = t.strip(tr, bins=1216)                       # a piece a cycle
        names = [s["names"][k] if k >= 0 else None for k in s["strips"][1]["kinds"]]
        self.assertEqual((names.index("smem"), names.count("wait"), names.count("vmem")), (100, 1100, 4))
        self.assertEqual(s["strips"][0]["kinds"][916:], [-1] * 300)

    def test_no_memory_map(self):
        with self.assertRaisesRegex(amdcore.Refused, "no addresses"):
            t.accesses(t.recorded(self.folder))

    def test_calls_and_refusals(self):
        got = amdapi.waves({"recording": str(self.folder)})
        self.assertEqual((len(got["waves"]), got["rows"][1]["op"]), (2, "s_waitcnt"))
        for bad in (self.folder / "none", ROOT / "amd/README.md"):
            with self.assertRaises(amdcore.Refused):
                amdapi.waves({"recording": str(bad)})
        for f in self.folder.glob("se*"):
            f.unlink()
        with self.assertRaisesRegex(amdcore.Refused, "no waves beside"):
            t.recorded(self.folder)


if __name__ == "__main__":
    unittest.main()
