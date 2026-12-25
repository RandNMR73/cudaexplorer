"""Reads timelines other tools saved.

Helion's megakernel timeline (.txt), Intra-Kernel Profiler's trace (.json, with its _summary.json beside it when there is one), Megakernels'
.mkprof, and any other Chrome trace (.json), which most vendors' profilers can write; each may be gzipped. The first three were read from the
projects' own code: Helion 44d8a87b, Intra-Kernel Profiler b7954c57 and Megakernels 91eaff26 (its `throughput` branch). None of it is used here.
"""
from __future__ import annotations

import gzip
import io
import json
import math
import re
import zlib
from dataclasses import dataclass, field
from pathlib import Path

MOST = 512 << 20                    # bytes of one file, unzipped
WORK, WAIT, GAP = "work", "wait", "gap"
WAITING = re.compile(r"(^|[^a-z])(wait|waiting|barrier|idle|stall|spin)([^a-z]|$)")


class NotATrace(Exception):
    """The file isn't one of the formats, or is damaged. The text says which."""


@dataclass
class Trace:
    """One run. Times are seconds from its first event."""
    tool: str
    name: str
    workers: dict                       # worker id -> the id of the place it ran on; the same id when a worker is a place of its own
    spans: list                         # (worker, stage, start, end, WORK | WAIT | GAP); an outer span comes before what is inside it
    kind: str = "warp"                  # what a worker is
    place: str = "SM"                   # what a place is
    machine: str = ""                   # its name, when the file says
    runs: list = field(default_factory=list)        # the length of every run in the file
    detail: str = ""
    aligned: bool = True                # whether times in two places can be compared
    complete: bool = True               # whether every worker of the run is in the file
    caveats: list = field(default_factory=list)
    links: list | None = None           # what set the run's length, when the file says which work waited for which: [(worker, start, end)] from the first event to the last
    answer: str = ""                    # what `why` says of it, when that isn't worked out from this trace

    def __post_init__(self):
        if not self.spans:
            raise NotATrace(f"This {self.tool} file holds no finished stage.")
        if not all(math.isfinite(s[2]) and math.isfinite(s[3]) for s in self.spans):
            raise NotATrace(f"This {self.tool} file holds a time that isn't a number.")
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
    return Trace("Helion", head[1], {f"worker {w}": f"SM {sm}" for w, (sm, _, _) in one["workers"].items()}, spans, "worker", runs=long,
                 detail=f"rank {head[2]}, {head[4]} dispatch",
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
        return chrome(doc)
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


def chrome(doc: dict) -> Trace:
    """Any Chrome trace: each thread is a place. A name that ends in a number after a hash (`step #12`) is one stage with its repeats. Its times are microseconds on one clock, by that format's rule."""
    names, spans, open_, seen, flying, apart, links, counters = {}, [], {}, set(), {}, [], 0, set()
    for e in doc["traceEvents"]:
        key, ph = (e.get("pid"), e.get("tid")), e.get("ph")
        if ph == "M":
            if e.get("name") in ("process_name", "thread_name"):
                names[(key[0], None) if e["name"] == "process_name" else key] = str(e["args"]["name"])
        elif ph == "X" and e.get("dur") is not None:
            spans.append((key, str(e["name"]), float(e["ts"]), float(e["ts"]) + float(e["dur"])))
        elif ph == "B":
            open_.setdefault(key, []).append((str(e.get("name", "")), float(e["ts"])))
        elif ph == "E" and open_.get(key):
            name, a = open_[key].pop()
            spans.append((key, name, a, float(e["ts"])))
        elif ph in ("b", "S"):                      # asynchronous: it belongs to an id, not to a thread, and may overlap anything
            flying.setdefault(async_key(e), []).append(float(e["ts"]))
        elif ph in ("e", "F") and flying.get(async_key(e)):
            apart.append((async_key(e), flying[async_key(e)].pop(), float(e["ts"])))
        elif ph == "s":
            links += 1
        elif ph == "C":
            counters.add(str(e.get("name")))
    lanes = {}                                      # those of one name and process that overlap get a row each
    for (pid, _, _, name), a, b in sorted(apart, key=lambda x: (x[1], -x[2])):
        ends = lanes.setdefault((pid, name), [])
        i = next((i for i, end in enumerate(ends) if end <= a), len(ends))
        ends[i:i + 1] = [b]
        key = (pid, f"asynchronous {name}" + (f" {i + 1}" if i else ""))
        names[key] = key[1]
        spans.append((key, name, a, b))
    more = [f"{links:,} links between spans are in the file. Which span waited for which isn't told by a link in general, so they aren't used."] if links else []
    more += [f"The file also counts {', '.join(sorted(counters)[:4])}{' and more' if len(counters) > 4 else ''} over time. That isn't used here."] if counters else []
    ids = {}
    for key in dict.fromkeys(s[0] for s in spans):
        said = f"{names.get((key[0], None), f'process {key[0]}')} / {names.get(key, f'thread {key[1]}')}"
        ids[key] = said if said not in seen else f"{said} ({key[0]}, {key[1]})"
        seen.add(said)
    cards = doc.get("deviceProperties")
    return Trace("Chrome format", "", {i: i for i in ids.values()},
                 [(ids[k], re.sub(r"(?<=\w)\s?#\d+$", "", n), a * 1e-6, b * 1e-6, WAIT if WAITING.search(n.lower()) else WORK) for k, n, a, b in spans], "thread", "thread",
                 str(cards[0].get("name", "")) if isinstance(cards, list) and cards and isinstance(cards[0], dict) else "",
                 caveats=["A span counts as waiting only when its name says so (wait, barrier, idle, stall or spin).",
                          "Only what that tool recorded is here. A thread it left out can't be seen.", *more])


def async_key(e):
    """What the two ends of an asynchronous span share."""
    ident = e.get("id2") if isinstance(e.get("id2"), dict) else {}
    ident = ident.get("global", ident.get("local", e.get("id")))
    return e.get("pid"), str(e.get("cat", "")), str(ident), str(e.get("name", ""))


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


def unzipped(path) -> bytes:
    """A file's bytes, unzipped when it is gzipped. Not past MOST: a small file can unzip to more than the computer's memory."""
    path = Path(path)
    if path.stat().st_size > MOST:
        raise NotATrace(f"{path.name} is over {MOST >> 20} MB, which is more than this reads. Record a shorter part of the run.")
    data = path.read_bytes()
    if data.startswith(b"\x28\xb5\x2f\xfd"):
        raise NotATrace(f"{path.name} is packed with Zstandard, which Python can't unpack by itself. Run `zstd -d {path.name}` and give the .json it writes.")
    if data.startswith(b"\x1f\x8b"):
        try:
            with gzip.open(io.BytesIO(data)) as f:
                data = f.read(MOST + 1)
        except (OSError, EOFError, zlib.error) as err:
            raise NotATrace(f"{path.name} can't be unzipped: {err}") from None
        if len(data) > MOST:
            raise NotATrace(f"{path.name} unzips to over {MOST >> 20} MB, which is more than this reads. Record a shorter part of the run.")
    return data


def events(data) -> list | None:
    """A Chrome trace written as a bare list, as ONNX Runtime does. That format lets a tool that was stopped leave out the last bracket."""
    try:
        got = json.loads(data)
    except ValueError:
        got = json.loads(data.rstrip().rstrip(b",") + b"]")
    return got if any(isinstance(e, dict) and "ph" in e for e in got[:1000]) else None


def read(path, data=None) -> Trace:
    """The trace in a file, whichever tool wrote it."""
    path = Path(path)
    if data is None:
        import ml_nsys
        if ml_nsys.is_one(path):
            import ml_explain
            try:
                return ml_explain.trace(ml_nsys.read(path))
            except ml_nsys.BadExport as err:
                raise NotATrace(str(err)) from None
        data = unzipped(path)
    stem = path.stem if path.suffix != ".gz" else Path(path.stem).stem
    if data.startswith(b"MKPROF"):
        return mkprof(data)
    try:
        if data.startswith(b"helion megakernel timeline"):
            return helion(data.decode())
        if data.lstrip()[:1] == b"{":
            import ml_torch
            if ml_torch.is_one(data):
                import ml_explain
                run = ml_torch.read(ml_torch.parse(data))
                if run.work:
                    return ml_explain.trace(run)
            doc = json.loads(data)
            if isinstance(doc.get("traceEvents"), list):
                beside = path.with_name(stem + "_summary.json")
                return ikp(doc, json.loads(beside.read_bytes()) if beside.is_file() else None)
        if data.lstrip()[:1] == b"[":
            got = events(data)
            if got is not None:
                return chrome({"traceEvents": [e for e in got if isinstance(e, dict)]})
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError, RecursionError) as err:
        raise NotATrace(f"{path.name} is damaged: {type(err).__name__}: {err}") from None
    import plain_pickle
    if plain_pickle.is_one(data):
        raise NotATrace(f"{path.name} is a pickle, which has no timeline. If it is PyTorch's memory snapshot, this explains it: `python3 explorer.py why {path.name}`")
    raise NotATrace(f"{path.name} isn't in a format this reads. docs/PERF_TRACE.md lists them, with what to run in each tool.")
