"""Profiles by function: each format, damage, and what must not get through. Run: python3 -m unittest perf/backends/trace/tests/test_samples.py

go_hot.pb.gz and node_hot.cpuprofile are real: Go 1.27's pprof and Node.js wrote them on a Mac on 2026-12-24, of programs with one hot function. Only the folders
in them were blanked. The other formats are made up here from their documentation."""
import gzip
import json
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE.parent)]
import backends  # noqa: E402
import record  # noqa: E402
import trace_read  # noqa: E402
import trace_samples  # noqa: E402

PERF = """prog 1234/1235 [003] 100.000100:     250000 cycles:P: 
\t    55d0c0de1234 hot+0x14 (/home/ann/prog)
\t    55d0c0de2234 main+0x20 (/home/ann/prog)
\t    7f0000001234 __libc_start_main+0x80 (/usr/lib/libc.so.6)

my prog 1234 100.001100:     750000 cycles:P: 
\t    55d0c0de1238 hot(int, char*)+0x18 (/home/ann/prog)
  hot.c:12
\t    55d0c0de2234 main+0x20 (/home/ann/prog)

swapper     0 [001] 100.002: 1000000 cycles:P:  ffffffff81 intel_idle+0x5 ([kernel.kallsyms])
prog 1234/1235 [003] 100.003:     1 context-switches: 
\t    55d0c0de1234 hot+0x14 (/home/ann/prog)
"""
FOLDED = "main;work;hot (app.py:12) 60\nmain;work;cold (app.py:30) 10\nmain;poll 30\n"
CALLGRIND = """# callgrind format
version: 1
creator: callgrind-3.22.0
cmd: ./prog --password=hunter2
positions: line
events: Ir Dr

fl=(1) /home/ann/prog.c
fn=(1) main
10 100 5
+2 50 5
calls=3 40
* 9000 10
fn=(2) hot
40 8000 10
-1 1000 0
fn=(1)
12 50

totals: 9200 20
"""
SPEED = {"$schema": "https://www.speedscope.app/file-format-schema.json", "shared": {"frames": [{"name": "main", "file": "/home/ann/a.rb", "line": 1}, {"name": "hot", "file": "a.rb", "line": 9}]},
         "profiles": [{"type": "sampled", "name": "one", "unit": "milliseconds", "startValue": 0, "endValue": 4, "samples": [[0, 1], [0]], "weights": [3, 1]},
                      {"type": "evented", "name": "two", "unit": "milliseconds", "startValue": 0, "endValue": 6, "events": [{"type": "O", "frame": 0, "at": 0}, {"type": "O", "frame": 1, "at": 1}, {"type": "C", "frame": 1, "at": 5}, {"type": "C", "frame": 0, "at": 6}]}]}


class Samples(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)

    def why(self, name, data):
        f = self.dir / name
        f.write_bytes(data if isinstance(data, bytes) else (data if isinstance(data, str) else json.dumps(data)).encode())
        return backends.why(backends.Request(path=f), "trace")

    def top(self, rec):
        return rec["stages"][0]["name"], round(rec["stages"][0]["share"], 3)

    def test_a_real_go_profile(self):
        rec = self.why("cpu.pb.gz", (HERE / "go_hot.pb.gz").read_bytes())
        self.assertEqual(self.top(rec), ("main.hot", 0.831))
        self.assertEqual((rec["lines"][0]["file"], rec["lines"][0]["line"]), ("hot.go", 4))
        self.assertAlmostEqual(rec["metric"]["value"], 770)
        self.assertEqual(self.top(self.why("cpu.pb", gzip.decompress((HERE / "go_hot.pb.gz").read_bytes()))), ("main.hot", 0.831))

    def test_a_real_node_profile(self):
        rec = self.why("x.cpuprofile", (HERE / "node_hot.cpuprofile").read_bytes())
        self.assertEqual(rec["stages"][0]["name"], "hot")
        self.assertAlmostEqual({c["id"]: c["share"] for c in rec["causes"]}["waiting"], 0.29, 1)          # the program slept 300 of 1000 ms
        self.assertEqual((rec["lines"][0]["file"], rec["lines"][0]["line"]), ("hot.js", 1))

    def test_perf_script(self):
        rec = self.why("perf.txt", PERF)
        self.assertEqual(rec["metric"]["unit"], "cycles")
        self.assertEqual({s["name"]: s["share"] for s in rec["stages"]}, {"intel_idle": 0.5, "hot(int, char*)": 0.375, "hot": 0.125})
        self.assertEqual([(x["file"], x["line"]) for x in rec["lines"]], [("hot.c", 12)])
        self.assertEqual({c["id"]: c["share"] for c in rec["causes"]}, {"waiting": 0.5})
        self.assertNotIn("/home/ann", json.dumps(rec))

    def test_collapsed_stacks(self):
        rec = self.why("a.folded", FOLDED)
        self.assertEqual(self.top(rec), ("hot", 0.6))
        self.assertEqual(rec["lines"][0]["line"], 12)
        self.assertEqual(rec["causes"][0]["id"], "waiting")

    def test_callgrind_counts_and_is_not_time(self):
        rec = self.why("callgrind.out.12", CALLGRIND)
        self.assertEqual((rec["metric"]["unit"], rec["metric"]["value"]), ("instructions", 9200))         # the file's own total
        self.assertEqual(self.top(rec), ("hot", 0.978))
        self.assertEqual([(x["line"], x["function"]) for x in rec["lines"]], [(40, "hot"), (39, "hot"), (10, "main"), (12, "main")])
        self.assertNotIn("hunter2", json.dumps(rec))
        self.assertIn("not time", " ".join(rec["caveats"]))

    def test_speedscope_both_kinds(self):
        rec = self.why("a.speedscope.json", SPEED)
        self.assertAlmostEqual(rec["metric"]["value"], 10)
        self.assertEqual(self.top(rec), ("hot", 0.7))
        self.assertEqual({u["id"]: u["share"] for u in rec["units"]}, {"two": 0.6, "one": 0.4})

    def test_a_chrome_trace_as_a_bare_list(self):
        ev = [{"cat": "Node", "pid": 1, "tid": 2, "dur": 90, "ts": 10, "ph": "X", "name": "MatMul_kernel_time", "args": {}}, {"cat": "Node", "pid": 1, "tid": 2, "dur": 10, "ts": 100, "ph": "X", "name": "Add"}]
        for text in (json.dumps(ev), json.dumps(ev)[:-1] + ",\n"):                # as ONNX Runtime writes it, and from a tool that was stopped
            rec = self.why("onnx.json", text)
            self.assertAlmostEqual(rec["stages"][0]["share"], 0.9)

    def test_damage_is_refused_in_words(self):
        go = gzip.decompress((HERE / "go_hot.pb.gz").read_bytes())
        bad = [("a.pb", go[:-9]), ("b.pb", go[:300]), ("c.json", b"[1, 2]"), ("d.json", b'{"nodes": [], "startTime": 1}'), ("e.json", b"[" * 200000), ("f.json", b'{"a":' * 100000),
               ("g.json", b'[{"ph": "X", "name": "a", "ts": 0, "dur": Infinity}]'), ("h.folded", b"a;b nan\n"), ("i.folded", b"a;b -4\n"), ("j.gz", gzip.compress(b"x" * 100)[:-12])]
        for bad_doc in ({**SPEED, "profiles": [{**SPEED["profiles"][0], "samples": [[0, 7], [0]]}]}, {**SPEED, "profiles": [{**SPEED["profiles"][0], "weights": [1]}]}, {**SPEED, "profiles": []}, {**SPEED, "shared": {"frames": [3]}}):
            bad.append(("s.json", json.dumps(bad_doc).encode()))
        for name, data in bad:
            with self.assertRaises(trace_read.NotATrace, msg=f"{name} {data[:40]}"):
                self.why(name, data)

    def test_scrambled_bytes_are_an_answer_or_a_refusal(self):
        rng = random.Random(3)
        files = [gzip.decompress((HERE / "go_hot.pb.gz").read_bytes()), (HERE / "node_hot.cpuprofile").read_bytes(), PERF.encode(), FOLDED.encode(), CALLGRIND.encode(), json.dumps(SPEED).encode()]
        for data in files:
            for _ in range(150):
                b = bytearray(data)
                for _ in range(rng.choice((1, 3, 20))):
                    b[rng.randrange(len(b))] = rng.randrange(256)
                try:
                    rec = self.why("x", bytes(b[:rng.choice((len(b), rng.randrange(1, len(b))))]))
                except trace_read.NotATrace:
                    continue
                self.assertEqual(record.problems(rec), [])

    def test_a_small_file_that_unzips_to_a_huge_one(self):
        was, trace_read.MOST = trace_read.MOST, 1 << 20
        try:
            with self.assertRaisesRegex(trace_read.NotATrace, "unzips to over"):
                self.why("bomb.gz", gzip.compress(bytes(3 << 20)))
        finally:
            trace_read.MOST = was

    def test_names_lose_terminal_codes_and_folders(self):
        rec = self.why("a.folded", "main;e\x1b[2Jvil (/home/ann/x.py:3) 5\n")
        self.assertNotIn("\\u001b", json.dumps(rec))
        self.assertEqual(rec["lines"][0]["file"], "x.py")


if __name__ == "__main__":
    unittest.main()
