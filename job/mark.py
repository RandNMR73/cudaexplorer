"""Marks for your own program, one log for each process: steps, exchanges, input. Copy this one file; it needs nothing else.

    import mark
    job = mark.start("logs")                    # rank and size come from the launcher (torchrun, mpirun, srun), or give them
    for batch in job.steps(loader, items=len):  # each turn is a step, and getting the batch is its input time
        ...
        with job.exchange("all_reduce", bytes=n):
            comm.Allreduce(...)
        with job.exchange("send", bytes=n, peer=3): ...
    job.end()

Then: python3 explorer.py job logs. What isn't marked counts as computing, so mark waiting on files or other programs with job.host("what").
A mark costs about a microsecond; it is for exchanges and steps, not for inner loops. On a GPU, mark only what the host waits for, or use PyTorch's profiler."""
from __future__ import annotations

import atexit
import contextlib
import glob
import json
import os
import socket
import sys
import time

RANK = ("RANK", "OMPI_COMM_WORLD_RANK", "PMIX_RANK", "PMI_RANK", "SLURM_PROCID", "MV2_COMM_WORLD_RANK")
WORLD = ("WORLD_SIZE", "OMPI_COMM_WORLD_SIZE", "PMI_SIZE", "SLURM_NTASKS", "MV2_COMM_WORLD_SIZE")
LOCAL = ("LOCAL_RANK", "OMPI_COMM_WORLD_LOCAL_RANK", "MPI_LOCALRANKID", "SLURM_LOCALID", "MV2_COMM_WORLD_LOCAL_RANK")
# One clock for every process of the machine, the same as job/mark.h's. Not time.monotonic_ns: in the Python 3.9 that comes with macOS it starts near zero in each process
CLOCK = getattr(time, "CLOCK_UPTIME_RAW", None) if sys.platform == "darwin" else getattr(time, "CLOCK_MONOTONIC", None)
now = time.monotonic_ns if CLOCK is None else lambda: time.clock_gettime_ns(CLOCK)


def from_launcher(names):
    return next((int(os.environ[n]) for n in names if os.environ.get(n, "").isdigit()), None)


def node_cpus(root="/sys/devices/system/node") -> dict:
    """{cpu: memory node} on Linux."""
    out = {}
    for d in glob.glob(f"{root}/node[0-9]*"):
        with contextlib.suppress(OSError, ValueError), open(f"{d}/cpulist") as f:
            for part in f.read().strip().split(","):
                a, _, b = part.partition("-")
                out.update({c: int(d.rsplit("node", 1)[1]) for c in range(int(a), int(b or a) + 1)})
    return out


def numa(proc="/proc/self", root="/sys/devices/system/node") -> dict | None:
    """Where this process's memory and threads are, on a Linux machine with several memory nodes: the share of its pages on another node than most of its threads. A look at one moment."""
    cpus = node_cpus(root)
    if len(set(cpus.values())) < 2:
        return None
    pages, threads = {}, {}
    with contextlib.suppress(OSError, ValueError):
        with open(f"{proc}/numa_maps") as f:
            for row in f:
                for word in row.split():
                    if word[0] == "N" and "=" in word and word[1:word.index("=")].isdigit():
                        n, k = word[1:].split("=")
                        pages[int(n)] = pages.get(int(n), 0) + int(k)
    for file in glob.glob(f"{proc}/task/*/stat"):
        with contextlib.suppress(OSError, ValueError, IndexError), open(file) as f:
            node = cpus.get(int(f.read().rpartition(")")[2].split()[36]))       # field 39, the cpu it last ran on
            threads[node] = threads.get(node, 0) + 1
    if not pages or not threads:
        return None
    home = max(threads, key=lambda n: (threads[n], -(n if n is not None else 99)))
    return {"node": home, "nodes": len(set(cpus.values())), "remote_share": 1 - pages.get(home, 0) / sum(pages.values()), "threads_away": 1 - threads[home] / sum(threads.values())}


class Marks:
    def __init__(self, folder, rank, world, local_rank, name, machine, device, made_up):
        self.rank = from_launcher(RANK) if rank is None else rank
        self.world = from_launcher(WORLD) if world is None else world
        self.rank, self.world = self.rank or 0, self.world or 1
        os.makedirs(folder, exist_ok=True)
        self.f = open(os.path.join(folder, f"part_{self.rank:05d}.joblog"), "w", buffering=1 << 16)
        self.step_at, self.step_n, self.items, self.cpu, self.last, self.groups, self.closed = None, 0, None, 0, now(), {}, False
        self.put({"job log": 1, "rank": self.rank, "world": self.world, "local_rank": from_launcher(LOCAL) if local_rank is None else local_rank, "host": socket.gethostname().split(".")[0], "job": name, "process": os.getpid(),
                  "device": device, "kind": "cpu", "machine": machine, "made_up": made_up, "clock": {"kind": "monotonic", "zero": 0}})
        self.put(["g", "world", list(range(self.world)), "world"])
        atexit.register(self.end)

    def put(self, row):
        self.f.write(json.dumps(row, separators=(",", ":")) + "\n")

    def piece(self, a, row):
        """What came before it since the last mark was computing."""
        if a > self.last:
            self.put(["w", self.last, a, "between marks"])
        self.put(row)
        self.last = max(self.last, row[3] if row[0] == "c" else row[2])

    def group(self, ranks) -> str:
        """The id of a group of ranks, for exchanges that not everybody takes part in."""
        key = ",".join(map(str, sorted(ranks)))
        if key not in self.groups:
            self.groups[key] = f"g{len(self.groups)}"
            self.put(["g", self.groups[key], sorted(ranks), ""])
        return self.groups[key]

    @contextlib.contextmanager
    def exchange(self, op, bytes=0, peer=None, ranks=None):
        g, a = self.group(ranks) if ranks is not None else "world", now()
        try:
            yield
        finally:
            self.piece(a, ["c", op, a, now(), int(bytes), g, peer, None])

    @contextlib.contextmanager
    def _other(self, kind, name, n):
        a = now()
        try:
            yield
        finally:
            self.piece(a, [kind, a, now(), name, int(n)])

    def input(self, name="batch", bytes=0):
        return self._other("i", name, bytes)

    def host(self, name, bytes=0):
        return self._other("h", name, bytes)

    def copy(self, name="copy", bytes=0):
        return self._other("p", name, bytes)

    def memory(self, used, total=None):
        self.put(["m", int(used), total])

    def step(self, items=None):
        """A step begins, and the one before it ends. `items` is how much work this one has, in whatever the job counts: samples, tokens, cells."""
        t, cpu = now(), time.process_time_ns()
        if t > self.last:
            self.put(["w", self.last, t, "between marks"])
            self.last = t
        if self.step_at is not None:
            self.put(["s", None, self.step_n, self.step_at, t, self.items, cpu - self.cpu])
            self.step_n += 1
        self.step_at, self.items, self.cpu = t, items, cpu

    def steps(self, batches, items=None):
        """Go through batches: a step for each, and the wait for the batch as input."""
        it = iter(batches)
        while True:
            self.step()
            try:
                with self.input():
                    b = next(it)
            except StopIteration:
                self.step_at = None
                return
            self.items = items(b) if callable(items) else items
            yield b

    def end(self):
        if self.closed:
            return
        self.closed = True
        if self.step_at is not None:
            self.step()
        got = numa()
        if got:
            self.put(["n", got])
        with contextlib.suppress(ImportError, OSError):
            import resource
            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
            self.put(["m", peak, None])
        self.put(["end"])
        self.f.close()


def start(folder="job-logs", rank=None, world=None, local_rank=None, name=None, machine=None, device=None, made_up=False) -> Marks:
    return Marks(folder, rank, world, local_rank, name, machine, device, made_up)
