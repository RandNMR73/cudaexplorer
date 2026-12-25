"""Makes the jobs that job/planted/answers.json describes. All of it is MADE UP: a simulation, not a machine. Every file says so inside.

    python3 job/planted/make.py FOLDER [CASE...]
"""
from __future__ import annotations

import gzip
import json
import random
import sys
from pathlib import Path

MS = 1_000_000


class Job:
    """Ranks that compute, exchange and wait, on one true clock in ns. A rank's file is written in its own machine's clock."""

    def __init__(self, n, steps=12, per_host=8, seed=1, kind="gpu", noise=0.02, world=True):
        self.n, self.steps, self.per_host, self.kind, self.noise = n, steps, per_host, kind, noise
        self.r = random.Random(seed)
        self.now, self.rows, self.clock = [0] * n, [[] for _ in range(n)], {}
        self.groups = {}
        self.group("world", range(n))

    def group(self, name, ranks):
        self.groups[name] = list(ranks)
        return name

    def work(self, rank, ns, name="layer", items=None):
        a = self.now[rank]
        self.now[rank] = a + max(0, int(ns * self.r.gauss(1, self.noise)))
        self.rows[rank].append(["w", a, self.now[rank], name, items])

    def input(self, rank, ns):
        a = self.now[rank]
        self.now[rank] = a + int(ns * self.r.gauss(1, self.noise))
        self.rows[rank].append(["i", a, self.now[rank], "batch"])

    def host(self, rank, ns):
        a = self.now[rank]
        self.now[rank] = a + int(ns * self.r.gauss(1, self.noise))
        self.rows[rank].append(["h", a, self.now[rank], "logging"])

    def together(self, op, group, size, ns):
        """Everyone leaves when the data has moved, which begins when the last one is there."""
        ranks = self.groups[group]
        at = max(self.now[r] for r in ranks) + int(ns * self.r.gauss(1, 0.02))
        for r in ranks:
            out = at + self.r.randrange(0, 2000)
            self.rows[r].append(["c", op, self.now[r], out, size, group, None])
            self.now[r] = out

    def send(self, a, b, size, ns, wait=True):
        """A send that is done when its receiver has the data."""
        begin = max(self.now[a], self.now[b])
        end = begin + int(ns * self.r.gauss(1, 0.02))
        self.rows[a].append(["c", "send", self.now[a], end, size, "world", b])
        self.rows[b].append(["c", "recv", self.now[b], end, size, "world", a])
        self.now[a] = self.now[b] = end

    def ring(self, size, ns_of):
        """Every rank sends to the next, all at once."""
        start = self.now[:]
        for a in range(self.n):
            b = (a + 1) % self.n
            end = max(start[a], start[b]) + int(ns_of(a, b) * self.r.gauss(1, 0.02))
            self.rows[a].append(["c", "send", start[a], end, size, "world", b])
            self.rows[b].append(["c", "recv", start[b], end, size, "world", a])
            self.now[a], self.now[b] = max(self.now[a], end), max(self.now[b], end)

    def begin(self, step):
        self.first = getattr(self, "first", None) or {}
        for r in range(self.n):
            if step:
                self.rows[r].append(["s", None, step - 1, self.first[r], self.now[r]])
            self.first[r] = self.now[r]

    def length(self):
        return max(self.now)

    def local(self, rank, t):
        ahead, drift = self.clock.get(rank // self.per_host, (0, 0.0))
        return int(t + ahead + drift * t)


def run(j, step):
    for s in range(j.steps):
        j.begin(s)
        step(j, s)
    j.begin(j.steps)
    return j


BASE = 1_760_000_000_000_000_000


def write_log(j, folder, skip=()):
    for r in range(j.n):
        if r in skip:
            continue
        t = lambda x: j.local(r, x)             # noqa: B023,E731
        out = [{"job log": 1, "made_up": True, "kind": j.kind, "rank": r, "world": j.n, "local_rank": r % j.per_host, "host": f"node{r // j.per_host}", "device": f"cuda:{r % j.per_host}" if j.kind == "gpu" else None, "job": "made-up",
                "process": 1000 + r, "clock": {"kind": "unix", "zero": BASE}, "machine": "a made-up device"}]
        out += [["g", k, g, k] for k, g in j.groups.items() if r in g]
        items = 0
        for x in j.rows[r]:
            if x[0] == "w":
                out.append(["w", t(x[1]), t(x[2]), x[3]])
                items += x[4] or 0
            elif x[0] in "ih":
                out.append([x[0], t(x[1]), t(x[2]), x[3], 0])
            elif x[0] == "c":
                out.append(["c", x[1], t(x[2]), t(x[3]), x[4], x[5], x[6], None])
            else:
                out.append(["s", x[1], x[2], t(x[3]), t(x[4]), items or None, None])
                items = 0
        (folder / f"part_{r:05d}.joblog").write_text("\n".join(map(json.dumps, [*out, ["end"]])) + "\n")


def write_torch(j, folder, skip=(), names=("aten_mm", "gelu", "norm", "attention")):
    """In the form of PyTorch's traces. The numbers are as made up as everywhere here."""
    dtype, seq = "Float", {}
    for r in range(j.n):
        if r in skip:
            continue
        ev, k, seq = [], 0, {}
        us = lambda x: j.local(r, x) / 1000             # noqa: B023,E731
        dev, pid = r % j.per_host, r % j.per_host
        for x in j.rows[r]:
            k += 1
            if x[0] == "w":
                cut = [x[1] + (x[2] - x[1]) * i // len(names) for i in range(len(names) + 1)]
                ev += [{"ph": "X", "cat": "kernel", "name": n, "pid": pid, "tid": 7, "ts": us(a), "dur": round(us(b) - us(a), 3), "args": {"device": dev, "stream": 7, "External id": k}} for n, a, b in zip(names, cut, cut[1:])]
            elif x[0] == "i":
                ev.append({"ph": "X", "cat": "user_annotation", "name": "enumerate(DataLoader)#_MultiProcessingDataLoaderIter.__next__", "pid": 1000 + r, "tid": 1000 + r, "ts": us(x[1]), "dur": us(x[2]) - us(x[1])})
            elif x[0] == "c":
                g = j.groups[x[5]]
                seq[x[5]] = seq.get(x[5], 0) + 1
                ev.append({"ph": "X", "cat": "cpu_op", "name": "record_param_comms", "pid": 1000 + r, "tid": 1000 + r, "ts": us(x[2]) - 5, "dur": 4, "args": {"External id": k}})
                ev.append({"ph": "X", "cat": "kernel", "name": "ncclDevKernel_AllReduce_Sum_f32_RING", "pid": pid, "tid": 20, "ts": us(x[2]), "dur": round(us(x[3]) - us(x[2]), 3),
                           "args": {"device": dev, "stream": 20, "External id": k, "Collective name": x[1], "In msg nelems": x[4] // 4, "Out msg nelems": x[4] // 4, "Group size": len(g), "dtype": dtype, "Process Group Name": x[5],
                                    "Process Group Description": x[5], "Process Group Ranks": str(g), "Seq": seq[x[5]]}})
            else:
                ev.append({"ph": "X", "cat": "user_annotation", "name": f"ProfilerStep#{x[2]}", "pid": 1000 + r, "tid": 1000 + r, "ts": us(x[3]), "dur": us(x[4]) - us(x[3])})
        doc = {"schemaVersion": 1, "made_up": True, "host": f"node{r // j.per_host}", "deviceProperties": [{"id": dev, "name": "a made-up device", "totalMemory": 1 << 35}], "distributedInfo": {"backend": "nccl", "rank": r, "world_size": j.n},
               "displayTimeUnit": "ms", "baseTimeNanoseconds": BASE, "traceEvents": ev}
        with gzip.open(folder / f"trace_{r:05d}.pt.trace.json.gz", "wt", compresslevel=1) as f:
            json.dump(doc, f)


def simple(slow=None, by=1.0, items=None, wait=None, reduce_ms=1.5, layers=4, layer_ms=8, input_ms=1.0):
    """A step: a batch, layers of work with an all-reduce after each."""
    def step(j, s):
        for r in range(j.n):
            j.input(r, (wait or {}).get(r, input_ms) * MS)
        many = items(j, s) if items else {}
        for _ in range(layers):
            for r in range(j.n):
                n = many.get(r, 32)
                j.work(r, layer_ms * MS * n / 32 * (by if r == slow else 1), items=n)
            j.together("all_reduce", "world", 25_000_000, reduce_ms * MS)
    return step


def pipeline(slow, by):
    def step(j, s):
        for r in range(j.n):
            if r:
                j.send(r - 1, r, 8_000_000, 0.8 * MS)
            j.work(r, 10 * MS * (by if r == slow else 1), items=32)
    return step


def ring(slow, by):
    def step(j, s):
        for _ in range(4):
            for r in range(j.n):
                j.work(r, 6 * MS, items=8)
            j.ring(40_000_000, lambda a, b: 2 * MS * (by if (a, b) == slow else 1))
    return step


def grid(slow, by):
    def step(j, s):
        for _ in range(3):
            for r in range(j.n):
                j.work(r, 5 * MS * (by if r == slow else 1), items=32)
            for h in range(j.n // j.per_host):
                j.together("all_gather", f"row{h}", 4_000_000, 0.3 * MS)
        for c in range(j.per_host):
            j.together("all_reduce", f"column{c}", 50_000_000, 2 * MS)
    return step


def many_slow(slow, by, items=1.0):
    def step(j, s):
        for r in range(j.n):
            j.input(r, MS)
        for _ in range(4):
            for r in range(j.n):
                j.work(r, 8 * MS * (by * items if r in slow else 1), items=int(32 * items) if r in slow else 32)
            j.together("all_reduce", "world", 25_000_000, 1.5 * MS)
    return step


def stages(slow, ms):
    def step(j, s):
        for r in range(j.n):
            if r:
                j.send(r - 1, r, 8_000_000, 0.8 * MS)
            if r == slow and ms:
                j.input(r, ms * MS)
            j.work(r, 10 * MS, items=32)
    return step


def slow_group(host, by):
    def step(j, s):
        for _ in range(3):
            for r in range(j.n):
                j.work(r, 5 * MS, items=32)
            for h in range(j.n // j.per_host):
                j.together("all_gather", f"row{h}", 40_000_000, 1 * MS * (by if h == host else 1))
        for c in range(j.per_host):
            j.together("all_reduce", f"column{c}", 50_000_000, 2 * MS)
    return step


def busy_host(ms):
    def step(j, s):
        for _ in range(2):
            for r in range(j.n):
                j.work(r, 6 * MS, items=8)
            if ms:
                j.host(0, ms * MS)
            j.ring(40_000_000, lambda a, b: 2 * MS)
    return step


def lottery(by):
    def step(j, s):
        lucky = set(random.Random(s).sample(range(j.n), j.n // 4)) if by > 1 else set(range(j.n))
        many_slow(lucky, 1, by if by > 1 else 1.125)(j, s)                       # without the fault: the same items, shared out evenly
    return step


def host_work(rank, ms):
    def step(j, s):
        for _ in range(4):
            for r in range(j.n):
                j.work(r, 8 * MS, items=32)
                if r == rank and ms:
                    j.host(r, ms * MS)
            j.together("all_reduce", "world", 25_000_000, 1.5 * MS)
    return step


def throttled(rank, by, after):
    def step(j, s):
        simple(rank if s >= after else None, by)(j, s)
    return step


def with_grid(j):
    for h in range(j.n // j.per_host):
        j.group(f"row{h}", range(h * j.per_host, (h + 1) * j.per_host))
    for c in range(j.per_host):
        j.group(f"column{c}", range(c, j.n, j.per_host))
    return j


def case(name, broken=True):
    """The job of a case, or with broken=False the same job without its fault. The random numbers are the same."""
    f = broken
    if name == "a1":
        return run(Job(8), simple())
    if name == "a2":
        return run(Job(8, seed=2), simple(5, 1.35 if f else 1))
    if name == "a3":
        return run(Job(8, seed=3), simple(items=lambda j, s: {2: 48 if f else 32}))
    if name == "a4":
        order = random.Random(4)
        return run(Job(8, seed=4, steps=16), simple(items=lambda j, s: {order.randrange(8): 51 if f else 32}))
    if name == "a5":
        return run(Job(8, seed=5), simple(wait={3: 30 if f else 1}))
    if name == "a6":
        return run(Job(8, seed=6), ring((4, 5), 5 if f else 1))
    if name == "a7":
        j = Job(8, seed=7, per_host=4, steps=40)
        j.clock[1] = (3 * MS, 4e-5)
        return run(j, simple(6, 1.3 if f else 1))
    if name == "a8":
        return run(Job(8, seed=8), simple(3, 1.4 if f else 1))
    if name == "a9":
        return run(Job(4, seed=9), pipeline(1, 1.8 if f else 1))
    if name == "b1":
        return run(Job(8, seed=11), simple(reduce_ms=5.8 if f else 0, layer_ms=8, input_ms=0.2))
    if name == "b2":
        return run(with_grid(Job(64, seed=12, steps=8)), grid(37, 1.4 if f else 1))
    if name == "b3":
        return run(Job(8, seed=13), simple(input_ms=25 if f else 0))
    if name == "d1":
        return run(Job(16, seed=21), many_slow(range(8, 16), 1.3 if f else 1))
    if name == "d2":
        return run(Job(16, seed=22), many_slow((3, 11), 1, 1.5 if f else 1))
    if name == "d3":
        return run(Job(5, seed=23), stages(3, 12 if f else 0))
    if name == "d4":
        j, r = with_grid(Job(64, seed=24)), random.Random(24)
        j.clock.update({h: (r.randrange(-40 * MS, 40 * MS), r.uniform(-3e-5, 3e-5)) for h in range(1, 8)})
        return run(j, grid(None, 1))
    if name == "d5":
        return run(with_grid(Job(64, seed=25)), slow_group(5, 4 if f else 1))
    if name == "d6":
        return run(Job(6, seed=26), busy_host(15 if f else 0))
    if name == "d7":
        return run(Job(32, seed=27, steps=16), lottery(1.5 if f else 1))
    if name == "e1":
        return run(Job(4, seed=31), simple(2, 1.25 if f else 1))
    if name == "e2":
        return run(Job(24, seed=32), simple(items=lambda j, s: {9: 45 if f else 32}))
    if name == "e3":
        return run(Job(8, seed=33), host_work(4, 9 if f else 0))
    if name == "e4":
        return run(Job(12, seed=34), ring((2, 3), 2.5 if f else 1))
    if name == "e5":
        return run(Job(8, seed=35, steps=20), throttled(1, 1.6 if f else 1, 10))
    if name == "e6":
        j = Job(16, seed=36)
        j.clock[1] = (7 * MS, 0.0)
        return run(j, simple(reduce_ms=4.5 if f else 0))
    raise SystemExit(f"There is no case {name}.")


def write(name, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (write_torch if name == "b2" else write_log)(case(name), folder, skip={"a8": {3}, "e2": {5, 17}}.get(name, ()))
    if name == "a6":                    # what a link can do, as a person or job/capture.sh would write it down
        (folder / "job.json").write_text(json.dumps({"links": {"inside a machine": {"bytes_per_second": 25e9, "source": "made up"}}}))


def true_saving(name) -> float:
    a, b = case(name).length(), case(name, False).length()
    return (a - b) / a


if __name__ == "__main__":
    names = sys.argv[2:] or list(json.loads((Path(__file__).parent / "answers.json").read_text())["cases"])
    for c in names:
        write(c, Path(sys.argv[1]) / c)
        print(c, f"without its fault the run would be {true_saving(c):.1%} shorter")
