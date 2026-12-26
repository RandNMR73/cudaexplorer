"""Reads the recordings of one job as streams of events, whichever tool made them. Nothing is kept here, so a recording of any length can be read.

    for device, event in events(path): ...

`device` tells several devices in one file apart (None when there is one). An event is a tuple, with times in whole nanoseconds on that file's own clock:

    ("meta", {...})                                  rank, world, device, host, clock and what else the file says; may come more than once
    ("step", loop, number, a, b, from)               a turn of the program's own loop
    ("compute", a, b, name)                          the device worked
    ("comm", a, b, op, group, bytes, peer, seq, issued)       an exchange with other ranks. group is a key of an earlier ("group", ...), peer the other rank of a send or receive
    ("group", key, ranks or None, name)
    ("copy" | "input" | "host", a, b, name, bytes)   between host and device; waiting for the next batch; the host's own work
    ("amount", at, what, number)                     work done, such as items or cpu_ns, in the step that holds `at`
    ("memory", used, total)                          bytes in use at some moment
    ("numa", {...})                                  where pages and threads were, by memory node
    ("note", sentence)

Field names come from the tools' own sources and documents: Kineto's output_json.cpp, Nsight Systems' SQLite schema, rocprofiler-sdk's data_views.sql, XProf's
xplane.proto. docs/PERF_JOB.md says which of them were tried on a real recording.
"""
from __future__ import annotations

import bisect
import gzip
import importlib.util
import json
import re
import sqlite3
import sys
from array import array
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHUNK = 1 << 20
MARK = b'{"job log":'
STEP = re.compile(r"^(?:ProfilerStep#|step[ _#:]*|iteration[ _#:]*)(\d+)$", re.I)
RANK_IN_NAME = re.compile(r"rank[_\-. ]?(\d+)", re.I)
OPS = [(n, re.compile(p, re.I)) for n, p in (
    ("reduce_scatter", r"reduce_?scatter"), ("all_reduce", r"all_?reduce"), ("all_gather", r"all_?gather"), ("all_to_all", r"all_?to_?all"), ("broadcast", r"broadcast|bcast"), ("barrier", r"barrier"),
    ("permute", r"permute|send_?recv"), ("send", r"(?<![a-z])[a-z]{0,2}send"), ("recv", r"(?<![a-z])[a-z]{0,2}recv"), ("gather", r"gather"), ("scatter", r"scatter"), ("reduce", r"reduce"))]
SIZES = {"float": 4, "float32": 4, "int": 4, "int32": 4, "double": 8, "float64": 8, "long": 8, "int64": 8, "long int": 8, "half": 2, "float16": 2, "bfloat16": 2, "short": 2, "int16": 2, "byte": 1, "char": 1,
         "int8": 1, "uint8": 1, "unsigned char": 1, "signed char": 1, "bool": 1, "complexfloat": 8, "c10::bfloat16": 2, "c10::half": 2}
WAITS = re.compile(r"(Synchronize|WaitEvent|StreamWait|QueryEvent)")
COLLECTIVE = re.compile(r"(nccl|rccl)", re.I)


class NotAJob(Exception):
    """It can't be read as part of a job. The text says why."""


def op_of(name):
    """The common name of a collective, whatever the library calls it."""
    s = re.sub(r"^(nccl|rccl|MPI_|gloo|c10d|xccl)[:_]*(DevKernel_?|DevFunc_?)?", "", str(name), flags=re.I).replace("-", "_")
    return next((n for n, p in OPS if p.search(s)), None) or (s.lower()[:40] or "unknown")


# ---- JSON as a stream ----

def json_stream(f):
    """(key, value) of a JSON object read piece by piece. A list under `traceEvents`, or a bare list, comes as ("event", item) for each item.
    A file that was cut short gives what is whole, then ("cut", None)."""
    dec, buf, at, end = json.JSONDecoder(parse_float=str), "", 0, False         # a fraction stays text: times near 1.6e15 us lose their ns as a float

    def more():
        nonlocal buf, at, end
        got = f.read(CHUNK)
        buf, at = buf[at:] + got, 0
        end = end or not got
        return bool(got)

    def skip():
        nonlocal at
        while True:
            while at < len(buf) and buf[at] in " \t\r\n,:":
                at += 1
            if at < len(buf) or not more():
                return buf[at] if at < len(buf) else ""

    def value():
        nonlocal at
        skip()
        while True:
            try:
                v, stop = dec.raw_decode(buf, at)
                if stop < len(buf) or end or not more():
                    at = stop
                    return v
            except ValueError:
                if not more():
                    raise EOFError from None

    def items():
        nonlocal at
        at += 1
        while True:
            c = skip()
            if c == "]":
                at += 1
                return
            if not c:
                raise EOFError
            yield "event", value()
    try:
        first = skip()
        if first == "[":
            yield from items()
            return
        if first != "{":
            raise NotAJob("It isn't JSON.")
        at += 1
        while True:
            c = skip()
            if c == "}":
                return
            if not c:
                raise EOFError
            key = value()
            if key == "traceEvents" and skip() == "[":
                yield from items()
            else:
                yield key, value()
    except EOFError:
        yield "cut", None


def text(path):
    return gzip.open(path, "rt", encoding="utf-8", errors="replace") if str(path).endswith(".gz") else open(path, encoding="utf-8", errors="replace")


def ns(us):
    """Microseconds as whole nanoseconds, exactly when they come as text."""
    if isinstance(us, str) and re.fullmatch(r"-?\d+\.\d+", us):
        whole, part = us.split(".")
        n = int(part[:3].ljust(3, "0")) + (part[3:4] >= "5")
        return int(whole) * 1000 + (-n if us[0] == "-" else n)
    return us * 1000 if isinstance(us, int) else int(round(float(us) * 1000))


def external(args):
    """The host call a kernel belongs to. Older PyTorch wrote it in lower case."""
    return args.get("External id", args.get("external id"))


def ranks_of(said):
    """The ranks in "[0, 1, 2, 3]". None when they aren't all written out: Kineto shortens long lists with dots."""
    if isinstance(said, (list, tuple)):
        return tuple(int(x) for x in said)
    s = str(said or "")
    return tuple(int(x) for x in re.findall(r"\d+", s)) if re.fullmatch(r"\s*\[?\s*\d[\d\s,]*\]?\s*", s) else None


# ---- one reader for each format ----

def log(path):
    """This project's own log (job/mark.py, job/mark.h): one JSON value a line, so a program that was killed leaves everything up to then.
    A step's end is written after the exchanges in it. That order counts where the times don't tell: the last rank to arrive can be through an exchange within one tick of the clock,
    and the next step then begins at the very time that exchange did. So an exchange waits here for the next line, and one that the step's end follows is put just before it."""
    ended, held = False, []
    with text(path) as f:
        for i, row in enumerate(f):
            try:
                x = json.loads(row)
            except ValueError:
                yield None, ("note", "The log is cut short: its last line is not whole.")
                break
            if i == 0:
                yield None, ("meta", {**{k: v for k, v in x.items() if k != "job log"}, "tool": x.get("tool", "this profiler's own marks")})
                continue
            k = x[0]
            if held and (k not in ("c", "s") or k == "c" and x[2] > held[-1][1]):
                yield from ((None, e) for e in held)
                held = []
            if k == "c":
                held.append(("comm", x[2], x[3], op_of(x[1]), x[5], x[4], x[6], x[7], None))
            elif k == "g":
                yield None, ("group", x[1], tuple(x[2]) if x[2] is not None else None, x[3])
            elif k == "s":
                yield from ((None, (*e[:8], max(x[3], x[4] - 1)) if e[1] >= x[4] else e) for e in held)
                held = []
                yield None, ("step", x[1], x[2], x[3], x[4], "program")
                for what, n in (("items", x[5]), ("cpu_ns", x[6])):
                    if n is not None:
                        yield None, ("amount", x[3], what, n)
            elif k == "w":
                yield None, ("compute", x[1], x[2], x[3])
            elif k in ("i", "h", "p"):
                yield None, ({"i": "input", "h": "host", "p": "copy"}[k], x[1], x[2], x[3] if len(x) > 3 else "", x[4] if len(x) > 4 else 0)
            elif k == "m":
                yield None, ("memory", x[1], x[2])
            elif k == "n":
                yield None, ("numa", x[1])
            elif k == "end":
                ended = True
    yield from ((None, e) for e in held)
    if not ended:
        yield None, ("note", "The program ended before it closed its log, so its last moments may be missing.")


TOLD = ("Collective name", "dtype", "In msg nelems", "Out msg nelems", "Process Group Name", "Process Group Description", "Process Group Ranks", "Seq", "Src Rank", "Dst Rank")


def collectives(kernels, calls, asked, issued):
    """One row for each collective: its kernels joined, with what the kernel says of it, or else the host's operation that started the kernel. (device, start, end, op, what is said, asked for at)"""
    want = {k[6] for k in kernels if k[6] is not None and "Collective name" not in k[4]}
    where = {c: (calls[1][i], calls[2][i]) for i, c in enumerate(calls[0]) if c in want}
    for v in asked.values():
        v.sort(key=lambda x: x[0])
    begins, out, order = {k: [x[0] for x in v] for k, v in asked.items()}, {}, []
    for dev, a, b, name, said, ext, cid in kernels:
        at, one = issued.get(ext), ext
        if "Collective name" not in said and cid in where:
            t, thread = where[cid]
            i = bisect.bisect_right(begins.get(thread, ()), t) - 1
            if i >= 0 and asked[thread][i][1] >= t:
                at, _, more = asked[thread][i]
                said, one = {**more, **said}, (thread, i)
        op = op_of(said.get("Collective name") or name)
        key = (dev, one, op, said.get("Seq"), said.get("Process Group Name"), said.get("Src Rank"), said.get("Dst Rank")) if one is not None else len(order)
        if key in out:
            out[key][1], out[key][2] = min(out[key][1], a), max(out[key][2], b)
        else:
            out[key] = [dev, a, b, op, said, at]
            order.append(key)
    return [out[k] for k in order]


def pytorch(path):
    """PyTorch's profiler (Kineto), or any Chrome trace with a rank. Collectives are the device's own nccl kernels."""
    zero, issued, waiting, gpu_steps, cpu_steps, groups, cut, total, seen_gpu = None, {}, [], [], [], set(), False, {}, False
    calls, asked, says_itself = (array("q"), array("q"), []), {}, False        # which host call started a kernel, and what the host's operation says of a collective: older versions say it nowhere else
    with text(path) as f:
        for key, e in json_stream(f):
            if key == "cut":
                cut = True
            elif key == "baseTimeNanoseconds":
                zero = int(e)
            elif key == "distributedInfo" and isinstance(e, dict):
                yield None, ("meta", {"rank": e.get("rank"), "world": e.get("world_size")})
            elif key == "deviceProperties" and isinstance(e, list):
                for d in e:
                    if isinstance(d, dict):
                        total[d.get("id")] = d.get("totalGlobalMem") or d.get("totalMemory")
                        yield d.get("id"), ("meta", {"machine": d.get("name"), "kind": "gpu", "device": f"cuda:{d.get('id')}"})
            elif key in ("made_up", "host", "job") and e:
                yield None, ("meta", {key: e})
            elif key == "event" and isinstance(e, dict):
                ph, name, args = e.get("ph"), str(e.get("name", "")), e.get("args") or {}
                if ph == "i" and name == "[memory]" and args.get("Device Type") == 1:
                    dev = args.get("Device Id")
                    yield dev, ("memory", int(args.get("Total Reserved") or args.get("Total Allocated") or 0), total.get(dev))
                if ph != "X" or e.get("dur") is None:
                    continue
                cat, a = str(e.get("cat", "")).lower(), ns(e["ts"])
                b = a + ns(e["dur"])
                if cat in ("kernel", "concurrent_kernel"):
                    seen_gpu, dev = True, args.get("device")
                    if "Collective name" in args or COLLECTIVE.match(name):
                        says_itself = says_itself or "Collective name" in args
                        waiting.append((dev, a, b, name, {k: args[k] for k in TOLD if k in args}, external(args), args.get("correlation")))
                    else:
                        yield dev, ("compute", a, b, name)
                elif cat == "gpu_memcpy":
                    yield args.get("device"), ("copy", a, b, name, int(args.get("bytes") or 0))
                elif cat == "gpu_memset":
                    yield args.get("device"), ("compute", a, b, name)
                elif cat == "gpu_user_annotation" and STEP.match(name):
                    gpu_steps.append((args.get("device"), int(STEP.match(name)[1]), a, b))
                elif cat == "user_annotation" and STEP.match(name):
                    cpu_steps.append((int(STEP.match(name)[1]), a, b))
                elif "dataloader" in name.lower() and "enumerate" in name.lower():
                    yield None, ("input", a, b, name, 0)
                elif cat in ("cpu_op", "user_annotation", "python_function", "cuda_runtime") and not WAITS.search(name):
                    if name == "record_param_comms":
                        if external(args) is not None:
                            issued[external(args)] = a
                        if "Collective name" in args:
                            asked.setdefault(f"{e.get('pid')} {e.get('tid')}", []).append((a, b, {k: args[k] for k in TOLD if k in args}))
                    elif cat == "cuda_runtime" and not says_itself and args.get("correlation") is not None:
                        calls[0].append(int(args["correlation"]))
                        calls[1].append(a)
                        calls[2].append(sys.intern(f"{e.get('pid')} {e.get('tid')}"))
                    yield None, ("host", a, b, "", 0)
    for dev, a, b, op, args, at in collectives(waiting, calls, asked, issued):
        ranks, who = ranks_of(args.get("Process Group Ranks")), str(args.get("Process Group Name", "")) or "?"
        group = who if ranks is None else ",".join(map(str, ranks))
        if (dev, group) not in groups:
            groups.add((dev, group))
            yield dev, ("group", group, ranks, str(args.get("Process Group Description") or who))
        size = max(int(args.get("In msg nelems") or 0), int(args.get("Out msg nelems") or 0)) * SIZES.get(str(args.get("dtype", "")).lower(), 0)
        peer = args.get("Dst Rank") if op == "send" else args.get("Src Rank") if op == "recv" else None
        yield dev, ("comm", a, b, op, group, size, peer, args.get("Seq"), at)
    if gpu_steps:                               # on the device a step lasts until the next one's first kernel, so nothing falls between two
        by = {}
        for dev, n, a, b in gpu_steps:
            x = by.setdefault(dev, {}).setdefault(n, [a, b])
            x[0], x[1] = min(x[0], a), max(x[1], b)
        for dev, steps in by.items():
            row = sorted((a, b, n) for n, (a, b) in steps.items())
            for i, (a, b, n) in enumerate(row):
                yield dev, ("step", None, n, a, row[i + 1][0] if i + 1 < len(row) else b, "program")
    else:
        for n, a, b in cpu_steps:
            yield None, ("step", None, n, a, b, "program")
        if cpu_steps and seen_gpu:
            yield None, ("note", "The steps are the host's, and the device can lag behind them, so a step's last kernels may be counted in the next one.")
    yield None, ("meta", {"tool": "PyTorch's profiler", "clock": {"kind": "unix", "zero": zero} if zero is not None else {"kind": "none", "zero": None}})
    if cut:
        yield None, ("note", "The file is cut short. What is whole was read.")


def columns(db, table):
    return {r[1] for r in db.execute(f'PRAGMA table_info("{table}")')}


PID = "/ 0x1000000 % 0x1000000"                 # the process id inside Nsight Systems' globalTid and globalPid


def nsight(db, have):
    """An Nsight Systems export: nsys export --type sqlite. One file can hold every GPU and process of a machine."""
    words = dict(db.execute("SELECT id, value FROM StringIds")) if "StringIds" in have else {}
    start = db.execute("SELECT utcEpochNs FROM TARGET_INFO_SESSION_START_TIME").fetchone() if "TARGET_INFO_SESSION_START_TIME" in have else None
    host = db.execute("SELECT value FROM TARGET_INFO_SYSTEM_ENV WHERE lower(name) = 'hostname' LIMIT 1").fetchone() if "TARGET_INFO_SYSTEM_ENV" in have else None
    yield None, ("meta", {"tool": "Nsight Systems", "kind": "cpu", "host": host and str(host[0]), "clock": {"kind": "unix", "zero": int(start[0])} if start and start[0] else {"kind": "none", "zero": None}})
    ranks = dict(db.execute(f"SELECT globalTid {PID}, rank FROM MPI_RANKS")) if "MPI_RANKS" in have else {}
    kernels, of = "CUPTI_ACTIVITY_KIND_KERNEL" in have, {}
    if kernels:
        for pid, dev in db.execute(f"SELECT DISTINCT globalPid {PID}, deviceId FROM CUPTI_ACTIVITY_KIND_KERNEL"):
            of.setdefault(pid, dev)
        names = dict(db.execute("SELECT id, name FROM TARGET_INFO_GPU")) if "TARGET_INFO_GPU" in have else {}
        for pid, dev in of.items():
            yield dev, ("meta", {"process": pid, "device": f"cuda:{dev}", "local_rank": dev, "kind": "gpu", "machine": names.get(dev)})
    where = {p: of.get(p, f"process {p}" if len(ranks) > 1 else None) for p in {*ranks, *of}}
    for pid, rank in ranks.items():
        yield where[pid], ("meta", {"rank": rank, "world": len(ranks), "process": pid})
    size_of = {}
    if "NVTX_EVENTS" in have:
        js = "jsonText" if "jsonText" in columns(db, "NVTX_EVENTS") else "NULL"
        for a, b, said, i, pid, more in db.execute(f"SELECT start, end, text, textId, globalTid {PID}, {js} FROM NVTX_EVENTS WHERE end IS NOT NULL ORDER BY start"):
            name = said if said is not None else words.get(i) or ""
            m = STEP.match(name)
            if m:
                yield where.get(pid), ("step", None, int(m[1]), a, b, "program")
            elif re.match(r"nccl[A-Z]", name):
                got = re.search(r'"[^"]*(?:size|bytes)[^"]*"\s*:\s*"?(\d+)', more or "", re.I)
                size_of.setdefault(pid, []).append((a, b, int(got[1]) if got else 0))
    if kernels:
        starts, begins = {}, {p: [x[0] for x in v] for p, v in size_of.items()}
        if size_of and "CUPTI_ACTIVITY_KIND_RUNTIME" in have:
            for cid, a, pid in db.execute(f"SELECT correlationId, start, globalTid {PID} FROM CUPTI_ACTIVITY_KIND_RUNTIME"):
                if pid in size_of:
                    starts[pid, cid] = a
        groups = set()
        for a, b, dev, i, cid, pid in db.execute(f"SELECT start, end, deviceId, shortName, correlationId, globalPid {PID} FROM CUPTI_ACTIVITY_KIND_KERNEL WHERE end IS NOT NULL ORDER BY start"):
            name = words.get(i) or "kernel"
            if not COLLECTIVE.match(name):
                yield dev, ("compute", a, b, name)
                continue
            if dev not in groups:
                groups.add(dev)
                yield dev, ("group", "all", None, "all")
            at, size = starts.get((pid, cid)), 0
            if at is not None:
                k = bisect.bisect_right(begins[pid], at) - 1
                size = size_of[pid][k][2] if k >= 0 and size_of[pid][k][1] >= at else 0
            yield dev, ("comm", a, b, op_of(name), "all", size, None, None, at)
        if groups:
            yield None, ("note", "Nsight Systems doesn't say which ranks a collective was between, so all of them are taken as one group.")
    if "CUPTI_ACTIVITY_KIND_MEMCPY" in have:
        for a, b, dev, size, kind in db.execute("SELECT start, end, deviceId, bytes, copyKind FROM CUPTI_ACTIVITY_KIND_MEMCPY WHERE end IS NOT NULL"):
            yield dev, ("copy", a, b, f"copy kind {kind}", size or 0)
    yield from mpi(db, have, words, where, ranks)


def mpi(db, have, words, where, ranks):
    """MPI calls in an Nsight Systems export. A communicator's members are ranks of the whole job there."""
    sizes, members, made = {}, {}, set()
    if "MPI_COMMUNICATORS" in have:
        for rank, handle, size, who in db.execute("SELECT rank, commHandle, size, members FROM MPI_COMMUNICATORS"):
            sizes[rank, handle], members[rank, handle] = size, ranks_of(who)
    for table, other in (("MPI_COLLECTIVES_EVENTS", "NULL"), ("MPI_P2P_EVENTS", "remoteRank")):
        if table not in have:
            continue
        for a, b, pid, i, comm, size, peer in db.execute(f"SELECT start, end, globalTid {PID}, textId, commHandle, size, {other} FROM {table} WHERE end IS NOT NULL ORDER BY start"):
            rank, dev = ranks.get(pid), where.get(pid)
            got = members.get((rank, comm))
            if got is None and ranks and sizes.get((rank, comm), len(ranks)) == len(ranks):
                got = tuple(sorted(ranks.values()))
            key = f"comm {comm}" if got is None else ",".join(map(str, got))
            if (dev, key) not in made:
                made.add((dev, key))
                yield dev, ("group", key, got, "MPI")
            yield dev, ("comm", a, b, op_of(words.get(i) or "MPI"), key, size or 0, peer, None, None)


def rocm(db, have):
    """rocprofv3's database (rocpd), through the views it defines."""
    yield None, ("meta", {"tool": "rocprofv3", "clock": {"kind": "monotonic", "zero": 0}})
    row = db.execute("SELECT hostname, pid FROM processes LIMIT 1").fetchone() if "processes" in have else None
    if row:
        yield None, ("meta", {"host": row[0], "process": row[1]})
    made = set()
    for a, b, dev, name in db.execute("SELECT start, end, agent_type_index, name FROM kernels ORDER BY start"):
        if dev not in made:
            made.add(dev)
            yield dev, ("meta", {"kind": "gpu", "device": f"GPU {dev}", "local_rank": dev})
            yield dev, ("group", "all", None, "all")
        if COLLECTIVE.match(str(name)):
            yield dev, ("comm", a, b, op_of(name), "all", 0, None, None, None)
        else:
            yield dev, ("compute", a, b, str(name))
    if "memory_copies" in have:
        for a, b, dst, src, name, size in db.execute("SELECT start, end, dst_agent_type_index, src_agent_type_index, name, size FROM memory_copies"):
            yield (src if "DEVICE_TO_HOST" in str(name).upper() else dst), ("copy", a, b, str(name), size or 0)
    if "regions" in have:
        for a, b, name in db.execute("SELECT start, end, name FROM regions ORDER BY start"):
            m = STEP.match(str(name))
            if m:
                yield None, ("step", None, int(m[1]), a, b, "program")


def database(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        have = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}
        if "StringIds" in have or any(t.startswith("CUPTI_") for t in have):
            yield from nsight(db, have)
        elif "kernels" in have:
            yield from rocm(db, have)
        else:
            raise NotAJob(f"{Path(path).name} is a database, but not one of Nsight Systems or rocprofv3.")
    except sqlite3.DatabaseError as err:
        raise NotAJob(f"{Path(path).name} is damaged, or from another version: {err}") from None
    finally:
        db.close()


XLA = ("all-reduce", "all-gather", "all-to-all", "reduce-scatter", "collective-permute", "collective-broadcast")


def xla_groups(said):
    """replica_groups={{0,1},{2,3}} or [2,2]<=[4], and source_target_pairs. A form that isn't one of these gives None."""
    m = re.search(r"(?:replica_groups|source_target_pairs)=\{(\{[\d,{}\s]*\})\}", said)
    if m:
        return [tuple(map(int, x.split(","))) for x in re.findall(r"\{([\d,\s]+)\}", m[1])]
    m = re.search(r"replica_groups=\[(\d+),(\d+)\]<=\[(\d+)\](?!T)", said)
    if m and int(m[1]) * int(m[2]) == int(m[3]):
        n, k = int(m[1]), int(m[2])
        return [tuple(range(i * k, i * k + k)) for i in range(n)]
    return None


def xla_bytes(said):
    """The bytes of an operation's result, the first array only: a permute's start lists its input, output and handles."""
    m = re.search(r"=\s*\(?([a-z]+)(\d+)[a-z\d]*\[([\d,]*)\]", said)
    if not m:
        return 0
    n = 1
    for x in m[3].split(","):
        n *= int(x) if x else 1
    return n * int(m[2]) // 8


def xprof(path):
    """XProf's capture of a TPU host: every chip is a device of its own. This one is read whole, because its format has names after their first use."""
    file = ROOT / "perf/backends/tpu/xplane.py"
    if not file.is_file():
        raise NotAJob("Reading an XProf capture needs perf/backends/tpu, which isn't here.")
    if "job_xplane" not in sys.modules:
        spec = importlib.util.spec_from_file_location("job_xplane", file)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["job_xplane"] = mod
        spec.loader.exec_module(mod)
    data = Path(path).read_bytes()
    try:
        planes = sys.modules["job_xplane"].read(gzip.decompress(data) if str(path).endswith(".gz") else data)
    except (ValueError, OSError, EOFError) as err:
        raise NotAJob(f"{Path(path).name}: {err}") from None
    chips = [p for p in planes if re.fullmatch(r"/device:(TPU|GPU):\d+", p.name) and p.line("XLA Ops") and p.line("XLA Ops").events]
    if not chips:
        raise NotAJob(f"{Path(path).name} has no operations of a TPU in it.")
    for c in chips:
        dev = int(c.name.rsplit(":", 1)[1])
        yield dev, ("meta", {"tool": "XProf", "kind": "tpu", "machine": str(c.stats.get("device_type_string") or "TPU"), "device": f"TPU {dev}", "rank": dev, "local_rank": dev, "world": len(chips),
                             "host": "the capture's host", "clock": {"kind": "device", "zero": 0}})
        modules = [(e.name.split("(")[0], round(e.start * 1e9), round((e.start + e.seconds) * 1e9)) for e in (c.line("XLA Modules").events if c.line("XLA Modules") else ())]
        busy = {}
        for name, a, b in modules:
            busy[name] = busy.get(name, 0) + b - a
        main = max(busy, key=busy.get) if busy else None         # the program with the most time is the loop, and its runs are the steps
        for n, (_, a, b) in enumerate(sorted((m for m in modules if m[0] == main), key=lambda m: m[1])):
            yield dev, ("step", main, n, a, b, "counted")
        begun, made = {}, set()
        for e in sorted(c.line("XLA Ops").events, key=lambda e: (e.start, -e.seconds)):
            kind, a, b, said = str(e.stats.get("hlo_category") or ""), round(e.start * 1e9), round((e.start + e.seconds) * 1e9), e.name
            if not kind.startswith(XLA):
                if kind not in ("while", "conditional", "call"):
                    yield dev, ("compute", a, b, kind or "operation")
                continue
            words = re.findall(r"%([\w.\-]+)", said)
            if kind.endswith("-start"):
                begun[words[0]] = (a, said)
                continue
            if kind.endswith("-done"):
                first = next((begun.pop(k) for k in words[1:] if k in begun), None)
                if not first:
                    continue
                a, said = first
            got, permute = xla_groups(said), "permute" in kind
            group = None if got is None else tuple(sorted({x for g in got for x in g})) if permute else next((g for g in got if dev in g), None)
            key = "all" if group is None else ",".join(map(str, group))
            if key not in made:
                made.add(key)
                yield dev, ("group", key, group, "XLA")
            yield dev, ("comm", a, b, op_of(kind), key, xla_bytes(said), next((g[0] for g in got if g[1] == dev), None) if got and permute else None, None, None)
    yield None, ("note", "Which chip arrived last rests on how long each one was in an operation, not on the capture's clocks.")


def record(path):
    """A saved answer of this profiler that says which part of a job it is."""
    with text(path) as f:
        x = json.load(f)
    rec = x.get("record", x)
    p = rec.get("part")
    if not isinstance(p, dict):
        raise NotAJob(f"{Path(path).name} is an answer of this profiler, but it doesn't say which part of a job it is.")
    yield None, ("meta", {**p, "tool": f"this profiler, {rec['backend']}", "kind": "cpu" if rec["backend"] in ("cpu", "linux") else "gpu", "machine": rec["target"]["name"]})
    for s in rec.get("steps", []):
        yield None, ("step", s.get("name"), s["step"], round(s["start"] * 1e9), round(s["end"] * 1e9), s["from"])
    yield None, ("group", "all", None, "all")
    for s in rec["spans"]:
        a, b = round(s["start"] * 1e9), round(s["end"] * 1e9)
        if s["cause"] is None:
            yield None, ("compute", a, b, s["name"])
        elif s["cause"] in ("network", "transfer", "sync") and op_of(s["name"]) in dict(OPS):
            yield None, ("comm", a, b, op_of(s["name"]), "all", 0, None, None, None)


def sniff(path):
    """The reader for a file, by what is in it, or None."""
    path = Path(path)
    if path.name.endswith((".pb", ".pb.gz")):
        return xprof if ".xplane." in path.name else None
    try:
        with (gzip.open(path) if path.suffix == ".gz" else open(path, "rb")) as f:
            head = f.read(4096)
    except (OSError, EOFError):
        return None
    if head.startswith(b"SQLite format 3\0"):
        return database
    if head.startswith(MARK):
        return log
    if head.lstrip()[:1] in (b"{", b"["):
        if any(w in head for w in (b'"traceEvents"', b'"schemaVersion"', b'"ph"', b'"baseTimeNanoseconds"')):
            return pytorch
        if b'"backend"' in head and b'"format"' in head:
            return record
    return None


def events(path):
    path = Path(path)
    if path.suffix == ".nsys-rep":
        raise NotAJob(f"{path.name} is Nsight Systems' own format. Export it first: nsys export --type sqlite {path.name}")
    how = sniff(path)
    if not how:
        raise NotAJob(f"{path.name} isn't a recording this can read.")
    m = RANK_IN_NAME.search(path.name)
    if m:
        yield None, ("meta", {"rank_in_name": int(m[1])})
    yield from how(path)
