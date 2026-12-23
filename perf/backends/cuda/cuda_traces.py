"""Reads timelines other tools saved from inside one launch, and says what they show. Nothing runs, so it is free.

    python3 perf/backends/cuda/cuda_traces.py FILE [--json]

It takes Helion's megakernel timeline (.txt), Intra-Kernel Profiler's trace (.json, with its _summary.json beside it when there is one)
and Megakernels' .mkprof. The formats were read from the projects' own code: Helion 44d8a87b, Intra-Kernel Profiler b7954c57 and
Megakernels 91eaff26 (its `throughput` branch). None of their code is used here.
"""
from __future__ import annotations

import json
import re
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path

WORK, WAIT, GAP = "work", "wait", "gap"
WAITING = re.compile(r"(^|[^a-z])(wait|waiting|barrier|idle|stall|spin)([^a-z]|$)")


class NotATrace(Exception):
    """The file isn't one of the formats, or is damaged. The text says which."""


@dataclass
class Trace:
    """One launch. Times are seconds from its first event."""
    tool: str
    name: str
    workers: dict                       # worker id -> SM id
    spans: list                         # (worker, stage, start, end, WORK | WAIT | GAP); an outer span comes before what is inside it
    kind: str = "warp"                  # what a worker is
    runs: list = field(default_factory=list)        # the length of every launch in the file
    detail: str = ""
    aligned: bool = True                # whether times on two SMs can be compared
    complete: bool = True               # whether every worker of the launch is in the file
    caveats: list = field(default_factory=list)

    def __post_init__(self):
        if not self.spans:
            raise NotATrace(f"This {self.tool} file holds no finished stage.")
        first = min(s[2] for s in self.spans)
        self.spans = sorted(((w, n, a - first, b - first, k) for w, n, a, b, k in self.spans), key=lambda s: (s[2], -s[3]))
        self.length = max(s[3] for s in self.spans)
        if self.length <= 0:
            raise NotATrace(f"Every stage in this {self.tool} file has no length.")
        self.runs = self.runs or [self.length]


def helion(text: str) -> Trace:
    """The launch of middle length. Times there are microseconds from the launch's first entry, on the GPU-wide timer."""
    rows = text.splitlines()
    head = re.match(r"kernel (\S+)\s+rank (\d+)\s+workers (\d+)\s+dispatch (\S+)", rows[1] if len(rows) > 1 else "")
    step = re.search(r"globaltimer step (\d+) ns", rows[2] if len(rows) > 2 else "")
    if not head or not step:
        raise NotATrace("This starts like a Helion timeline, but its header can't be read.")
    roots, launches = {}, []
    for row in rows[3:]:
        f = row.split()
        if not f:
            continue
        if f[0] == "launch":
            launches.append({"workers": {}, "tasks": []})
        elif f[0] == "worker" and launches:
            launches[-1]["workers"][int(f[1])] = (int(f[2]), float(f[3]), float(f[4]))
        elif f[0] == "task" and launches:
            launches[-1]["tasks"].append((int(f[1]), int(f[3]), *map(float, f[4:7])))
        elif not launches and f[0].isdigit() and len(f) > 7:
            roots[int(f[0])] = row.split(maxsplit=7)[7]
    launches = [x for x in launches if x["workers"]]
    if not launches:
        raise NotATrace("This Helion timeline holds no complete launch.")
    long = [max(b for _, _, b in x["workers"].values()) * 1e-6 for x in launches]
    one = launches[sorted(range(len(long)), key=long.__getitem__)[len(long) // 2]]
    spans = [(f"worker {w}", "", a * 1e-6, b * 1e-6, GAP) for w, (_, a, b) in one["workers"].items()]
    for root, w, start, ready, end in one["tasks"]:
        stage = roots.get(root, f"root {root}")
        spans.append((f"worker {w}", stage, start * 1e-6, end * 1e-6, WORK))
        if ready > start:
            spans.append((f"worker {w}", stage, start * 1e-6, ready * 1e-6, WAIT))
    return Trace("Helion", head[1], {f"worker {w}": f"SM {sm}" for w, (sm, _, _) in one["workers"].items()}, spans, "worker", long,
                 f"rank {head[2]}, {head[4]} dispatch",
                 caveats=[f"The timer behind these stamps moves in steps of {step[1]} ns, so nothing shorter can be told apart.",
                          "A task's wait here ends at its last wait, so it can hold a little work done before that.",
                          "Waits ahead of a stage's first task are in no stage in Helion's file, so they are counted between stages."])


def ikp(doc: dict, summary: dict | None) -> Trace:
    workers, spans, open_ = {}, [], {}
    for e in doc["traceEvents"]:
        at = e.get("args") or {}
        if e.get("ph") not in ("X", "B", "E") or not {"sm", "block", "warp"} <= at.keys():
            continue
        who = f"block {at['block']} warp {at['warp']}"
        workers[who] = f"SM {at['sm']}"
        if e["ph"] == "B":
            open_.setdefault((who, e["name"]), []).append(float(e["ts"]))
            continue
        if e["ph"] == "E":
            begun = open_.get((who, e["name"]))
            if not begun:
                continue
            a, b = begun.pop(), float(e["ts"])
        else:
            a, b = float(e["ts"]), float(e["ts"]) + float(e["dur"])
        spans.append((who, e["name"], a * 1e-9, b * 1e-9, WAIT if WAITING.search(e["name"].lower()) else WORK))
    if not workers:
        raise NotATrace("This is a Chrome trace, but not Intra-Kernel Profiler's: its events don't name an SM, a block and a warp.")
    seen = {w.split(" warp")[0] for w in workers}
    notes = ["A region counts as waiting only when its name says so (wait, barrier, idle, stall or spin)."]
    if summary is None:
        whole = False
        notes.append("The _summary.json that belongs to this trace is not beside it, so the times are taken as nanoseconds, and whether every "
                     "block is here is not known.")
    else:
        if summary.get("scale", 1) != 1:
            raise NotATrace(f"This trace was written with scale {summary['scale']}, so its times are not nanoseconds. Write it again with scale 1.")
        whole = len(seen) == summary.get("blocks") and not summary.get("block_filter")
        if not whole:
            notes.append(f"The trace holds {len(seen)} of the launch's {summary.get('blocks')} blocks, so it can't say how long the launch took, "
                         "which SM was last or which stage would shorten it.")
    return Trace("Intra-Kernel Profiler", "", workers, spans, complete=whole, caveats=notes)


def mkprof(data: bytes) -> Trace:
    magic = b"MKPROF1.2\n"
    if not data.startswith(magic):
        raise NotATrace(f"Only version 1.2 of .mkprof can be read, and this starts with {data[:10]!r}.")
    try:
        conf, used = json.JSONDecoder().raw_decode(data[len(magic):len(magic) + (1 << 22)].decode("latin-1"))
        procs, slots, gpus = (int(conf[k]) for k in ("total_processors", "max_instructions", "num_gpus"))
        wide, events = (int(conf["instruction_format"][k]) for k in ("instruction_length", "timing_length"))
        types, parts, marks = conf["instruction_types"], conf["functional_units"], conf["event_types"]
    except (ValueError, KeyError, TypeError) as err:
        raise NotATrace(f"The header of this .mkprof can't be read: {err}") from None
    at = (len(magic) + used + 3) // 4 * 4
    n = procs * slots
    if min(procs, slots, gpus, wide, events) < 1 or len(data) < at + 4 * n * (wide + 2 + events):
        raise NotATrace("This .mkprof is shorter than its header says.")
    ops = memoryview(data)[at:at + 4 * n * wide].cast("i")
    at += 4 * n * (wide + 2)
    stamps = memoryview(data)[at:at + 4 * n * events].cast("I")
    notes = ["Each thread's times count from its own start, which the file doesn't keep, so two SMs can't be lined up. That rules out saying "
             "which SM was last or which stage would shorten the launch.",
             "Stamps are cut to 16 ns, and the timer itself may move in larger steps."]
    waits = {int(k) for k, v in marks.items() if v["name"] == "WAIT_EVENT"}
    if waits == {5} and marks.get("7", {}).get("name") == "ERROR_EVENT":
        waits = {7}
        notes.append("The file names its events by the exporter's default table, which disagrees with the kernels that write them "
                     "(7 is a wait there, not 5). The kernels' numbers are used.")
    per = procs // gpus if procs % gpus == 0 else procs
    workers, spans, wrapped = {}, [], 0
    for i in range(n):
        row = i * events
        for part in parts.values():
            a, b = (stamps[row + part["special_events"][k]] & ~15 for k in ("start", "end"))
            if not a or not b:
                continue
            if b < a:
                wrapped += 1
                continue
            p, op = i // slots, ops[i * wide]
            sm = f"SM {p % per}" if gpus == 1 or per == procs else f"GPU {p // per} SM {p % per}"
            who = f"{sm} {part['name'].lower()}"
            stage = types.get(str(op), {}).get("name", f"instruction {op}")
            workers[who] = sm
            spans.append((who, stage, a * 1e-9, b * 1e-9, WORK))
            since = None
            for e in range(row + part["event_range"]["start"], row + part["event_range"]["end"] + 1):
                v = stamps[e]
                if not v or since is not None and (v & ~15) < since:
                    break
                if since is not None:
                    spans.append((who, stage, since * 1e-9, (v & ~15) * 1e-9, WAIT))
                    since = None
                if v & 15 in waits:
                    since = v & ~15
            if since is not None and since < b:
                spans.append((who, stage, since * 1e-9, b * 1e-9, WAIT))
    if wrapped:
        notes.append(f"{wrapped} entries end before they start, because times are kept in 32 bits and wrap after about 4 seconds. They are left out.")
    return Trace("Megakernels", "", workers, spans, "engine", detail=f"{gpus} GPU{'s' if gpus > 1 else ''}", aligned=False, caveats=notes)


def read(path) -> Trace:
    """The trace in a file, whichever tool wrote it."""
    path = Path(path)
    data = path.read_bytes()
    if data.startswith(b"MKPROF"):
        return mkprof(data)
    try:
        if data.startswith(b"helion megakernel timeline"):
            return helion(data.decode())
        if data.lstrip()[:1] == b"{":
            doc = json.loads(data)
            if isinstance(doc.get("traceEvents"), list):
                beside = path.with_name(path.stem + "_summary.json")
                return ikp(doc, json.loads(beside.read_bytes()) if beside.is_file() else None)
    except (ValueError, KeyError, TypeError, IndexError) as err:
        raise NotATrace(f"{path.name} is damaged: {type(err).__name__}: {err}") from None
    raise NotATrace(f"{path.name} isn't a Helion timeline, an Intra-Kernel Profiler trace or a .mkprof.")


def main(argv) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    import cli
    import cuda_stages
    files = [a for a in argv if not a.startswith("-")]
    if len(files) != 1 or set(argv) - set(files) - {"--json"}:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        rec, stages = cuda_stages.explain(read(files[0]), files[0])
    except (NotATrace, OSError) as err:
        print(err, file=sys.stderr)
        return 1
    if "--json" in argv:
        print(json.dumps({"record": rec, "stages": stages}))
        return 0
    kept = {"id": None, "request": {"file": str(Path(files[0]).resolve())}, "record": rec}
    print(cli.answer_text(kept).rsplit("\n", 2)[0])
    print("\nStages\n" + "\n".join(cuda_stages.table(stages, cli)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
