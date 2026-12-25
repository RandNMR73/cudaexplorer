"""Reads Nsight Systems' SQLite export into a Run: `nsys export --type sqlite report.nsys-rep`.

Written from the SQLite schema in the Analysis Guide of Nsight Systems v2026.6 (docs.nvidia.com/nsight-systems/AnalysisGuide). Tables and columns that a version doesn't have are left out.
The file is only read: opened read-only, plain tables only (a view or a virtual table could make a query run for ever), and no extension can be loaded.
"""
from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from pathlib import Path

import record  # perf/record.py
from ml_run import CALL, COPY, FILL, KERNEL, LABEL, OP, SYSTEM, TALK, Event, Run, Thread, Work, number
from ml_torch import TALKS, talks

HEAD = b"SQLite format 3\0"
MOST = 3_000_000                    # rows of events: more takes more memory than most computers have to spare
COPIES = {1: "HtoD", 2: "DtoH", 3: "HtoA", 4: "AtoH", 5: "AtoA", 6: "AtoD", 7: "DtoA", 8: "DtoD", 9: "HtoH", 10: "PtoP", 11: "HtoD (unified memory)", 12: "DtoH (unified memory)", 13: "DtoD (unified memory)"}
PLACES = {0: "Pageable", 1: "Pinned", 2: "Device", 3: "Array", 4: "Managed", 5: "Device", 6: "Managed"}
OURS = {1 << 16: "Buffer Flush", 2 << 16: "Instrumentation", 3 << 16: "Resource", 7 << 16: "Activity Buffer Request"}       # CUpti_ActivityOverheadKind: the recorder's own
STREAM_WAIT = 2                     # CUpti_ActivitySynchronizationType: STREAM_WAIT_EVENT
STEP = re.compile(r"step|iter|batch|frame", re.I)
OPERATOR = re.compile(r"^(\w+::[\w:]+|\w+Backward\d*)(, .*)?$")          # what PyTorch's emit_nvtx and --pytorch write
SLICES = 300


class BadExport(ValueError):
    pass


def is_one(path) -> bool:
    with Path(path).open("rb") as f:
        return f.read(16) == HEAD


class Tables:
    def __init__(self, path):
        self.name = Path(path).name
        self.db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        self.db.text_factory = lambda b: b.decode("utf-8", "replace")
        self.db.execute("PRAGMA trusted_schema = OFF")
        self.has = {n: {r[1] for r in self.db.execute(f'PRAGMA table_info("{n}")')} for n, sql in self.db.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'")
                    if re.fullmatch(r"\w+", n) and re.match(r"\s*CREATE\s+TABLE\b", sql or "", re.I)}

    def rows(self, table, *columns, where="", order=""):
        """The columns of a table as tuples, None for one that this version doesn't have."""
        have = self.has.get(table)
        if not have:
            return iter(())
        asked = ", ".join('"' + c + '"' if c in have else "NULL" for c in columns)
        return self.db.execute(f"SELECT {asked} FROM {table} {where} {order}")

    def count(self, table):
        return self.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] if table in self.has else 0


def read(path) -> Run | None:
    """The run in an export, or None when there is no GPU work in it."""
    try:
        t = Tables(path)
        try:
            return _read(t)
        finally:
            t.db.close()
    except sqlite3.Error as err:
        raise BadExport(f"{Path(path).name} can't be read as a database: {err}") from None


def _read(t: Tables):
    if "StringIds" not in t.has or not any(n.startswith(("CUPTI_ACTIVITY_KIND_", "NVTX_", "OSRT_", "GPU_METRICS")) for n in t.has):
        raise BadExport(f"{t.name} is a database, but not one of Nsight Systems. Export one with: nsys export --type sqlite REPORT.nsys-rep")
    if not t.count("CUPTI_ACTIVITY_KIND_KERNEL") + t.count("CUPTI_ACTIVITY_KIND_MEMCPY"):
        raise BadExport(f"{t.name} holds no kernel and no copy. Record with --trace=cuda,nvtx,osrt, and check that the program used the GPU while it was recorded.")
    size = sum(t.count(n) for n in ("CUPTI_ACTIVITY_KIND_KERNEL", "CUPTI_ACTIVITY_KIND_MEMCPY", "CUPTI_ACTIVITY_KIND_MEMSET", "CUPTI_ACTIVITY_KIND_RUNTIME", "NVTX_EVENTS", "OSRT_API"))
    if size > MOST:
        raise BadExport(f"{t.name} holds {size:,} events, and this reads up to {MOST:,}. Record a shorter part: nsys profile --delay 30 --duration 5, or --capture-range=nvtx.")
    run, words = Run("Nsight Systems", untried=record.untried("Nsight Systems itself")), dict(t.rows("StringIds", "id", "value"))
    pids = {p for (p,) in t.db.execute(" UNION ".join(f"SELECT DISTINCT globalPid / 16777216 % 16777216 FROM {n}" for n in ("CUPTI_ACTIVITY_KIND_KERNEL", "CUPTI_ACTIVITY_KIND_MEMCPY") if "globalPid" in t.has.get(n, ())) or "SELECT NULL")}
    real = {(pid, cuda): gpu for gpu, cuda, pid in t.rows("TARGET_INFO_CUDA_DEVICE", "gpuId", "cudaId", "pid") if gpu is not None}
    names = dict(t.rows("TARGET_INFO_GPU", "id", "name"))

    callers = {tid // 0x1000000 % 0x1000000 for (tid,) in t.rows("CUPTI_ACTIVITY_KIND_RUNTIME", "globalTid", order="GROUP BY 1") if tid is not None}
    only = next(iter(callers)) if len(callers) == 1 else None

    def place(globalpid, device):
        """(the process, the GPU). A device number belongs to its process: two can both have a 0."""
        pid = globalpid // 0x1000000 % 0x1000000 if globalpid is not None else only
        gpu = real.get((pid, device))
        if gpu is None:
            gpu = device if len(pids) < 2 else f"{device} of process {pid}"
        if gpu not in run.machines and (gpu in names or device in names):
            run.machines[gpu] = names.get(gpu, names.get(device)) or ""
        return pid, gpu
    contexts = defaultdict(set)
    for table in ("CUPTI_ACTIVITY_KIND_KERNEL", "CUPTI_ACTIVITY_KIND_MEMCPY", "CUPTI_ACTIVITY_KIND_MEMSET"):
        if table in t.has:
            for g, d, c in t.db.execute(f"SELECT DISTINCT {'globalPid' if 'globalPid' in t.has[table] else 'NULL'}, deviceId, contextId FROM {table}"):
                contexts[place(g, d)[1]].add((place(g, d)[0], c))

    def stream(pid, gpu, context, s):
        """A stream's number, which is unique only inside its context."""
        return s if len(contexts[gpu]) < 2 else f"{s} (context {context}" + (f", process {pid})" if len(pids) > 1 else ")")
    for a, b, d, c, s, link, g, name, short, *shape in t.rows("CUPTI_ACTIVITY_KIND_KERNEL", "start", "end", "deviceId", "contextId", "streamId", "correlationId", "globalPid", "demangledName", "shortName",
                                                              "gridX", "gridY", "gridZ", "blockX", "blockY", "blockZ"):
        pid, gpu = place(g, d)
        said = words.get(name) or words.get(short) or "a kernel"
        run.work.append(Work(a, b, TALK if TALKS.search(said) else KERNEL, said, gpu, stream(pid, gpu, c, s), (pid, link) if link is not None else None, {"grid": shape[:3], "block": shape[3:]}))
    for a, b, d, c, s, link, g, size, kind, src, dst in t.rows("CUPTI_ACTIVITY_KIND_MEMCPY", "start", "end", "deviceId", "contextId", "streamId", "correlationId", "globalPid", "bytes", "copyKind", "srcKind", "dstKind"):
        pid, gpu = place(g, d)
        said = f"Memcpy {COPIES.get(kind, 'of an unknown kind')}" + (f" ({PLACES[src]} -> {PLACES[dst]})" if src in PLACES and dst in PLACES else "")
        run.work.append(Work(a, b, COPY, said, gpu, stream(pid, gpu, c, s), (pid, link) if link is not None else None, {"bytes": size}))
    for a, b, d, c, s, link, g, size in t.rows("CUPTI_ACTIVITY_KIND_MEMSET", "start", "end", "deviceId", "contextId", "streamId", "correlationId", "globalPid", "bytes"):
        pid, gpu = place(g, d)
        run.work.append(Work(a, b, FILL, "Memset", gpu, stream(pid, gpu, c, s), (pid, link) if link is not None else None, {"bytes": size}))
    marks = {sync: (stream(*place(g, d), c, s), (place(g, d)[0], link)) for sync, d, c, s, link, g in t.rows("CUPTI_ACTIVITY_KIND_CUDA_EVENT", "eventSyncId", "deviceId", "contextId", "streamId", "correlationId", "globalPid") if sync is not None}
    for kind, d, c, s, link, g, sync in t.rows("CUPTI_ACTIVITY_KIND_SYNCHRONIZATION", "syncType", "deviceId", "contextId", "streamId", "correlationId", "globalPid", "eventSyncId"):
        run.has["waits"] = True
        if kind == STREAM_WAIT and sync in marks and link is not None:
            pid, gpu = place(g, d)
            run.waits.append((gpu, stream(pid, gpu, c, s), (pid, link), *marks[sync]))
    hosts = host(t, words, run)
    zero = min([w.start for w in run.work] + [e.start for events in hosts.values() for e in events])
    last = max([w.end for w in run.work] + [e.end for events in hosts.values() for e in events])
    said = {tid: words.get(n) for n, tid in t.rows("ThreadNames", "nameId", "globalTid")}
    for x in (*run.work, *(e for events in hosts.values() for e in events)):
        x.start, x.end = x.start - zero, max(x.start, x.end) - zero
    for a, b, name, kind in t.rows("PROFILER_OVERHEAD", "start", "end", "nameId", "overheadType"):
        if kind in OURS:
            run.recorder.append((a - zero, b - zero, OURS[kind]))
    for tid, events in hosts.items():
        pid, thread = (tid // 0x1000000 % 0x1000000, tid % 0x1000000) if isinstance(tid, int) else (None, tid)
        run.threads[tid] = Thread(tid, f"{said.get(tid) or 'thread'} {thread}" + (f" of process {pid}" if len(pids) > 1 else ""), events)
    run.steps, marked = steps(run)
    run.whole = (0, last - zero)
    run.close()
    if run.cut == "steps":              # else they weren't the program's turns, and stay names of its parts
        for e in marked:
            e.args["step"] = True
    talks(run)
    if not t.has.get("CUPTI_ACTIVITY_KIND_RUNTIME"):
        run.notes.append("The file has no table of CUDA calls, so no kernel is linked to its launch. Record with --trace=cuda.")
    if "OSRT_API" not in t.has:
        run.notes.append("System calls and locks weren't recorded (--trace=osrt does it), so the host's waiting outside CUDA can't be told from its work.")
    metrics(t, run, zero, set(real.values()))
    began = next((x for (x,) in t.rows("TARGET_INFO_SESSION_START_TIME", "utcEpochNs")), None)
    one, gpus = next(iter(pids)) if len(pids) == 1 else None, sorted({w.gpu for w in run.work}, key=str)
    run.part = {"job": None, "rank": None, "world": None, "local_rank": None, "device": f"GPU {gpus[0]}" if len(gpus) == 1 else None, "host": None, "process": one,
                "clock": {"kind": "unix", "zero": began + zero + run.begin} if began else {"kind": "none", "zero": None}}
    return run


def host(t, words, run) -> dict:
    """thread -> its events: CUDA calls, NVTX ranges and system calls."""
    hosts, spans = defaultdict(list), []
    for a, b, tid, link, name in t.rows("CUPTI_ACTIVITY_KIND_RUNTIME", "start", "end", "globalTid", "correlationId", "nameId"):
        pid = tid // 0x1000000 % 0x1000000 if tid is not None else None
        hosts[tid].append(Event(a, b, CALL, re.sub(r"(_v\d+)?(_ptsz|_ptds)?(_v\d+)?$", "", words.get(name, "a CUDA call")), {"link": (pid, link)} if link is not None else {}))
    for a, b, tid, name in t.rows("OSRT_API", "start", "end", "globalTid", "nameId"):
        hosts[tid].append(Event(a, b, SYSTEM, words.get(name, "a system call"), {}))
    for a, b, kind, text, ident, tid in t.rows("NVTX_EVENTS", "start", "end", "eventType", "text", "textId", "globalTid", where="WHERE eventType IN (59, 60) AND end IS NOT NULL"):
        name = str(text or words.get(ident) or "a range without a name")
        op = OPERATOR.match(name)
        e = Event(a, b, OP, op[1], {}) if op and "::" in op[1] or op and "Backward" in op[1] else Event(a, b, LABEL, name, {"from": "nvtx"})
        if kind == 59:
            hosts[tid].append(e)
        else:                       # a start/end range may overlap others and end on another thread, so it can't sit inside them
            spans.append(e)
    ends = []
    for e in sorted(spans, key=lambda e: e.start):
        i = next((i for i, x in enumerate(ends) if x <= e.start), len(ends))
        ends[i:i + 1] = [e.end]
        hosts[f"NVTX ranges {i + 1}"].append(e)
    return dict(hosts)


def steps(run) -> tuple:
    """The program's steps: the NVTX ranges of one name, numbered or not, that look like a loop's turns and cover the most time; and their events."""
    by = defaultdict(list)
    for key, t in run.threads.items():
        for e in t.events:
            if e.kind == LABEL:
                name, n = number(e.name)
                if STEP.search(name):
                    by[key, name].append((n, e))
    best, most = [], 0
    for (_, name), got in by.items():
        got.sort(key=lambda x: x[1].start)
        if len(got) < 3 or any(x[1].end > y[1].start for x, y in zip(got, got[1:])):
            continue
        covered = sum(e.end - e.start for _, e in got)
        if covered > most:
            numbered = len({n for n, _ in got}) == len(got) and None not in {n for n, _ in got}
            best, most = [(name.strip() or "step", n if numbered else i, e) for i, (n, e) in enumerate(got)], covered
    return [(name, n, e.start, e.end) for name, n, e in best], [e for _, _, e in best]


def metrics(t, run, zero, mapped):
    """The hardware's samples over the explained part, in slices with the least and the most of each. `typeId` holds the GPU in its low 8 bits, and a metric's number belongs to its type."""
    lo, hi = run.begin + zero, run.end + zero
    if "GPU_METRICS" not in t.has or not {"typeId", "metricId", "timestamp", "value"} <= t.has["GPU_METRICS"] or hi <= lo:
        return
    said = {(k, m): n for k, m, n in t.rows("TARGET_INFO_GPU_METRICS", "typeId", "metricId", "metricName")}
    got = defaultdict(lambda: [None, None, 0.0, 0, []])
    asked = f"FROM GPU_METRICS WHERE timestamp BETWEEN ? AND ? AND value IS NOT NULL GROUP BY typeId, metricId, (timestamp - ?) * {SLICES} / ?"
    args = (lo, hi, lo, hi - lo + 1)
    for k, m, at, v, total, n in t.db.execute(f"SELECT typeId, metricId, timestamp, min(value), sum(value), count(value) {asked}", args):       # SQLite gives the row that holds the min
        x = got[k, m]
        x[0] = v if x[0] is None else min(x[0], v)
        x[2] += total
        x[3] += n
        x[4].append((at - zero, v))
    for k, m, at, v in t.db.execute(f"SELECT typeId, metricId, timestamp, max(value) {asked}", args):
        x = got[k, m]
        x[1] = v if x[1] is None else max(x[1], v)
        x[4].append((at - zero, v))
    used = {w.gpu for w in run.work}
    known = used <= mapped          # CUDA's numbers follow CUDA_VISIBLE_DEVICES and the samples' don't: only the file's own table says which card is which
    for (k, m), (least, most, total, n, points) in sorted(got.items()):
        name, gpu = said.get((k, m), f"metric {m}"), k & 0xFF
        unit = re.search(r"\s*\[([^\]]*)\]\s*$", name)
        if known and gpu not in used:           # a card the program didn't use
            continue
        plain = name[:unit.start()] if unit else name
        run.series.append({"name": f"{'GPU' if known else 'card'} {gpu} {plain}", "unit": "%" if unit and "%" in unit[1] else unit[1] if unit else "", "said": f"GPU_METRICS, `{name}`", "points": sorted(set(points)), "all": (least, most, total / n, n)})
    if got and not known:
        run.notes.append("The hardware's samples are by card, and this file doesn't say which card is which CUDA device (no TARGET_INFO_CUDA_DEVICE), so every card's samples are shown.")
