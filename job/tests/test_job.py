"""python3 job/tests/test_job.py. The made-up jobs against the answers written before them, the readers, one clock, and merging in any order. Takes a few seconds."""
from __future__ import annotations

import gzip
import json
import os
import random
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "planted"), str(HERE.parents[1] / "perf")]
import job_answer as answer  # noqa: E402
import job_clock as clock  # noqa: E402
import job_file  # noqa: E402
import job_links as links  # noqa: E402
import job_merge as merge  # noqa: E402
import job_part as part  # noqa: E402
import job_read as read  # noqa: E402
import job_view as view  # noqa: E402
import make  # noqa: E402
import mark  # noqa: E402
import record  # noqa: E402

CASES = {k: v for f in ("answers", "third_set") for k, v in json.loads((HERE.parent / f"planted/{f}.json").read_text(encoding="utf-8"))["cases"].items()}
MADE = {}


def job_of(name, folder=None):
    """The merged job of a made-up case, once for all tests."""
    if name not in MADE:
        at = Path(folder or tempfile.mkdtemp(dir=ROOM.name))
        make.write(name, at)
        extra = json.loads((at / "job.json").read_text()) if (at / "job.json").exists() else {}
        files, bad = merge.gather([p for p in sorted(at.iterdir()) if p.is_file() and p.name != "job.json"], at / "parts")
        assert not bad, bad
        MADE[name] = merge.merge(files, extra), files
    return MADE[name]


ROOM = tempfile.TemporaryDirectory()


class Planted(unittest.TestCase):
    """answers.json was written before the recordings. What it says must come out, and the saving must hold against the same job without its fault."""

    def test_answers(self):
        for name, want in CASES.items():
            with self.subTest(case=name, say=want["say"]):
                job, _ = job_of(name)
                found, late = answer.findings(job), answer.lateness(job)
                if want["pattern"] != "any":
                    self.assertEqual(late["pattern"], want["pattern"])
                who = [f for f in found if f["id"] == "late"]
                self.assertEqual([f["ranks"] if len(f["ranks"]) > 1 else f["ranks"][0] for f in who], [] if want["late"] is None else [want["late"]])
                if who:
                    self.assertEqual(who[0]["why"], want["why"])
                self.assertEqual(found[0]["id"] if found and found[0]["id"] in ("missing", want["first"]) or want["first"] else None, want["first"])
                if want.get("link"):
                    self.assertEqual(found[0]["link"], want["link"])
                if want.get("missing"):
                    self.assertEqual(part.ranks_in(job["missing"]), want["missing"])

    def test_savings(self):
        for name, want in CASES.items():
            if want["first"] in (None, "missing"):
                continue
            with self.subTest(case=name):
                true, said = make.true_saving(name), answer.findings(job_of(name)[0])[0]["at_most"]
                self.assertGreaterEqual(said, true - 0.01)
                self.assertLessEqual(said, true + 0.08)

    def test_records_are_valid_and_say_made_up(self):
        for name in CASES:
            rec = answer.to_record(job_of(name)[0], name, "0" * 16)
            self.assertEqual(record.problems(rec), [], name)
            self.assertIn("MADE UP", rec["target"]["detail"])
            self.assertTrue(any("MADE UP" in c for c in rec["caveats"]))

    def test_the_backends_cases(self):
        """What the record says to fix first has the planted cause. The shared grade compares shares of all devices' time instead, where computing stays unexplained, so it fails here."""
        here = HERE.parents[1] / "perf/backends/manydevices/planted"
        for c in json.loads((here / "cases.json").read_text()):
            rec = answer.to_record(job_file.Job(here / c["file"]).doc, c["file"], "0" * 16)
            self.assertEqual(rec["advice"][0]["cause"], c["cause"], c["file"])

    def test_clock_of_a7(self):
        """The planted offset and drift come back, and the true error is inside the one that is shown."""
        job, _ = job_of("a7")
        c = clock.Clocks()
        c.of, c.to = {int(k): v for k, v in job["clocks"]["of"].items()}, job["clocks"]["to"]
        base = make.BASE
        for t in (0, 500_000_000, 2_000_000_000):
            theirs = base + int(t + 3 * make.MS + 4e-5 * t)
            self.assertLessEqual(abs(c.one(6, theirs) - (base + t)), c.error(6))

    def test_machines_are_named(self):
        """The name of a rank's machine and the time its host works are two things: the page, the finding and the record all give the name."""
        doc = job_file.Job(HERE.parents[1] / "perf/backends/manydevices/planted/machine.job").doc
        self.assertEqual({x["node"] for x in doc["devices"]}, {"node0", "node1"})
        self.assertEqual(set(view.page(doc)["devices"]["node"]), {"node0", "node1"})
        first = answer.findings(doc)[0]
        self.assertIn("node", first["title"])
        self.assertEqual({u["id"] for u in answer.to_record(doc, "a job", "0" * 12)["units"] if u["kind"] == "machine"}, {"node0", "node1"})

    def test_small_answer(self):
        for name in CASES:
            self.assertLess(len(json.dumps(view.small(job_of(name)[0]))), 9000, name)
            self.assertIn("MADE UP", view.show(job_of(name)[0]))

    def test_chain_covers_the_run(self):
        for name in CASES:
            c = job_of(name)[0]["chain"]
            self.assertAlmostEqual(c["length"] / c["wall"], 1, delta=0.02, msg=name)


class Merging(unittest.TestCase):
    def test_any_order_and_any_grouping(self):
        job, files = job_of("b2")
        want = json.dumps(answer.findings(job), sort_keys=True), job["grid"], json.dumps(job["steps"]), json.dumps(job["ops"], sort_keys=True)
        was = merge.CHUNK
        try:
            for chunk in (1, 7, 64):
                merge.CHUNK = chunk
                some = files[:]
                random.Random(chunk).shuffle(some)
                got = merge.merge(some)
                self.assertEqual(json.dumps(answer.findings(got), sort_keys=True), want[0], chunk)
                self.assertEqual(got["grid"], want[1])
                self.assertEqual(json.dumps(got["steps"]), want[2])
                self.assertEqual(json.dumps(got["ops"], sort_keys=True), want[3])
        finally:
            merge.CHUNK = was

    def test_a_rank_twice_and_two_jobs(self):
        _, files = job_of("a1")
        at = Path(tempfile.mkdtemp(dir=ROOM.name))
        (at / "again.jobpart").write_bytes(Path(files[2]).read_bytes())
        got = merge.merge([*files, at / "again.jobpart"])
        self.assertEqual(got["n"], 8)
        self.assertTrue(any("twice" in p for p in got["problems"]))
        other = json.loads(Path(files[0]).read_bytes())
        other["part"].update(job="another", rank=9)
        (at / "other.jobpart").write_text(json.dumps(other))
        got = merge.merge([*files, at / "other.jobpart"])
        self.assertEqual(got["n"], 8)
        self.assertTrue(any("2 jobs" in p for p in got["problems"]))

    def test_nothing_to_join(self):
        at = Path(tempfile.mkdtemp(dir=ROOM.name))
        (at / "x.jobpart").write_text("{}")
        with self.assertRaises(merge.Refused):
            merge.merge([at / "x.jobpart"])

    def test_file(self):
        job, _ = job_of("a2")
        at = Path(tempfile.mkdtemp(dir=ROOM.name))
        a, b = job_file.write(at / "a.job", job), job_file.write(at / "b.job", job)
        self.assertEqual(a.read_bytes(), b.read_bytes())
        got = job_file.Job(a)
        self.assertEqual(json.dumps(answer.findings(got.doc)), json.dumps(answer.findings(job)))
        self.assertEqual(got.grid("own"), job["grid"]["own"])
        with self.assertRaises(job_file.Refused):
            got.grid("../job.json")
        (at / "c.job").write_bytes(a.read_bytes()[:500])
        with self.assertRaises(job_file.Refused):
            job_file.Job(at / "c.job")

    def test_a_timeline_from_the_parts(self):
        job, files = job_of("a5")
        at = job_file.write(Path(files[0]).parent / "x.job", job)
        got = job_file.Job(at).timeline(3, job["columns"]["loops"][0], 4)
        self.assertEqual(sum(p[0] == "comm" for p in got["pieces"]), 4)
        first = got["pieces"][0]
        self.assertEqual(first[0], "between")
        self.assertGreater(first[4]["input"], 25e6)
        with self.assertRaises(job_file.Refused):
            job_file.Job(at).timeline(99, None, 4)


class Clock(unittest.TestCase):
    def test_a_fit_and_its_bound(self):
        """Two clocks 5 ms apart and drifting by 1e-5, with all-reduces of 1 ms: the true offset must be inside the bound at every moment."""
        r = random.Random(1)
        a, b = {}, {}
        for i in range(200):
            t = i * 10_000_000
            came, out = (t + r.randrange(200_000), t + r.randrange(200_000)), t + 1_000_000
            there = lambda x: x + 5_000_000 + 1e-5 * x              # noqa: E731
            a["g", None, i, 0] = came[0], out, out
            b["g", None, i, 0] = there(came[1]), there(out + 300), there(out + 300)
        got = clock.fit(a, b)
        self.assertAlmostEqual(got["drift"], 1e-5, delta=2e-7)
        for i in (0, 100, 199):
            t = i * 10_000_000
            self.assertLessEqual(abs(got["offset"] + got["drift"] * (t - got["t0"]) - (5_000_000 + 1e-5 * t)), got["error"])
        self.assertEqual(got["broken"], 0)

    def test_sends_only(self):
        """Without an exchange of all, sends both ways bound the offset; one way alone doesn't."""
        both = [(0, None, 5_300_000), (0, 4_900_000, None)]
        got = clock.fit({}, {}, both)
        self.assertLessEqual(abs(got["offset"] - 5_000_000), got["error"])
        self.assertIsNone(clock.fit({}, {}, both[:1]))

    def test_nothing_ties_them(self):
        c = clock.Clocks().solve({"x": {}, "y": {}}, {0: "x", 1: "y"})
        self.assertEqual(c.one(0, 5), 5)
        self.assertIsNone(c.one(1, 5))
        self.assertIsNone(c.error(1))


def database(path, tables, views=()):
    db = sqlite3.connect(path)
    for name, (cols, rows) in tables.items():
        db.execute(f"CREATE TABLE {name} ({cols})")
        db.executemany(f"INSERT INTO {name} VALUES ({','.join('?' * len(rows[0]))})", rows)
    db.commit()
    db.close()


class Readers(unittest.TestCase):
    """Files in the forms the tools document, with made-up numbers. A real one has been read only for XProf (docs/PERF_JOB.md)."""

    def setUp(self):
        self.at = Path(tempfile.mkdtemp(dir=ROOM.name))

    def test_nsight(self):
        tid = lambda pid: pid * 0x1000000 + pid             # noqa: E731
        words = [(1, "layer"), (2, "ncclDevKernel_AllReduce_Sum_f32_RING"), (3, "step 0"), (4, "step 1"), (5, "ncclAllReduce")]
        ms = 1_000_000
        for rank, slow in ((0, 1), (1, 2)):
            k, n, api = [], [], []
            t, c = 0, 0
            for s in range(2):
                a = t
                w = 10 * ms * slow
                k.append((t, t + w, 0, 1, c := c + 1, tid(100 + rank)))
                end = a + 22 * ms
                api.append((c := c + 1, t + w, tid(100 + rank)))
                n.append((t + w - 10, t + w + 10, None, 5, tid(100 + rank), '{"Message size [bytes]": 4096}'))
                k.append((t + w, end, 0, 2, c, tid(100 + rank)))
                n.append((a, end, f"step {s}", None, tid(100 + rank), None))
                t = end
            database(self.at / f"rank{rank}.sqlite", {
                "StringIds": ("id INTEGER, value TEXT", words), "TARGET_INFO_SESSION_START_TIME": ("utcEpochNs INTEGER", [(make.BASE,)]), "TARGET_INFO_SYSTEM_ENV": ("name TEXT, value TEXT", [("Hostname", "node0")]),
                "TARGET_INFO_GPU": ("id INTEGER, name TEXT", [(0, "a made-up device")]), "NVTX_EVENTS": ("start INTEGER, end INTEGER, text TEXT, textId INTEGER, globalTid INTEGER, jsonText TEXT", n),
                "CUPTI_ACTIVITY_KIND_RUNTIME": ("correlationId INTEGER, start INTEGER, globalTid INTEGER", api),
                "CUPTI_ACTIVITY_KIND_KERNEL": ("start INTEGER, end INTEGER, deviceId INTEGER, shortName INTEGER, correlationId INTEGER, globalPid INTEGER", k)})
        files, bad = merge.gather(sorted(self.at.glob("*.sqlite")), self.at / "parts")
        self.assertEqual(bad, [])
        job = merge.merge(files)
        self.assertEqual((job["n"], job["tools"], job["kinds"], len(job["steps"])), (2, ["Nsight Systems"], ["gpu"], 2))
        self.assertEqual([(o["op"], o["bytes"], o["waiting"]["total"]) for o in job["ops"]], [("all_reduce", 4096, 20 * ms)])
        self.assertEqual(max(job["devices"], key=lambda d: d["caused"])["rank"], 1)

    def test_rocm(self):
        ms = 1_000_000
        for rank in (0, 1):
            w = (5 + 5 * rank) * ms
            database(self.at / f"rank{rank}.db", {"processes": ("hostname TEXT, pid INTEGER", [("node0", 7 + rank)]), "kernels": ("start INTEGER, end INTEGER, agent_type_index INTEGER, name TEXT", [(0, w, rank, "layer"), (w, 12 * ms, rank, "rcclAllReduce")]),
                                                  "memory_copies": ("start INTEGER, end INTEGER, dst_agent_type_index INTEGER, src_agent_type_index INTEGER, name TEXT, size INTEGER", [(0, ms, rank, 0, "MEMORY_COPY_HOST_TO_DEVICE", 64)]),
                                                  "regions": ("start INTEGER, end INTEGER, name TEXT", [(0, 12 * ms, "step 0")])})
        files, bad = merge.gather(sorted(self.at.glob("*.db")), self.at / "parts")
        self.assertEqual(bad, [])
        job = merge.merge(files)
        self.assertEqual([o["waiting"]["total"] for o in job["ops"]], [5 * ms])
        self.assertEqual(sum(d["copied"] for d in job["devices"]), 128)

    def test_agrees_with_the_trace_backend(self):
        """perf/backends/trace/ml_torch.py explains one PyTorch file, and job_read.py streams the same file for a job: they must see the same exchanges and steps."""
        here = Path(os.environ.get("JOB_TEST_TRACE", HERE.parents[1] / "perf/backends/trace"))
        if not (here / "ml_torch.py").is_file():
            self.skipTest("ml_torch.py isn't on this branch yet")
        sys.path[:0] = [str(here), str(here.parents[1])]
        import ml_torch
        for name in ("torch_comm.json.gz", "torch_loader.json.gz"):
            with self.subTest(name):
                file = here / "planted" / name
                theirs = ml_torch.read(ml_torch.parse(gzip.decompress(file.read_bytes())))
                mine = [e for _, e in read.events(file)]
                members = {e[1]: e[2] for e in mine if e[0] == "group"}
                self.assertEqual(sorted((e[1], e[2], e[3], e[5], e[7], members[e[4]]) for e in mine if e[0] == "comm"), sorted((t["start"], t["end"], t["op"], t["bytes"] or 0, t["seq"], t["ranks"]) for t in theirs.talks))
                meta = {}
                for e in mine:
                    if e[0] == "meta":
                        meta.update(e[1])
                self.assertEqual((meta.get("rank"), meta.get("world")), (theirs.part.get("rank"), theirs.part.get("world")))
                self.assertEqual(sorted((e[2], e[3], e[4]) for e in mine if e[0] == "step"), sorted(tuple(s[1:4]) for s in theirs.steps))

    def test_cut_log_and_no_job(self):
        make.write("a1", self.at)
        f = self.at / "part_00000.joblog"
        f.write_bytes(f.read_bytes()[:3000])
        got = part.summarise(f)
        self.assertTrue(any("cut short" in n for n in got[0]["notes"]))
        (self.at / "x.json").write_text('{"a": 1}')
        self.assertTrue(part.one((str(self.at / "x.json"), str(self.at)))[2])
        (self.at / "y.sqlite").write_bytes(b"SQLite format 3\0" + bytes(200))
        self.assertTrue(part.one((str(self.at / "y.sqlite"), str(self.at)))[2])

    def test_an_exchange_within_one_tick_of_the_steps_end(self):
        """The last rank to arrive can be through an all-reduce within one tick of the clock, and the step ends in that tick too. The order in the log says which step it was in."""
        with tempfile.TemporaryDirectory(dir=ROOM.name) as at:
            for rank, wait in ((0, 0), (1, 5000)):                          # rank 0 comes last, each time in the very tick in which the step ends
                out = [json.dumps({"job log": 1, "rank": rank, "world": 2, "host": "one", "kind": "cpu", "made_up": True, "clock": {"kind": "monotonic", "zero": 0}}), '["g","world",[0,1],"world"]']
                for n in range(6):
                    a = 1000000 * n
                    end = a + 1000000
                    out += [f'["c","all_reduce",{end - wait},{end},8,"world",null,null]'] * (2 if n == 3 and not wait else 1)
                    if n == 3 and wait:
                        out.append(f'["c","all_reduce",{end},{end},8,"world",null,null]')
                    out.append(f'["s",null,{n},{a},{end},1,null]')
                (Path(at) / f"part_{rank:05d}.joblog").write_text("\n".join([*out, '["end"]']) + "\n")
            files, bad = merge.gather(sorted(Path(at).glob("*.joblog")), Path(at) / "parts")
            job = merge.merge(files)
            self.assertEqual((bad, job["odd"], job["alone"]), ([], 0, 0))
            kept = Path(files[0])                                          # a summary that older code made isn't used again
            old = {**json.loads(kept.read_bytes()), "reader": "older"}
            kept.write_text(json.dumps(old))
            merge.gather(sorted(Path(at).glob("*.joblog")), Path(at) / "parts")
            self.assertEqual(json.loads(kept.read_bytes())["reader"], part.READER)
            doc = part.summarise(Path(at) / "part_00000.joblog")[0]
            rows = part.rows_of(doc["comms"], len(part.COMM))
            self.assertEqual([(r[3], r[4]) for r in rows], [(0, 0), (1, 0), (2, 0), (3, 0), (3, 1), (4, 0), (5, 0)])

    def test_one_clock_for_all_processes(self):
        for _ in range(2):
            a = mark.now()
            t = int(subprocess.run([sys.executable, "-c", "import mark; print(mark.now())"], cwd=Path(mark.__file__).parent, capture_output=True, text=True, timeout=30, check=True).stdout)
            self.assertTrue(a < t < mark.now(), "another process reads another clock")

    def test_marks(self):
        job = mark.start(self.at / "m", rank=0, world=1, name="x")
        for _ in job.steps([1, 2], items=5):
            with job.exchange("barrier"):
                pass
        job.end()
        kinds = [e[0] for _, e in read.events(self.at / "m/part_00000.joblog")]
        self.assertEqual((kinds.count("step"), kinds.count("comm")), (2, 2))
        self.assertGreaterEqual(kinds.count("input"), 2)

    def test_numa_and_links(self):
        for n, cpus in ((0, "0-3"), (1, "4-7")):
            (self.at / f"sys/node{n}").mkdir(parents=True)
            (self.at / f"sys/node{n}/cpulist").write_text(cpus + "\n")
        for t, cpu in ((1, 1), (2, 2), (3, 5)):
            (self.at / f"proc/task/{t}").mkdir(parents=True)
            (self.at / f"proc/task/{t}/stat").write_text(f"{t} (a b) S " + " ".join(["0"] * 35) + f" {cpu} 0\n")
        (self.at / "proc/numa_maps").write_text("7f00 default anon=40 N0=10 N1=30 kernelpagesize_kB=4\n7f10 default file=/N9=x N0=10\n")
        got = mark.numa(str(self.at / "proc"), str(self.at / "sys"))
        self.assertEqual((got["node"], got["remote_share"]), (0, 0.6))
        self.assertAlmostEqual(got["threads_away"], 1 / 3)
        t = self.at / "topology"
        t.mkdir()
        (t / "topo.txt").write_text("\tGPU0\tGPU1\tCPU Affinity\nGPU0\t X \tNV4\t0-63\nGPU1\tNV4\t X \t0-63\n")
        (t / "nvlink.txt").write_text("GPU 0: A\n\t Link 0: 25 GB/s\n\t Link 1: 25 GB/s\nGPU 1: A\n\t Link 0: 25 GB/s\n\t Link 1: 25 GB/s\n")
        self.assertEqual(links.limits(t)["inside a machine"]["bytes_per_second"], 50e9)
        (t / "topo.txt").write_text("\tGPU0\tGPU1\nGPU0\t X \tPHB\nGPU1\tPHB\t X \n")
        (t / "pcie.txt").write_text("index, name, a, b, c, d\n0, A, 1, 4, 16, 16\n1, A, 1, 4, 8, 16\n")
        self.assertEqual(links.limits(t)["inside a machine"]["bytes_per_second"], 1.969e9 * 8)


class Scaling(unittest.TestCase):
    def test_law(self):
        pts = [(n, n / (1 + 0.03 * (n - 1) + 0.0004 * n * (n - 1))) for n in (1, 2, 4, 8, 16)]
        got = view.usl(pts)
        self.assertAlmostEqual(got["serial"], 0.03, places=6)
        self.assertAlmostEqual(got["crosstalk"], 0.0004, places=7)
        self.assertGreaterEqual(min(view.usl([(1, 1), (2, 2.1), (4, 4.3), (8, 8.8)])[k] for k in ("serial", "crosstalk")), 0)

    def test_curve(self):
        jobs = []
        for n in (1, 2, 4, 8):
            at = Path(tempfile.mkdtemp(dir=ROOM.name))
            make.write_log(make.run(make.Job(n, seed=n, noise=0), make.simple(layer_ms=8, reduce_ms=1 if n > 1 else 0, items=lambda j, s: {r: 256 // j.n for r in range(j.n)})), at)
            files, _ = merge.gather(sorted(at.glob("*.joblog")), at / "parts")
            jobs.append(merge.merge(files))
        got = view.curve(jobs)
        self.assertEqual([p["n"] for p in got["points"]], [1, 2, 4, 8])
        self.assertGreater(got["points"][1]["efficiency"], got["points"][3]["efficiency"])
        self.assertEqual(got["fit"]["points"], 4)
        self.assertIn("modelled", got["answer"])
        with self.assertRaises(ValueError):
            view.curve(jobs[:1])


class Agent(unittest.TestCase):
    def test_the_pages_command(self):
        """The server's data-me already begins with python3."""
        self.assertNotIn("python3", (HERE.parent / "web/job.js").read_text(encoding="utf-8"))

    def test_the_tool(self):
        """What an agent gets for a job: the answer, small, and a plain refusal for what isn't there."""
        import io
        import mcp
        tool = mcp.Server(io.StringIO(), io.StringIO())
        planted = HERE.parents[1] / "perf/backends/manydevices/planted"
        got = tool.do_job({"folder": str(planted / "machine.job")})
        self.assertLess(len(json.dumps(got)), 16000)
        self.assertIn("node1", got["answer"])
        self.assertTrue(got["made_up"])
        self.assertIn("job/job", mcp.closeups.views(), "the close-up is offered: its `for` names a backend that exists")
        for args in ({}, {"folder": "machine.job"}, {"folder": str(planted / "none.job")}, {"folder": str(planted), "sizes": []}):
            with self.subTest(args), self.assertRaises(mcp.cli.Refused):
                tool.do_job(args)


if __name__ == "__main__":
    unittest.main()
