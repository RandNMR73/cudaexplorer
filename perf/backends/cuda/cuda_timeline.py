"""Accounts for a whole program's time, from its start to its end, out of what cuda_watch.cpp and cuda_calls.cpp wrote: when the GPU ran kernels, copied, or
stood idle; and while it was idle, what the thread that gives it work was doing or waiting for, and at which line.

Pure, with the standard library only: it runs beside the program, so that a long run comes back as a short summary.
"""
from __future__ import annotations

import bisect
from collections import defaultdict

KINDS = {"1": "host to device", "2": "device to host", "8": "device to device", "10": "GPU to GPU", "fill": "fill"}
CAUSE = {"n": "network", "s": "storage", "t": "waiting", "p": "waiting", "l": "sync", "i": "sync", "m": "system", "g": "overhead"}
MOST = 400


def read(text) -> dict:
    """cuda_watch.cpp's file. Its times are moved to the clock everything else uses."""
    out = {"kernels": [], "copies": [], "calls": [], "own": [], "python": {}, "native": {}, "begin": None, "end": None, "pid": None, "notes": []}
    rows = [r.split("\t") for r in text.splitlines()]
    shift = next((int(f[2]) - int(f[1]) for f in rows if f[0] == "I" and len(f) > 3), 0)
    for f in rows:
        try:
            if f[0] == "K":
                out["kernels"].append((int(f[1]) + shift, int(f[2]) + shift, int(f[3]), f[4], f[5], f[6]))
            elif f[0] == "C":
                out["copies"].append((int(f[1]) + shift, int(f[2]) + shift, int(f[3]), KINDS.get(f[4], "other"), int(f[5])))
            elif f[0] == "D":
                out["calls"].append((int(f[1]) + shift, int(f[2]) + shift, int(f[3]), int(f[4]), f[5]))
            elif f[0] == "W":
                out["own"].append((int(f[1]) + shift, int(f[2]) + shift))
            elif f[0] == "P":
                out["python"][int(f[1])] = (f[2], int(f[3]), f[4])
            elif f[0] == "N":
                out["native"][int(f[1])] = tuple(f[2:])
            elif f[0] == "I":
                out["begin"], out["pid"] = int(f[1]) + shift, int(f[3])
            elif f[0] == "E":
                out["end"] = int(f[1]) + shift
            elif f[0] == "X":
                out["notes"].append(f[1])
        except (ValueError, IndexError):
            continue        # the last row of a process that was killed
    return out


def read_calls(text, end) -> dict | None:
    """cuda_calls.cpp's file of one process: {pid, parent, start, end, threads: {thread: [(start, end, kind, name, bytes, failed, with, line)]}}."""
    out = None
    for row in text.splitlines():
        f = row.split("\t")
        try:
            if f[0] == "S" and not out:       # a second one is the same process after it started another program in its place
                out = {"pid": int(f[2]), "parent": int(f[3]), "start": int(f[1]), "end": end, "threads": defaultdict(list), "short": {}}
            elif f[0] == "B" and out and not f[8].startswith(("/proc/", "/sys/", "/tmp/watch.", "/tmp/calls.")):       # no disk behind these, and the last two are ours
                line = (f[9], int(f[10]), f[11]) if len(f) > 11 else None
                out["threads"][int(f[3])].append((int(f[1]), int(f[2]), f[4], f[5], int(f[6]), f[7] == "1", f[8], line))
            elif f[0] == "T" and out:
                n, ns = out["short"].get(f[1], (0, 0))
                out["short"][f[1]] = (n + int(f[2]), ns + int(f[3]))
            elif f[0] == "E" and out:
                out["end"] = int(f[1])
        except (ValueError, IndexError):
            continue
    if out:
        for t, rows in out["threads"].items():
            rows.sort(key=lambda r: r[:2])
            clear, at = [], 0
            for r in rows:            # one inside another, such as a file closed by a garbage collection, is counted once
                if r[1] > at:
                    clear.append((max(r[0], at), *r[1:]))
                    at = r[1]
            out["threads"][t] = clear
    return out


def blocks(grid) -> int:
    n = 1
    for x in grid.split("x"):
        n *= int(x)
    return n


def during(rows, lo, hi):
    """The calls of one thread that overlap [lo, hi). They are in order and don't overlap each other."""
    i = max(0, bisect.bisect_right(rows, (lo, float("inf"))) - 1)
    while i < len(rows) and rows[i][0] < hi:
        if rows[i][1] > lo:
            yield max(lo, rows[i][0]), min(hi, rows[i][1]), rows[i]
        i += 1


def follow(lo, hi, call, thread, home, family):
    """What a wait for another thread or process came down to: [(seconds' start, end, cause, call or None)]. First a network or file call that someone in the
    program was in at that moment, then a helper process at work, then another thread's timer, and if nobody shows a reason, the wait itself."""
    left, out = [(lo, hi)], []

    def take(spans):
        nonlocal left
        for a, b, cause, who in spans:
            rest = []
            for x, y in left:
                p, q = max(a, x), min(b, y)
                if q > p:
                    out.append((p, q, cause, who))
                    rest += [(x, p)] if p > x else []
                    rest += [(q, y)] if y > q else []
                else:
                    rest.append((x, y))
            left = rest
    others = [(p, t, rows) for p in family for t, rows in p["threads"].items() if t != thread]
    for kinds in ("n", "s"):
            # a call that was still waiting when this one woke up can't be what woke it
        take([(a, b, CAUSE[kinds], c) for _, _, rows in others for a, b, c in during(rows, lo, hi) if c[2] in kinds and c[1] <= hi + 1_000_000])
    children = [p for p in family if p["parent"] == home["pid"]]
    for p in children if call[2] == "p" else []:
        if lo < p["start"] < hi and not any(o["start"] < p["start"] and o["end"] > lo for o in children if o is not p):
            take([(lo, p["start"], "system", call)])        # it waited for a process that had not begun to run yet
    for p in family:
        if p is not home and call[2] == "p" or p is not home and p["parent"] == home["pid"]:
            main = p["threads"].get(p["pid"], [])
            at = max(lo, p["start"])
            for a, b, _ in [*during(main, lo, hi), (min(hi, p["end"]), hi, None)]:
                if a > at:
                    take([(at, a, "overhead", call)])       # nothing held it up: it was working
                at = max(at, b)
    take([(a, b, "waiting", c) for _, _, rows in others for a, b, c in during(rows, lo, hi) if c[2] == "t" and c[1] <= hi + 1_000_000])
    return out + [(a, b, CAUSE[call[2]], call) for a, b in left]


def summary(seen, sms, line_of=lambda addresses, kernel: None, processes=(), begin=None, end=None) -> dict:
    """Seconds in each state from `begin` to `end`, and who asked for them.

    At each moment the GPU counts as running kernels if any runs, else as copying, else as idle. An idle moment is `launch` while the program is inside a CUDA
    call, `own` while the watcher held it up, and otherwise whatever the thread that gives the GPU its next work was in: a call that waited (`network`,
    `storage`, `waiting`, `sync`), or none, which is `overhead`: it was running code. Idle time belongs to the next thing the GPU was given."""
    begin, end = begin or seen["begin"], end or seen["end"]          # without CUDA, `seen` is read("") with the main process's pid
    known = {}

    def where(corr, kernel=""):
        if corr not in known:
            p, n = seen["python"].get(corr), seen["native"].get(corr)
            known[corr] = p or (line_of(n, kernel) if n else None)
        return known[corr]
    family = {p["pid"]: p for p in processes}
    home = family.get(seen["pid"])
    threads = {c[2]: c[3] for c in seen["calls"]}
    edges = []
    for kind, rows in (("kernel", seen["kernels"]), ("copy", seen["copies"]), ("call", seen["calls"]), ("own", seen["own"])):
        for i, r in enumerate(rows):
            edges += [(r[0], 1, kind, i), (r[1], -1, kind, i)]
    if seen["begin"]:
        edges.append((seen["begin"], 0, "begin", 0))
    edges.sort(key=lambda e: (e[0], e[1]))
    live = {"kernel": set(), "copy": set(), "call": set(), "own": set()}
    total, ops, inside, few = defaultdict(float), {}, defaultdict(float), 0.0
    now, idle = begin, []

    def op(kind, i):
        if kind == "kernel":
            _, _, corr, grid, block, name = seen["kernels"][i]
            key = ("kernel", name, grid, block, where(corr, name))
        else:
            _, _, corr, name, _ = seen["copies"][i]
            key = ("copy", name, "", "", where(corr))
        return ops.setdefault(key, {"seconds": 0.0, "count": 0, "bytes": 0, "idle": defaultdict(float)})
    blocked = defaultdict(lambda: defaultdict(float))         # (call's kind, name, with, line) -> cause -> seconds it held everything up
    tail, startup = defaultdict(float), defaultdict(float)

    def settle(corr, into):
        """Charge the idle time that has gathered to what it was, and to the work that ended it."""
        thread = threads.get(corr, seen["pid"])
        for lo, hi, state in idle:
            if state == "launch" or not home:
                parts = [(lo, hi, state if state == "launch" else "overhead", None)]
            else:
                # before the process that uses the GPU began, the one that started the program is the one to look at
                root = home if lo >= home["start"] else min(family.values(), key=lambda p: p["start"])
                me = thread if root is home and thread in root["threads"] else root["pid"]
                parts, at = [], lo
                for a, b, call in during(root["threads"].get(me, []), lo, hi):
                    if a > at:
                        parts.append((at, a, "overhead", None))
                    parts += follow(a, b, call, me, root, family.values()) if call[2] in "lp" else [(a, b, CAUSE[call[2]], call)]
                    at = b
                if hi > at:
                    parts.append((at, hi, "overhead", None))
            for a, b, cause, call in parts:
                dt = (b - a) * 1e-9
                total[cause] += dt
                if seen["begin"] and b <= seen["begin"]:
                    startup[cause] += dt
                if call:
                    blocked[call[2], call[3], call[6], call[7]][cause] += dt
                if not (call and call[7]) and not (seen["begin"] and b <= seen["begin"]):       # one with a line of its own is charged there
                    into[cause] += dt
        idle.clear()
    for t, way, kind, i in edges + [(end, 0, "end", 0)]:
        lo, hi = max(now, begin), min(t, end)
        if hi > lo:
            dt = (hi - lo) * 1e-9
            if live["kernel"]:
                n = 0
                for j in live["kernel"]:
                    op("kernel", j)["seconds"] += dt / len(live["kernel"])
                    n += blocks(seen["kernels"][j][3])
                # NCCL's own kernels move data between GPUs: they are not the program's work
                total["collective" if all("nccl" in seen["kernels"][j][5].lower() for j in live["kernel"]) else "kernel"] += dt
                few += dt * max(0.0, 1 - n / sms)
            elif live["copy"]:
                total["copy"] += dt
                for j in live["copy"]:
                    op("copy", j)["seconds"] += dt / len(live["copy"])
            elif live["own"]:
                total["own"] += dt
            else:
                state = "launch" if live["call"] else "host"
                if idle and idle[-1][1] == lo != seen["begin"] and idle[-1][2] == state:
                    idle[-1] = (idle[-1][0], hi, state)
                else:
                    idle.append((lo, hi, state))
                for j in live["call"]:
                    inside[seen["calls"][j][4]] += dt / len(live["call"])
        now = max(now, t)
        if way == 1:
            if kind in ("kernel", "copy"):
                o = op(kind, i)
                o["count"] += 1
                o["bytes"] += seen["copies"][i][4] if kind == "copy" else 0
                settle((seen["kernels"] if kind == "kernel" else seen["copies"])[i][2], o["idle"])
            live[kind].add(i)
        elif way == -1:
            live[kind].discard(i)
    settle(None, tail)
    spans = [(r[1] - r[0], kind, r[5] if kind == "kernel" else r[3], (r[0] - begin) * 1e-9, (r[1] - begin) * 1e-9)
             for kind, rows in (("kernel", seen["kernels"]), ("copy", seen["copies"])) for r in rows if r[0] >= begin and r[1] <= end]
    spans.sort(reverse=True)
    rows = [{"kind": k[0], "name": k[1], "grid": k[2], "block": k[3], "where": k[4], **v} for k, v in ops.items()]
    rows.sort(key=lambda r: -(r["seconds"] + sum(r["idle"].values())))
    first = min((r[0] for r in seen["kernels"] + seen["copies"]), default=None)
    return {"seconds": (end - begin) * 1e-9, "states": dict(total), "few": few, "tail": tail, "startup": startup, "ops": rows[:MOST], "dropped_ops": max(0, len(rows) - MOST),
            "kernels": len(seen["kernels"]), "copies": len(seen["copies"]), "driver_calls": len(seen["calls"]), "looked_up": len(seen["own"]),
            "before_cuda": (seen["begin"] - begin) * 1e-9 if seen["begin"] else None, "before_first": None if first is None else (first - begin) * 1e-9,
            "calls": dict(sorted(inside.items(), key=lambda kv: -kv[1])[:8]), "notes": seen["notes"], "spans": [s[1:] for s in spans[:MOST]],
            "waits": operations(processes, blocked, begin, end), "short": short(processes)}


def short(processes) -> list:
    """The calls too short to note one by one, by name, over all processes: [name, count, seconds]. Which of them held the program up isn't known."""
    by = defaultdict(lambda: [0, 0])
    for p in processes:
        for name, (n, ns) in p["short"].items():
            by[name][0] += n
            by[name][1] += ns
    return sorted(([k, n, ns * 1e-9] for k, (n, ns) in by.items()), key=lambda r: -r[2])


def operations(processes, blocked, begin, end) -> list:
    """Every kind of call that waited, over all threads and processes, with the seconds for which it alone held the program up."""
    by = defaultdict(lambda: {"count": 0, "failed": 0, "bytes": 0, "times": []})
    for p in processes:
        for rows in p["threads"].values():
            for a, b, kind, name, size, failed, other, line in rows:
                if b > begin and a < end:
                    o = by[kind, name, other, line]
                    o["count"] += 1
                    o["failed"] += failed
                    o["bytes"] += size
                    o["times"].append((b - a) * 1e-9)
    out = []
    for key, o in by.items():
        times = sorted(o.pop("times"))
        n, held = len(times), blocked.get(key, {})
        out.append({"kind": key[0], "name": key[1], "with": key[2] or None, "where": key[3], **o, "blocking": sum(held.values()), "cause": max(held, key=held.get) if held else CAUSE[key[0]], "seconds": {
            "total": sum(times), "median": times[n // 2], "p99": times[min(n - 1, int(n * 0.99))] if n >= 100 else None, "longest": times[-1]}})
    out.sort(key=lambda o: (-o["blocking"], -o["seconds"]["total"]))
    return ([o for o in out if o["blocking"] > 0] + [o for o in out if o["blocking"] <= 0 and o["kind"] in "ns"])[:60]
