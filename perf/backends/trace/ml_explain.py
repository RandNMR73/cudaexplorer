"""The record of one recorded GPU program: what the GPU did, who was late while it did nothing, and what is worth fixing first."""
from __future__ import annotations

import bisect
import hashlib
import statistics
from collections import Counter, defaultdict
from pathlib import Path

import ml_account
from ml_account import OURS, Host, own_frame
from ml_run import CALL, COPY, FILL, KERNEL, LABEL, PYTHON, TALK, Run, is_step, number, short
import parts  # noqa: E402  perf/parts.py
import record  # noqa: E402  perf/record.py

MOST_SPANS, MOST_STAGES, MOST_POINTS = 20_000, 400, 400
SOURCE = "recorded"
IDLE = "idle"


def pct(v):
    return "under 1%" if 0 < v < 0.005 else f"{v:.0%}"


def ms(t):
    return f"{t / 1e9:.3g} s" if t >= 1e9 else f"{t / 1e6:.3g} ms" if t >= 1e6 else f"{t / 1e3:.3g} us"


def said(who, most=70):
    """A Who in a few words, with its line."""
    name = who.name if len(who.name) <= most else who.name[:most - 3] + "..."
    if who.what == "op":
        name = f"the operator {name}, before its kernel was started"
    at = f" ({Path(who.file).name}:{who.line})" if who.file else ""
    return name + at


STILL = {"storage": "reading or writing files", "network": "the network", "sync": "a lock or another thread", "waiting": "a timer or another process", "system": "system calls"}


def kind_said(what, cause=None):
    return {"system": STILL.get(cause, "system calls"), "data": "loading data", "op": "the framework's operators", "python": "Python", "call": "calls that start or prepare work", "sync": "the GPU itself, in a call that waits for it",
            "label": "a part of the program with nothing finer recorded", "unseen": "something the file doesn't show", "queued": "nothing: the work was started already",
            "start": "the GPU's own time to begin", "recorder": OURS, "unlinked": "work without its call"}[what]


class Sums:
    """Everything the record needs, added up once."""

    def __init__(self, run: Run):
        self.run, self.host = run, Host(run)
        self.length = run.end - run.begin
        self.gpus = ml_account.timeline(run, self.host)
        self.n = len(self.gpus)
        self.chain = ml_account.chain(run, self.host)
        self.states, self.idle, self.alone = defaultdict(float), defaultdict(float), defaultdict(float)       # shares of the run, averaged over the GPUs
        whole = self.length * self.n
        for g in self.gpus.values():
            for a, b, state, what in g["pieces"]:
                self.states[state] += (b - a) / whole
                if state == IDLE:
                    self.idle[what] += (b - a) / whole
                elif state != KERNEL:
                    for w in what:
                        self.alone[id(w)] += (b - a) / whole / len(what)
        self.path = defaultdict(float)                      # (a kind of work, its path) or a Who -> its share of the chain
        for a, b, what, _ in self.chain:
            self.path[what if isinstance(what, ml_account.Who) else (what.kind, ml_account.path_of(what))] += (b - a) / self.length
        talk = sum(g["talk"] for g in self.gpus.values())
        self.talk, self.overlap = talk / whole, sum(g["both"] for g in self.gpus.values()) / talk if talk else None
        self.ready = sum(g["ready"] for g in self.gpus.values()) / whole

    def on_path(self, test):
        """The share of the chain that passes a test on its key."""
        return min(1.0, sum(v for k, v in self.path.items() if test(k)))


def causes_of(s: Sums) -> tuple[list, float]:
    by = defaultdict(list)
    for who, v in s.idle.items():
        if who.cause:
            by[who.cause].append((v, who))
    rows = []
    for cause, got in by.items():
        got.sort(key=lambda x: -x[0])
        total, kinds = sum(v for v, _ in got), defaultdict(float)
        for v, w in got:
            kinds[w.what] += v
        lead = max(kinds, key=kinds.get)
        rows.append({"id": cause, "share": total, "source": SOURCE, "detail": f"the GPU stood idle, waiting for {kind_said(lead, cause)}" if lead not in ("start", "recorder") else f"the GPU stood idle: {kind_said(lead)}",
                     "evidence": ("on the host: " if lead not in ("start", "recorder") else "") + "; ".join(f"{said(w)} {pct(v)}" for v, w in got[:3])
                     + (f"; and {len(got) - 3} more" if len(got) > 3 else ""),
                     "parts": [{"name": w.name if w.what == "recorder" else said(w), "share": v, "source": SOURCE, "file": w.file, "line": w.line} for v, w in got[:12]]})
    if s.states[TALK] > 0:
        more = f" For {pct(s.ready)} of the run the next kernel had been started and waited for it." if s.ready >= 0.005 else ""
        rows.append({"id": "network", "share": s.states[TALK], "source": SOURCE, "detail": "only a collective ran",
                     "evidence": f"the GPU ran a collective's kernel and no other. Its kernel also runs while it waits for the other ranks, and this file can't tell the two apart.{more}"})
    if s.states[COPY] > 0:
        rows.append({"id": "transfer", "share": s.states[COPY], "source": SOURCE, "detail": "only a copy ran", "evidence": "the GPU copied or filled memory and ran no kernel"})
    rows.sort(key=lambda r: -r["share"])
    return rows, min(1.0, max(0.0, 1 - sum(r["share"] for r in rows)))


def device_time(s: Sums) -> list:
    """What the GPU did all the time, as rows that add up to 1."""
    rows = [{"name": "running kernels", "share": s.states[KERNEL], "cause": None}, {"name": "in a collective alone", "share": s.states[TALK], "cause": "network"},
            {"name": "copying alone", "share": s.states[COPY], "cause": "transfer"}]
    kinds = defaultdict(float)
    for who, v in s.idle.items():
        kinds[who.what, who.cause] += v
    for (what, cause), v in sorted(kinds.items(), key=lambda x: -x[1]):
        rows.append({"name": {"unseen": "idle, the host's part isn't in the file", "queued": "idle with work in the queue", "start": "idle, starting a kernel", "unlinked": "idle, no link to a call", "label": "idle, host in a label of its own",
                              "sync": "idle, host waiting for the GPU", "recorder": f"idle, {OURS}", "op": "idle, host in operators", "call": "idle, host in driver calls"}.get(what, f"idle, host: {kind_said(what, cause)}"), "share": v, "cause": cause})
    return [{**r, "source": SOURCE} for r in rows if r["share"] > 0]


def stages(s: Sums) -> tuple[list, int]:
    """The GPU's time by who asked for it: the program's label, the operator, the kernel. All repeats of one path are one row."""
    rows, whole = {}, s.length * s.n
    for g in s.gpus.values():
        for w in (w for w in s.run.work if id(w) in g["work"]):
            full = ml_account.path_of(w)
            for k in range(1, len(full) + 1):
                r = rows.setdefault(full[:k], {"share": 0.0, "count": 0, "times": [], "bytes": 0, "kinds": Counter(), "shapes": Counter(), "seat": Counter(), "calls": set()})
                r["share"] += g["work"][id(w)] / whole
                r["kinds"][w.kind] += g["work"][id(w)]
                if k == len(full):
                    r["times"].append(w.end - w.start)
                r["count"] += 1
                r["bytes"] += int(w.args.get("bytes") or 0)
                _, _, shaped = ml_account.operator(w.call)
                if shaped is not None and len(r["shapes"]) < 1000:
                    r["shapes"][str(shaped.args["Input Dims"])[:200]] += 1
                r["seat"][str(w.args.get("est. achieved occupancy %", ""))] += w.end - w.start
    leaf = Counter(p[-1] for p in rows)
    name = {p: p[-1] if leaf[p[-1]] == 1 else " > ".join(p) for p in rows}
    keep = set()
    for p in sorted(rows, key=lambda p: -rows[p]["share"])[:MOST_STAGES]:
        keep |= {p[:k] for k in range(1, len(p) + 1)}
    out = []
    for p in sorted(keep, key=lambda p: [(-rows[p[:k]]["share"], p[k - 1]) for k in range(1, len(p) + 1)]):
        r = rows[p]
        on = s.on_path(lambda k, p=p: not isinstance(k, ml_account.Who) and k[1][:len(p)] == p)
        cause = {TALK: "network", COPY: "transfer", FILL: "transfer"}
        shares = defaultdict(float)
        for kind, v in r["kinds"].items():
            if kind in cause:
                shares[cause[kind]] += v / (r["share"] * whole)
        low, high = (ms(f(r["times"])) for f in (min, max)) if r["times"] else (None, None)
        detail = [("once" if r["count"] == 1 else f"{r['count']:,} times") + ("" if low is None else f", {low}" + (" each" if r["count"] > 1 else "") if low == high else f", {low} to {high}, usually {ms(statistics.median(r['times']))}")]
        detail += [f"inputs {r['shapes'].most_common(1)[0][0]}" + (f" and {len(r['shapes']) - 1} other shape{'s' if len(r['shapes']) > 2 else ''}" if len(r["shapes"]) > 1 else "")] if r["shapes"] else []
        out.append({"name": name[p], "parent": name.get(p[:-1]), "share": min(1.0, r["share"]), "limit": None, "bytes": r["bytes"] or None, "source": SOURCE, "detail": "; ".join(detail),
                    "causes": [{"id": c, "share": min(1.0, v)} for c, v in shares.items()], "saves": {"low": 0.0, "high": on / 2, "source": "modelled"}})
    return out, len(rows) - len(keep)


def lines(s: Sums) -> list:
    """The program's own lines: the work they started, and the time the GPU waited while they ran."""
    got, whole = defaultdict(lambda: defaultdict(float)), s.length * s.n
    names = {}
    for g in s.gpus.values():
        for w in s.run.work:
            if id(w) in g["work"] and w.call is not None:
                at = own_frame(w.call)
                if at:
                    names[at[:2]] = at[2]
                    got[at[:2]][{TALK: "network", COPY: "transfer", FILL: "transfer"}.get(w.kind)] += g["work"][id(w)] / whole
    for who, v in s.idle.items():
        if who.file:
            got[who.file, who.line][who.cause] += v
    out = []
    for (file, line), by in got.items():
        total = sum(by.values())
        out.append({"file": file, "line": line, "share": min(1.0, total), "source": SOURCE, "causes": [{"id": c, "share": min(1.0, v / total)} for c, v in sorted(by.items(), key=lambda x: -x[1]) if c],
                    **({"function": names[file, line]} if (file, line) in names else {})})
    return sorted(out, key=lambda x: -x["share"])[:200]


def times(v) -> dict:
    v = sorted(v)
    return {"total": sum(v) * 1e-9, "median": statistics.median(v) * 1e-9, "p99": v[min(len(v) - 1, int(len(v) * 0.99))] * 1e-9 if len(v) >= 100 else None, "longest": v[-1] * 1e-9}


def operations(s: Sums) -> list:
    """Copies, collectives, loading data and calls that wait, one row for each kind from one line."""
    by, run = {}, s.run

    def row(key, name, with_, cause, at, unit=None):
        return by.setdefault(key, {"name": name, "unit": unit, "with": with_, "cause": cause, "count": 0, "failed": 0, "times": [], "blocking": 0.0, "bytes": 0,
                                   "file": at[0] if at else None, "line": at[1] if at else None, "source": SOURCE})
    for w in run.work:
        if w.kind == COPY and w.end > run.begin and w.start < run.end:
            at = own_frame(w.call) if w.call else None
            r = row((w.name, w.gpu, at and at[:2]), w.name, None, "transfer", at, f"GPU {w.gpu}")
            r["count"] += 1
            r["times"].append(w.end - w.start)
            r["bytes"] += int(w.args.get("bytes") or 0)
            r["blocking"] += s.alone[id(w)]
    alone = defaultdict(float)
    for w in run.work:
        if w.kind == TALK:
            alone[w.gpu, w.stream, w.start] += s.alone[id(w)]
    marks = sorted((k[2], k, v) for k, v in alone.items())
    for t in run.talks:
        if t["end"] <= run.begin or t["start"] >= run.end:
            continue
        r = row(("talk", t["op"] or t["name"], t["group"], t["gpu"]), t["op"] or t["name"], (f"{t['size']} ranks" if t["size"] else "the other ranks") + (f", group {t['group']}" if t["group"] else ""), "network", None, f"GPU {t['gpu']}")
        r["count"] += 1
        r["times"].append(t["end"] - t["start"])
        r["bytes"] += t["bytes"] or 0
        r["blocking"] += sum(v for a, k, v in marks if k[:2] == (t["gpu"], t["stream"]) and t["start"] <= a < t["end"])
    waited = defaultdict(float)
    for who, v in s.idle.items():
        if who.what in ("data", "sync"):
            waited[who.what] += v
    for thread in s.host.order:
        for e in thread.events:
            if e.end <= run.begin or e.start >= run.end:
                continue
            if e.kind == LABEL and "DataLoader" in e.name:
                r = row(("data", e.name), "next batch from the data loader", None, "waiting" if "MultiProcess" in e.name else "overhead", None)
            elif e.kind == CALL and ml_account.SYNC.search(e.name) and "WaitEvent" not in e.name:
                at = own_frame(e)
                op, _, _ = ml_account.operator(e)
                r = row(("sync", e.name, op.name if op else None, at and at[:2]), e.name, op.name if op else None, "sync", at)
            else:
                continue
            r["count"] += 1
            r["times"].append(min(e.end, run.end) - max(e.start, run.begin))
    out = []
    for key, r in by.items():
        if key[0] == "data":
            r["blocking"] = waited["data"]
        elif key[0] == "sync":
            r["blocking"] = None
        r["seconds"], r["bytes"] = times(r.pop("times")), r["bytes"] or None
        if r["blocking"] is not None:
            r["blocking"] = min(1.0, r["blocking"])
        out.append(r)
    out.sort(key=lambda o: (-(o["blocking"] or 0), -o["seconds"]["total"]))
    return out[:100]


def driver_calls(s: Sums) -> list:
    """Every kind of call to the GPU's driver, with what it cost the host and how long the GPU stood idle for it: [{name, count, total, longest, blocking, seen}] in ns."""
    by, idle, run = {}, defaultdict(float), s.run
    for who, v in s.idle.items():
        if who.what in ("call", "sync"):
            idle[who.name.replace("standing in ", "")] += v
    for t in run.threads.values():
        for e in t.events:
            if e.kind == CALL and e.end > run.begin and e.start < run.end:
                r = by.setdefault(e.name, {"name": e.name, "count": 0, "total": 0, "longest": 0})
                r["count"] += 1
                r["total"] += e.end - e.start
                r["longest"] = max(r["longest"], e.end - e.start)
    return sorted(({**r, "blocking": min(1.0, idle.get(r["name"], 0.0))} for r in by.values()), key=lambda r: (-r["blocking"], -r["total"]))


def overheads(s: Sums) -> list:
    out = [{"name": r["name"], "seen": "seen", "count": r["count"], "seconds": r["total"] * 1e-9, "blocking": r["blocking"], "file": None, "line": None, "source": SOURCE,
            "why": f"the longest took {ms(r['longest'])}"} for r in driver_calls(s)[:40]]
    held = defaultdict(lambda: [0, 0])
    for a, b, name in s.run.recorder:
        if b > s.run.begin and a < s.run.end:
            held[name][0] += 1
            held[name][1] += b - a
    out += [{"name": f"{OURS}: {n}", "seen": "seen", "count": c, "seconds": t * 1e-9, "blocking": None, "file": None, "line": None, "source": SOURCE, "why": "the tool that recorded this"} for n, (c, t) in held.items()]
    return out


def after_reading_back(s: Sums) -> tuple[float, Counter, int]:
    """The idle time that began while the host stood in a call that waits for the GPU, or right after it: (its share, the operators and lines that asked, how many such calls). Such a call
    empties the GPU's queue, so whatever the host does next, the GPU waits for it."""
    share, who, whole = 0.0, Counter(), s.length * s.n
    calls = sorted((e.end, e) for t in s.host.order for e in t.events if e.kind == CALL and ml_account.SYNC.search(e.name) and "WaitEvent" not in e.name and s.run.begin <= e.start < s.run.end) \
        if s.host.order else []
    if not calls:
        return 0.0, who, 0
    ends = [c[0] for c in calls]
    for g in s.gpus.values():
        run_from, total = None, 0
        for a, b, state, _ in [*g["pieces"], (s.run.end, s.run.end, None, None)]:
            if state == IDLE:
                run_from = a if run_from is None else run_from
                total += b - a
                continue
            if run_from is not None:
                i = bisect.bisect_left(ends, run_from)
                if i < len(calls) and calls[i][1].start <= run_from <= calls[i][0] and calls[i][0] <= run_from + total:
                    share += total / whole
            run_from, total = None, 0
    for _, e in calls:
        op, _, _ = ml_account.operator(e)
        at = own_frame(e)
        who[(op.name if op else e.name) + (f" at {Path(at[0]).name}:{at[1]}" if at else "")] += 1
    return share, who, len(calls)


def advice(s: Sums) -> list:
    """What to try, the most that could be saved first (a kernel comes after the largest wait when the GPU computed less than half the time). `at_most` is the time on the chain: without that part, the rest of the chain is still there."""
    Who, out = ml_account.Who, []

    def on(test):
        return s.on_path(lambda k: isinstance(k, Who) and test(k))

    def work(kind):
        return s.on_path(lambda k: not isinstance(k, Who) and k[0] in kind)

    def add(cause, most, idle, try_, why):
        if most >= 0.01:
            out.append({"cause": cause, "try": try_, "predicted": None, "at_most": min(1.0, most), "why": why + (f" The GPU stood idle for it {pct(idle)} of the time." if idle else "")})

    def idle(test):
        return sum(v for k, v in s.idle.items() if test(k))

    def most_of(test, n=2):
        got = sorted(((v, k) for k, v in s.idle.items() if test(k)), key=lambda x: -x[0])
        return "; ".join(f"{said(k)} {pct(v)}" for v, k in got[:n])
    for cause, name, try_ in (
            ("waiting", "data", "Make the data loader keep up: more workers (num_workers), persistent_workers=True and a larger prefetch_factor, or less work for each sample (decode and resize ahead of time)."),
            ("overhead", "data", "Load data outside the training process: num_workers above 0 with persistent_workers=True and pin_memory=True, so that the next batch is ready when a step ends.")):
        def test(k, c=cause, n=name):
            return k.what == n and k.cause == c
        add(cause, on(test), idle(test), try_, "The program got its next batch too late." + (f" It was in {most_of(test)}." if any(k.file for k in s.idle if test(k)) else ""))
    torch = s.run.tool.startswith("PyTorch")            # the words for a fix: PyTorch's own, or CUDA's
    back, asked, calls = after_reading_back(s)
    steps = max(1, len(s.run.steps))

    def host(k):
        return k.what in ("op", "python")
    if on(host) >= 0.01:
        extra, most = "", on(host)
        if back >= 0.05 and calls >= 2 * steps and on(host) >= on(lambda k: k.what == "call"):
            top = asked.most_common(1)[0]
            extra = (f" The program also waits for the GPU {calls / steps:,.0f} times a step, {top[1] / steps:,.0f} of them in {top[0]}. Each empties the GPU's queue: {pct(back)} of the run is idle time that "
                     "begins there. Read values back less often (keep losses on the GPU and read them every 50th step), and the GPU can work while this code runs.")
            most = max(most, s.states[IDLE])                    # with a queue that never empties, only the GPU's own work is left
        ops = sum(v for k, v in s.idle.items() if k.what == "op")
        python = sum(v for k, v in s.idle.items() if k.what == "python")
        lead = "op" if ops >= python else "python"
        try_ = ("Give the GPU larger pieces: torch.compile, the fused or foreach form of an optimizer, or a larger batch. The host's operators take longer than the kernels they start." if lead == "op" else
                f"Take this code out of the way of the next kernel: {most_of(lambda k: k.what == 'python', 1).rsplit(' ', 1)[0]}. Move it to another thread or process, or do it less often.")
        add("overhead", most, idle(host), try_, f"The GPU had nothing to do until the host got through this: {most_of(host)}.{extra}")

    def calls_(k):
        return k.what == "call"
    slow = sorted(((v, k) for k, v in s.path.items() if isinstance(k, Who) and calls_(k)), key=lambda x: -x[0])
    if slow:
        name = slow[0][1].name
        do = ((f"Keep memory instead of asking the driver for it with {name}: PyTorch's caching allocator does when nothing calls torch.cuda.empty_cache() and sizes repeat." if torch else
               f"Keep memory instead of asking the driver for it with {name}: allocate once before the loop, or use cudaMallocAsync and its pool.") if "alloc" in name.lower() or "Free" in name else
              f"Start fewer and larger kernels: {'torch.compile, fused optimizers, or ' if torch else ''}a CUDA graph for a part that never changes." if "aunch" in name else f"See why the program calls {name} here, and move it before the loop.")
        row = next((r for r in driver_calls(s) if r["name"] == name), None)
        one = ""
        if row and row["count"] > 1 and row["longest"] > 0.5 * row["total"]:
            one = f"One of the {row['count']:,} calls of {name} took {ms(row['longest'])} of their {ms(row['total'])}."
            do = f"Record later steps first: a single {name} took most of this time, as the first use of a kernel does while its code is loaded. " + ("torch.profiler.schedule(wait=…, warmup=…, active=…) leaves the first steps out." if torch else "nsys profile --delay leaves the first seconds out.")
        add("launch", on(calls_), idle(calls_), do, one + (" " if one else "") + f"The host was inside calls to the GPU's driver while the GPU had nothing to do: {most_of(calls_) or name}.")
    for cause, do in (("storage", "Read files ahead of time, in another thread or process."), ("network", "Fetch from the network ahead of time, in another thread or process."),
                      ("sync", "Look at what this waited for: another thread, or the GPU itself."), ("waiting", "Look at what this waited for: a timer or another process."), ("system", "Look at what this system call does here.")):
        def test(k, c=cause):
            return k.cause == c and k.what in ("system", "sync")
        add(cause, on(test), idle(test), do, f"The program stood in {most_of(test) or 'a call'} before it gave the GPU its next work.")
    if s.states[COPY] or work((COPY, FILL)) >= 0.01:
        copies = Counter()
        for w in s.run.work:
            if w.kind == COPY:
                copies[w.name] += s.alone[id(w)]
        name = copies.most_common(1)[0][0] if copies else "copies"
        pinned = "pin_memory=True in the data loader and .to(device, non_blocking=True)" if torch else "cudaMallocHost for the host's side and cudaMemcpyAsync on a stream of its own"
        do = (f"Copy from pinned memory without waiting: {pinned}, so that the copy runs while the last step still computes." if "Pageable" in name and "HtoD" in name else
              f"Copy to the host less often, or into pinned memory {'with non_blocking=True' if torch else 'with cudaMemcpyAsync'}, and wait for it once." if "DtoH" in name else "Copy while the GPU computes, on a stream of its own, or copy less.")
        add("transfer", work((COPY, FILL)), s.states[COPY], do, f"The GPU ran no kernel while it copied, mostly in {name}.".replace(" The GPU stood idle for it", ""))
        if out and out[-1]["cause"] == "transfer":
            out[-1]["why"] = f"For {pct(s.states[COPY])} of the run the GPU copied and ran no kernel, mostly in {name}."
    if s.talk:
        alone = Counter()
        for t in s.run.talks:
            alone[t["op"] or t["name"]] += t["end"] - t["start"]
        name = alone.most_common(1)[0][0] if alone else "collectives"
        most = work((TALK,))
        if most >= 0.01:
            out.append({"cause": "network", "predicted": None, "at_most": most, "try": f"Let {name} run while the GPU computes, or send less: larger buckets, gradient accumulation, a lower precision on the wire.",
                        "why": f"Collectives ran for {pct(s.talk)} of the time, and kernels ran beside them for {pct(s.overlap)} of that. A collective also waits for the slowest rank, and one rank's file can't show that: look at all ranks' files "
                               "together before changing the network."})
    out.sort(key=lambda a: -a["at_most"])
    kernels = sorted(((v, k) for k, v in s.path.items() if not isinstance(k, Who) and k[0] == KERNEL), key=lambda x: -x[0])
    if kernels:
        v, (_, path) = kernels[0]
        whole = work((KERNEL,))
        row = {"cause": "compute", "predicted": None, "at_most": v, "try": f"Look into the kernel {path[-1]}" + (f", started by {path[-2]}" if len(path) > 1 else "") + ". This file says how long it ran and not what limited it: Nsight Compute's or "
               "rocprofv3's counters do, and `why` reads their exports.", "why": f"Kernels take {pct(whole)} of the path that sets the run's length, and this one is the largest. Making the kernel instant would save at most its own part."}
        if v >= 0.01:
            # an instant kernel is no goal, and a wait can go away: while the GPU computes less than half the time, a wait worth having comes first
            after = 1 if out and out[0]["at_most"] >= 0.1 and s.states[KERNEL] < 0.5 else 0
            at = next((i for i, a in enumerate(out) if i >= after and a["at_most"] < v), len(out))
            out.insert(at, row)
    return out[:8]


def labels(run: Run) -> list:
    """The program's own names for its parts, each with the spread of its calls. The shape is agreed with perf/moments."""
    by = {}
    for t in run.threads.values():
        for e in t.events:
            if e.kind != LABEL or e.end <= run.begin or e.start >= run.end:
                continue
            name, _ = number(e.name)
            key = name if is_step(e) else e.name
            r = by.setdefault(key, {"name": key, "kind": "region", "from": e.args.get("from", "record_function"), "file": None, "line": None, "count": 0, "time": None, "waits": [], "slow": None, "source": SOURCE})
            r["count"] += 1
            r["time"] = parts.add(r["time"], e.end - e.start)
    return sorted(by.values(), key=lambda r: -r["time"]["total"])[:200]


def odd_step(s: Sums):
    """(number, ns, the usual ns, what grew the most, by how much) for the slowest step when it is over 1.2 times the usual one."""
    steps = [x for x in s.run.steps]
    if len(steps) < 3:
        return None
    usual = statistics.median(b - a for _, _, a, b in steps)
    slow = max(steps, key=lambda x: x[3] - x[2])
    if slow[3] - slow[2] < 1.2 * usual:
        return None
    did = []
    for _, n, a, b in steps:
        got = defaultdict(float)
        for g in s.gpus.values():
            for x, y, state, what in g["pieces"]:
                if y > a and x < b:
                    key = {KERNEL: "kernels ran longer", TALK: "a collective ran alone for longer", COPY: "copies took longer"}.get(state) or f"the GPU waited longer for the host ({kind_said(what.what)})"
                    got[key] += (min(y, b) - max(x, a)) / s.n
        did.append((n, got))
    mine = next(got for n, got in did if n == slow[1])
    grew = {k: v - statistics.median(got.get(k, 0.0) for _, got in did) for k, v in mine.items()}
    what = max(grew, key=grew.get)
    return slow[1], slow[3] - slow[2], usual, what, grew[what]


def thinned(points, most=MOST_POINTS):
    """At most `most` points, with the least and the most of every stretch."""
    if len(points) <= most:
        return points
    out, size = [], len(points) / (most / 2)
    for i in range(most // 2):
        part = points[int(i * size):max(int(i * size) + 1, int((i + 1) * size))]
        lo, hi = min(part, key=lambda p: p[1]), max(part, key=lambda p: p[1])
        out += [lo] if lo == hi else sorted((lo, hi), key=lambda p: p[0])
    return out


def series(run: Run) -> list:
    out = []
    for x in run.series:
        points = [(t, v) for t, v in x["points"] if run.begin <= t <= run.end]
        if points:
            v = [p[1] for p in points]
            least, most, mean, count = x.get("all") or (min(v), max(v), sum(v) / len(v), len(v))
            out.append({"name": x["name"], "unit": x["unit"], "source": SOURCE, "said": x["said"], "least": least, "most": most, "mean": mean, "count": count,
                        "points": [[(t - run.begin) * 1e-9, y] for t, y in thinned(points)]})
    return out


def answer(s: Sums, tips, unexplained) -> str:
    busy, idle = s.states[KERNEL], s.states[IDLE]
    gpu = "The GPU" if s.n == 1 else f"The {s.n} GPUs, on average,"
    out = f"{record.unsaid(unexplained)}{gpu} ran kernels {pct(busy)} of the time"
    rest = [(s.states[TALK], "was in a collective alone"), (s.states[COPY], "only copied"), (idle, "stood idle")]
    rest = [f"{text} {pct(v)}" for v, text in rest if v >= 0.005]
    out += (", " + ", ".join(rest[:-1]) if len(rest) > 1 else "") + (f" and {rest[-1]}" if rest else "") + "."
    if idle >= 0.05:
        kinds = defaultdict(float)
        for who, v in s.idle.items():
            kinds[who.what, who.cause] += v
        what, cause = max(kinds, key=kinds.get)
        who = max((k for k in s.idle if (k.what, k.cause) == (what, cause)), key=s.idle.get)
        v = kinds[what, cause]
        out += {"queued": f" For {pct(v)} it had work in its queue that didn't begin, and the file doesn't say why.", "unlinked": f" For {pct(v)} the file doesn't link the next work to the call that started it.",
                "start": f" For {pct(v)} it was only starting its next kernel: the kernels are very short.", "recorder": f" For {pct(v)} the profiler that recorded this held it up.",
                "unseen": f" For {pct(v)} it waited for the host, which was doing something the file doesn't show: record with {'with_stack=True' if s.run.tool.startswith('PyTorch') else 'NVTX ranges and --trace=osrt'}.",
                "label": f" For {pct(v)} it waited for the host, in {who.name}.", "data": f" For {pct(v)} it waited for the next batch: {said(who)}."}.get(
                    what, f" For {pct(v)} it waited for the host, which was busy with {kind_said(what, cause)}, most of it in {said(who)}.")
        blank = sum(v for k, v in s.idle.items() if k.what == "unseen")
        if what != "unseen" and blank >= 0.05:
            out += f" For another {pct(blank)} it waited for the host, and the file doesn't show what that was doing."
    if s.overlap is not None and s.talk >= 0.05:
        out += f" Kernels ran beside {pct(s.overlap)} of the time in collectives."
    if tips:
        out += f" Fix first: {tips[0]['try'].split(':')[0].split('. ')[0].rstrip('.')}, which could save at most {pct(tips[0]['at_most'])} of the run."
    odd = odd_step(s)
    if odd:
        out += f" Step {odd[0]} took {ms(odd[1])} and the usual one {ms(odd[2])}: {odd[3]}, by {ms(odd[4])}."
    return out


def digest(path) -> str:
    out = hashlib.sha256()
    with path.open("rb") as f:
        for part in iter(lambda: f.read(1 << 20), b""):
            out.update(part)
    return out.hexdigest()


def explain(run: Run, path) -> dict:
    s = Sums(run)
    path, start, one = Path(path), run.begin, 1e-9
    causes, unexplained = causes_of(s)
    tips = advice(s)
    rows, dropped = stages(s)

    def at(t):
        return (min(max(t, run.begin), run.end) - start) * one
    units, spans, moves = [], [], []
    used = {gpu: sum(b - a for a, b, state, _ in g["pieces"] if state != IDLE) for gpu, g in s.gpus.items()}
    everything = sum(used.values()) or 1
    for gpu, g in s.gpus.items():
        by = defaultdict(float)
        for a, b, state, what in g["pieces"]:
            c = what.cause if state == IDLE else {TALK: "network", COPY: "transfer"}.get(state)
            if c:
                by[c] += (b - a) / s.length
        name = f"GPU {gpu}"
        units.append({"id": name, "kind": "GPU", "parent": None, "busy": min(1.0, used[gpu] / s.length), "share": min(1.0, used[gpu] / everything), "source": SOURCE,
                      "causes": [{"id": c, "share": min(1.0, v)} for c, v in sorted(by.items(), key=lambda x: -x[1])]})
        streams = defaultdict(list)
        for w in run.work:
            if w.gpu == gpu and w.end > run.begin and w.start < run.end:
                streams[w.stream].append((max(w.start, run.begin), min(w.end, run.end)))
        for stream, got in sorted(streams.items(), key=lambda x: str(x[0])):
            busy = sum(b - a for a, b in ml_account.merged(got))
            units.append({"id": f"{name} stream {stream}", "kind": "stream", "parent": name, "busy": min(1.0, busy / s.length), "share": min(1.0, busy / everything), "causes": [], "source": SOURCE})
    for t in s.host.order:
        busy = sum(b - a for a, b, e in t.during(run.begin, run.end) if (s.host.who(e) or ml_account.UNSEEN).what not in ("unseen", "label"))
        units.append({"id": t.name, "kind": "host thread", "parent": None, "busy": min(1.0, busy / s.length), "share": 0.0, "causes": [], "source": SOURCE})
    kept = [w for w in run.work if w.end > run.begin and w.start < run.end]
    late = [(gpu, a, b, who) for gpu, g in s.gpus.items() for a, b, state, who in g["pieces"] if state == IDLE]
    left = max(0, len(kept) + len(late) - MOST_SPANS)
    if left:
        least = sorted([w.end - w.start for w in kept] + [b - a for _, a, b, _ in late], reverse=True)[MOST_SPANS]
        kept, late = [w for w in kept if w.end - w.start > least], [x for x in late if x[2] - x[1] > least]
    for w in kept:
        spans.append({"unit": f"GPU {w.gpu} stream {w.stream}", "name": short(w.name) if w.kind in (KERNEL, TALK) else w.name, "start": at(w.start), "end": at(w.end), "cause": {TALK: "network", COPY: "transfer"}.get(w.kind), "source": SOURCE})
    for gpu, a, b, who in late:
        spans.append({"unit": f"GPU {gpu}", "name": f"idle: {said(who)}", "start": at(a), "end": at(b), "cause": who.cause, "source": SOURCE})
    sizes = defaultdict(int)
    for w in run.work:
        if w.kind == COPY and w.args.get("bytes") and "HtoD" in w.name or w.kind == COPY and w.args.get("bytes") and "DtoH" in w.name:
            sizes[w.gpu, "HtoD" in w.name] += int(w.args["bytes"])
    if sizes:
        units.append({"id": "host memory", "kind": "memory", "parent": None, "busy": 0.0, "share": 0.0, "causes": [], "source": SOURCE})
        moves = [{"from": "host memory" if into else f"GPU {g}", "to": f"GPU {g}" if into else "host memory", "bytes": n, "busy": None, "limit": None, "source": SOURCE} for (g, into), n in sizes.items()]
    long = [b - a for _, _, a, b in run.steps]
    full = [x for x in long if len(long) < 3 or x > 0.1 * statistics.median(long)]
    metric = {"name": "time of one step", "unit": "ms", "value": statistics.median(full) / 1e6, "low": min(full) / 1e6, "high": max(full) / 1e6, "samples": len(full), "source": SOURCE} if len(full) > 1 else \
        {"name": "time of one run", "unit": "ms", "value": s.length / 1e6, "low": s.length / 1e6, "high": s.length / 1e6, "samples": 1, "source": SOURCE}
    chain = defaultdict(float)
    for k, v in s.path.items():
        chain[k if isinstance(k, ml_account.Who) else k[0]] += v
    names = {KERNEL: "kernels", TALK: "collectives", COPY: "copies", FILL: "filling memory"}
    unlinked = sum(w.call is None for w in run.work)
    caveats = [f"This was recorded earlier ({run.tool}). Nothing was run.",
               "The GPU counts as idle when no kernel, copy or collective ran on it, and as waiting for the host until the call that started its next work began. Time in which kernels ran is under unexplained: a timeline says how long a kernel took, not what limited it.",
               "What could be saved at most is a part's time on the longest chain: from the end of the run back through what each kernel, copy and call had to wait for. "
               "The links say which call started what; where a wait has no link, the last thing that ended before it is taken, and where the host shows nothing while the GPU worked, it is taken to have waited for it. The chain: "
               + ", ".join(f"{names.get(k) or said(k)} {pct(v)}" for k, v in sorted(chain.items(), key=lambda x: -x[1])[:6]) + ".",
               "Recording costs the host time in every operator and call, and the file doesn't say how much. Without the profiler the program waits less for its host than this shows."]
    if run.cut == "steps" and run.whole:
        out = max(0, (run.whole[1] - run.whole[0]) - s.length)
        caveats.append(f"Explained are the {len(run.steps)} steps, from the start of the first." + (f" The rest of the file, {ms(out)}, is the profiler's own start and stop or lies outside the steps." if out > 0.001 * s.length else ""))
    elif run.cut == "work":
        caveats.append("The file marks no steps, so this goes from the first call that started work to the end of the last work. " + ("Call prof.step() once a step" if run.tool.startswith("PyTorch") else "Put an NVTX range called `step` around each turn of the loop") + " to have each one compared.")
    if not run.has.get("python"):
        caveats.append("Python wasn't recorded (with_stack=True does it), so the host's time outside operators has no line." if run.tool.startswith("PyTorch") else
                       "The host is known by its CUDA calls, NVTX ranges and system calls. What it computed in between has no name here, and nothing has a line of source.")
    if run.grain > 1:
        caveats.append("The file's times are whole microseconds, so a gap of one or two microseconds may be rounding.")
    if unlinked:
        caveats.append(f"{unlinked:,} of {len(run.work):,} pieces of GPU work have no call in the file. The wait before one of them has no cause here.")
    if left:
        caveats.append(f"Only the {MOST_SPANS:,} longest spans are kept. The shares use all of them.")
    if dropped:
        caveats.append(f"{dropped:,} smaller stages are left out.")
    rec = {"format": 1, "backend": "trace", "target": {"name": next((run.machines[g] for g in s.gpus if run.machines.get(g)), None) or "a GPU the file doesn't name", "detail": ", ".join(x for x in (run.tool, run.detail, f"{s.n} GPUs" if s.n > 1 else "") if x)},
           "subject": {"file": path.name, "function": "", "digest": digest(path)}, "workload": {"inputs": "whatever the recorded run used", "generated": False},
           "metric": metric, "limit": None, "causes": causes, "unexplained": unexplained, "device_time": device_time(s), "units": units, "moves": moves, "spans": sorted(spans, key=lambda x: (x["start"], -x["end"])),
           "timeline": {"aligned": True, "complete": False}, "stages": rows, "operations": operations(s), "overheads": overheads(s), "lines": lines(s), "labels": labels(run),
           "steps": [{"step": n, "start": at(a), "end": at(b), "from": "program", "source": SOURCE, "name": name} for name, n, a, b in run.steps],
           "advice": tips, "caveats": [run.untried] * bool(run.untried) + caveats + run.notes, "answer": answer(s, tips, unexplained)}
    got = series(run)
    if got:
        rec["series"] = got
    if run.part:
        rec["part"] = run.part
    return rec


def trace(run: Run):
    """The same run for the timeline page: the GPU's streams and the threads that start their work, and the chain, which here follows the file's links."""
    from trace_read import WAIT, WORK, Trace
    s = Sums(run)
    workers, spans = {}, []

    def on(worker, place, name, a, b, state):
        a, b = max(a, run.begin), min(b, run.end)
        if b > a:
            workers[worker] = place
            spans.append((worker, name, (a - run.begin) * 1e-9, (b - run.begin) * 1e-9, state))
    for w in run.work:
        on(f"GPU {w.gpu} stream {w.stream}", f"GPU {w.gpu}", short(w.name) if w.kind in (KERNEL, TALK) else w.name, w.start, w.end, WORK)
    for t in s.host.order:
        for e in t.events:
            waits = e.kind == CALL and ml_account.SYNC.search(e.name) or e.kind == LABEL and "MultiProcess" in e.name
            on(t.name, t.name, (number(e.name)[0] or e.name) if is_step(e) else f"{ml_account.base(e.name.split('(')[0])}{e.name[len(e.name.split('(')[0]):]}" if e.kind == PYTHON else e.name, e.start, e.end, WAIT if waits else WORK)
    links, after = [], None
    for a, b, what, e in reversed(s.chain):
        after = e.thread.name if e is not None else after if isinstance(what, ml_account.Who) and after else s.host.main.name if isinstance(what, ml_account.Who) else f"GPU {what.gpu} stream {what.stream}"
        links.append((after, (a - run.begin) * 1e-9, (b - run.begin) * 1e-9))
    tips = advice(s)
    return Trace(run.tool, "", workers, spans, "stream or thread", "GPU or thread", next((run.machines[g] for g in s.gpus if run.machines.get(g)), ""), complete=False, links=links[::-1], answer=answer(s, tips, causes_of(s)[1]),
                 caveats=[run.untried] * bool(run.untried) + ["A thread counts as waiting only in calls that wait for the GPU and for the data loader's workers. Threads that started no work on the GPU are left out."])
