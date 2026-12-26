"""Reads one trace of PyTorch's profiler (Kineto) into a Run. A Chrome trace holds the same events for a viewer; this keeps what they mean.

Written from Kineto's writer at ae1f4eb (2026-12; libkineto/src/output_json.cpp, CuptiActivity.h, include/ActivityType.h, include/MetadataFieldCatalog.h)
and PyTorch at ae3ed2f (torch/csrc/autograd/profiler_kineto.cpp, profiler_python.cpp, torch/utils/data/dataloader.py). Traces from 2022 use other names
(`Kernel`, `Runtime`, `async_gpu`, `external id`), and AMD's calls begin with `hip`. Both are read.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from decimal import Decimal

from ml_run import CALL, COPY, FILL, KERNEL, LABEL, OP, PYTHON, TALK, Event, Run, Thread, Work, number
from trace_read import NotATrace

HOST = {"cpu_op": OP, "user_annotation": LABEL, "python_function": PYTHON, "cuda_runtime": CALL, "cuda_driver": CALL, "runtime": CALL, "xpu_runtime": CALL, "xpu_driver": CALL,
        "privateuse1_runtime": CALL, "privateuse1_driver": CALL}
GPU = {"kernel": KERNEL, "gpu_memcpy": COPY, "memcpy": COPY, "gpu_memset": FILL, "memset": FILL}
MARKS = (b'"cpu_op"', b'"cuda_runtime"', b'"gpu_memcpy"', b'"user_annotation"', b'"Runtime"', b'"Kernel"')            # the last two: files from 2022 and before
TALKS = re.compile(r"nccl|rccl|^hccl", re.I)
# CUPTI's kinds of overhead that are the recorder's. The others (Lazy Function Loading, Driver Compiler, Command Buffer Full) are CUDA's own
RECORDER = {"Buffer Flush", "Instrumentation", "Resource", "Activity Buffer Request"}
SIZES = {"float": 4, "double": 8, "half": 2, "bfloat16": 2, "int": 4, "long": 8, "char": 1, "byte": 1, "bool": 1, "short": 2, "signed char": 1, "unsigned char": 1, "complexfloat": 8,
         "complexdouble": 16, "float16": 2, "float32": 4, "float64": 8, "int8": 1, "uint8": 1, "int16": 2, "int32": 4, "int64": 8}
OPS = (("reduce_scatter", "reduce_?scatter"), ("all_reduce", "all_?reduce"), ("all_gather", "all_?gather"), ("all_to_all", "all_?to_?all"), ("broadcast", "broadcast"), ("barrier", "barrier"),
       ("gather", "gather"), ("scatter", "scatter"), ("reduce", "reduce"), ("send", "send"), ("recv", "recv"))


def is_one(data) -> bool:
    """Whether a JSON file's bytes look like this profiler's, before it is parsed."""
    return data.lstrip()[:1] == b"{" and any(m in data for m in MARKS) and b'"traceEvents"' in data


def parse(data) -> dict:
    """The document, with times that keep every digit: a time since 1970 in microseconds has more than a float holds."""
    return json.loads(data, parse_float=Decimal)


def ns(us) -> int:
    return int(us * 1000)


def op_of(name):
    s = str(name or "").lower()
    return next((op for op, says in OPS if re.search(says, s)), None)


def whole(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def bytes_of(args) -> int | None:
    """What one rank puts in or takes out of a collective, whichever is more."""
    size = SIZES.get(str(args.get("dtype", "")).lower())
    n = [x for x in (whole(args.get("In msg nelems")), whole(args.get("Out msg nelems"))) if x is not None]
    return size * max(n) if size and n else None


def ranks_of(v):
    """[0, 1, 2] as a tuple; None when Kineto shortened the list with dots."""
    got = re.fullmatch(r"\s*\[([\d,\s]*)\]\s*", str(v or ""))
    return tuple(int(x) for x in got[1].split(",") if x.strip()) if got else None


def read(doc) -> Run:
    """A Run. `run.talks` holds each collective: {name, op, group, ranks, peer, seq, bytes, dtype, start, end, launch, stream, gpu}, with the times of the GPU's own
    kernels, and of the host's call in `launch`."""
    rows, names, hosts, gpu_labels, memory, counters, async_ = doc["traceEvents"], {}, defaultdict(list), [], defaultdict(list), defaultdict(list), []
    run = Run("PyTorch profiler")
    lo = hi = None
    whole_us, zero = True, None
    for e in rows:
        if not isinstance(e, dict):
            continue
        ph, cat = e.get("ph"), str(e.get("cat", "")).lower()
        if ph == "M":
            if e.get("name") in ("process_name", "thread_name", "process_labels"):
                names[e["name"], e.get("pid"), e.get("tid")] = str(next(iter((e.get("args") or {}).values()), ""))
            continue
        if ph not in ("X", "i", "C"):
            continue
        at = ns(e["ts"])
        if zero is None:
            zero = at
        at -= zero
        args = e.get("args") or {}
        if ph == "C":
            for k, v in args.items():
                if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool):
                    counters[str(e.get("pid")), str(e["name"]), k].append((at, float(v)))
            continue
        if ph == "i":
            if e.get("name") == "[memory]" and whole(args.get("Device Type")) not in (0, None):
                memory[whole(args.get("Device Id"))].append((at, float(args.get("Total Allocated", 0)), float(args.get("Total Reserved", 0))))
            continue
        if cat == "trace":
            run.whole = (at, at + ns(e["dur"]))
            continue
        long = max(0, ns(e.get("dur") or 0))
        whole_us = whole_us and at % 1000 == 0 and long % 1000 == 0
        name, end = str(e.get("name", "")), at + long
        lo, hi = min(at, lo) if lo is not None else at, max(end, hi) if hi is not None else end
        if cat in HOST:
            kind = HOST[cat]
            args = {k: v for k, v in args.items() if k not in ("Record function id", "Fwd thread id", "cbid")}
            if kind == CALL:
                args["link"] = whole(args.get("correlation"))
            hosts[e.get("pid"), e.get("tid")].append(Event(at, end, kind, name, args))
        elif cat in GPU:
            kind = TALK if GPU[cat] == KERNEL and TALKS.search(name) else GPU[cat]
            gpu, stream = args.get("device", e.get("pid")), args.get("stream", e.get("tid"))
            run.work.append(Work(at, end, kind, name, gpu, stream, whole(args.get("correlation")), args))
        elif cat == "gpu_user_annotation":
            gpu_labels.append((at, end, name))
        elif cat in ("cuda_sync", "xpu_sync"):
            if whole(args.get("wait_on_stream")) not in (None, -1) and name == "Stream Wait Event":
                run.waits.append((args.get("device", e.get("pid")), args.get("stream"), whole(args.get("correlation")), args["wait_on_stream"], whole(args.get("wait_on_cuda_event_record_corr_id"))))
            run.has["waits"] = True
        elif cat == "overhead" and name in RECORDER:
            run.recorder.append((at, end, name))
    if lo is None:
        raise NotATrace("This PyTorch trace holds no finished event.")
    run.zero, run.whole, run.grain = zero, run.whole or (lo, hi), 1000 if whole_us else 1
    seen = set()
    for (pid, tid), events in hosts.items():
        said = names.get(("thread_name", pid, tid), f"thread {tid}").strip()
        said = re.sub(r"^thread (\d+) \((.*)\)$", r"\2 \1", said)
        said = said if said not in seen else f"{said} ({pid}, {tid})"
        seen.add(said)
        run.threads[pid, tid] = Thread((pid, tid), said, events)
        for e in events:
            if e.name.startswith("ProfilerStep#") and number(e.name)[1] is not None:
                run.steps.append(("ProfilerStep", number(e.name)[1], e.start, e.end))
            run.has["python"] = run.has.get("python") or e.kind == PYTHON or "Call stack" in e.args
            run.has["shapes"] = run.has.get("shapes") or "Input Dims" in e.args
    once = {}
    for s in run.steps:                     # one number written twice, as for two threads, is the longer one
        if s[:2] not in once or s[3] - s[2] > once[s[:2]][3] - once[s[:2]][2]:
            once[s[:2]] = s
    run.steps = list(once.values())
    props = doc.get("deviceProperties")
    for p in props if isinstance(props, list) else []:
        if isinstance(p, dict):
            run.machines[p.get("id")] = str(p.get("name", ""))
    for gpu, points in sorted(memory.items(), key=lambda x: str(x[0])):
        points.sort(key=lambda p: p[0])
        run.series += [{"name": f"GPU {gpu} memory in tensors", "unit": "B", "said": "PyTorch's [memory] events, `Total Allocated`", "points": [(t, a) for t, a, _ in points]},
                       {"name": f"GPU {gpu} memory PyTorch keeps", "unit": "B", "said": "PyTorch's [memory] events, `Total Reserved`", "points": [(t, r) for t, _, r in points]}]
    for (pid, name, key), points in counters.items():
        run.series.append({"name": " ".join(x for x in (pid, name if name != key else "", key) if x), "unit": "", "said": f"the trace's counter `{name}`", "points": sorted(points)})
    run.close()
    talks(run)
    dist = doc.get("distributedInfo") if isinstance(doc.get("distributedInfo"), dict) else {}
    gpus = sorted({w.gpu for w in run.work}, key=str)
    base = whole(doc.get("baseTimeNanoseconds")) or 0
    start = base + zero + run.begin
    unix = base > 0 or start > 10 ** 18                 # without a base, a time is since 1970 only when it is long enough to be
    pid = next((k[0] for k in run.threads), None)
    run.part = {"job": str(doc["trace_id"]) if doc.get("trace_id") and dist.get("world_size") == 1 else None, "rank": whole(dist.get("rank")), "world": whole(dist.get("world_size")), "local_rank": None,
                "device": f"cuda:{gpus[0]}" if len(gpus) == 1 and not str(run.machines.get(gpus[0], "")).startswith("AMD") else f"GPU {gpus[0]}" if len(gpus) == 1 else None, "host": None,
                "process": pid if isinstance(pid, int) and pid >= 0 else None, "clock": {"kind": "unix", "zero": start} if unix and start >= 0 else {"kind": "none", "zero": None}}
    return run


def talks(run):
    """The collectives, each with the GPU kernels that the one host call started."""
    of, order = {}, []
    for w in run.work:
        if w.kind != TALK or w.call is None:
            continue
        ups = list(w.call.ups())
        top = next((e for e in ups if "Collective name" in e.args), None) or next((e for e in ups if e.name == "record_param_comms"), None) \
            or next((e for e in ups if re.match(r"c10d::|nccl:", e.name)), None) or w.call
        if id(top) not in of:
            of[id(top)] = (top, [])
            order.append(id(top))
        of[id(top)][1].append(w)
    for k in order:
        top, work = of[k]
        # newer Kineto repeats the collective's fields on the kernel itself
        a = {**top.args, **{k: v for k, v in work[0].args.items() if k in ("Collective name", "dtype", "In msg nelems", "Out msg nelems", "Group size", "Process Group Name", "Process Group Ranks", "Seq",
                                                                           "Src Rank", "Dst Rank")}}
        named = next((e.name for e in work[0].call.ups() if op_of(e.name)), None)
        op = op_of(a.get("Collective name")) or op_of(named) or op_of(work[0].name)
        peer = whole(a.get("Dst Rank")) if op == "send" else whole(a.get("Src Rank")) if op == "recv" else None
        group = a.get("Process Group Name")
        run.talks.append({"name": str(a.get("Collective name") or named or work[0].name), "op": op, "group": None if group is None else str(group), "ranks": ranks_of(a.get("Process Group Ranks")),
                          "peer": peer if peer is not None and peer >= 0 else None, "seq": whole(a.get("Seq")), "bytes": bytes_of(a), "dtype": a.get("dtype"), "size": whole(a.get("Group size")),
                          "start": min(w.start for w in work), "end": max(w.end for w in work), "launch": top.start, "stream": work[0].stream, "gpu": work[0].gpu})
