"""Runs a program over a range of one setting (threads, input size, or any other), and says what stops it from scaling, how fast its cost grows, and what
the curve runs into where it bends. See docs/PERF_CAUSAL.md.

Each value is run several times with nothing added, in a mixed order, and once more with a library that looks. Time and counts come from the plain runs;
where the time went, from the watched one. For counts of instructions noise is small, so growth can be told even on a busy Mac.
"""
from __future__ import annotations

import math
import os
import random
import re
import shutil
import statistics
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from . import causal, explain
from . import records as R
from .causal import Failed, spread
from .names import Names

REPEATS = 5
LOOKS, ENOUGH = 10, 1.0                         # a short run is watched up to so many times, until so many seconds of processor time were seen
MOST = 24                                       # values of the setting
KINDS = ("threads", "size", "setting")
FEW = 5                                         # samples: with fewer, what a function costs isn't known
STEEP = 1.5                                     # a function that grows at least like this power is called out
F90 = {1: 39.86, 2: 8.53, 3: 5.54, 4: 4.54, 5: 4.06, 6: 3.78, 7: 3.59, 8: 3.46, 10: 3.29, 15: 3.07, 20: 2.97}      # F distribution, 90%, one parameter


# --- the values, and the command for each ---

def values_of(text) -> list[int]:
    """1,2,4 or 100..800:50 (steps of 50) or 1..64 (doubling), as `ask` takes them. K and M are 1024 and 1024 * 1024."""
    def number(x):
        m = re.fullmatch(r"(\d+)([kKmM]?)", x.strip())
        if not m:
            raise Failed(f"{x.strip() or 'Nothing'} should be a whole number, such as 4096 or 64K.")
        return int(m[1]) * {"": 1, "k": 1024, "m": 1 << 20}[m[2].lower()]
    out = []
    for part in text.split(","):
        m = re.fullmatch(r"\s*(\S+?)\.\.(\S+?)(?::(\S+))?\s*", part)
        if not m:
            out.append(number(part))
            continue
        a, b, step = number(m[1]), number(m[2]), number(m[3]) if m[3] else 0
        if a < 1 or b < a:
            raise Failed(f"{part.strip()} should go from 1 or more up to something larger.")
        while a < b:
            out.append(a)
            a = a + step if step else a * 2
            if len(out) > MOST:
                break
        out.append(b)
    out = sorted(set(out))
    if not 2 <= len(out) <= MOST:
        raise Failed(f"Give 2 to {MOST} different values; this makes {len(out) if len(out) <= MOST else 'more'}. Take larger steps: 1000..64000 doubles each time.")
    return out


def filled(command, env, name, v) -> tuple[list, dict]:
    """The command and the variables for one value: {n}, or {name}, stands for it."""
    def put(s):
        return s.replace("{n}", str(v)).replace("{" + name + "}", str(v))
    if not any(put(x) != x for x in (*command, *env.values())):
        raise Failed(f"Nothing in the command changes with {name}. Write {{n}} where the value belongs, such as ./prog {{n}}, or give --env OMP_NUM_THREADS={{n}}.")
    return [put(x) for x in command], {k: put(x) for k, x in env.items()}


# --- running ---

def counted(tools, command, tmp, env) -> dict:
    c = explain.plain(tools[0], command, tmp, {**os.environ, **env})
    if c["status"]:
        raise Failed(f"{' '.join(command)[:80]} ended with code {c['status']}. Its own messages are above.")
    if "cpu_user" not in c:
        raise Failed("macOS gave no counts for this program.")
    fast = (c["p_user"] + c["p_system"]) * R.TICK
    return {"seconds": c["seconds"], "cpu": (c["cpu_user"] + c["cpu_system"]) * R.TICK, "kernel": c["cpu_system"] * R.TICK, "fast": fast, "ready": R.in_line(c["runnable"], c["cpu_user"], c["cpu_system"]) * R.TICK,      # macOS counts a running thread as ready too
             "instructions": c["instructions"],
            "fast_instructions": c.get("p_instructions", 0), "cycles": c["cycles"], "bytes": c.get("peak_bytes", 0), "faults": c["minor_faults"] + c["major_faults"]}


def middle(rows) -> dict:
    return {k: statistics.median(r[k] for r in rows) for k in rows[0]}


def functions_of(tools, command, tmp, env) -> dict:
    """Processor time of one run by the innermost function of the person's own code, in any language `why` can name: {(file, function): (seconds, line, looks)}.
    From the watching library, over every process the program starts. `looks` is how many samples it rests on, over as many runs as a short program needs."""
    time, seen, lines, runs = Counter(), Counter(), defaultdict(Counter), 0
    while runs < LOOKS and sum(time.values()) < ENOUGH:
        for k, line, used in looks_of(tools, command, tmp, env):
            time[k] += used
            seen[k] += used > 0
            lines[k][line] += used
        runs += 1
    return {k: (t / runs, lines[k].most_common(1)[0][0], seen[k]) for k, t in time.items()}


def looks_of(tools, command, tmp, env):
    """Every sample of one watched run: (function, line, processor time since the sample before)."""
    _, watch = explain.build()
    logs = Path(tmp) / "logs"
    logs.mkdir()
    try:
        explain.plain(tools[0], command, tmp, {**explain.watching(logs), **env, "PERF_WHOLE_ADD": str(watch)})
        processes = R.folder(logs)
        names = {p: Names(p) for p in processes}
        for p in processes:
            for s in p.stacks.values():
                names[p].add(s)
        Names.resolve(names.values())
        out = []
        for p in processes:
            for tid in p.threads():
                rows = p.samples.get(tid, ())
                for a, b in zip(rows, rows[1:]):
                    used = b.user + b.system - a.user - a.system
                    who = names[p].line(p.stacks.get(b.stack, ((), ())))
                    out.append(((who[0], who[2]), who[1], max(0.0, used)) if who else (None, None, max(0.0, used)))
        return out
    finally:
        shutil.rmtree(logs, ignore_errors=True)


# --- laws. Pure functions of numbers ---

def least(columns, y) -> tuple[list[float], float]:
    """The best mix of one or two columns, none of them negative: (factors, sum of squared errors)."""
    def score(f):
        return sum((sum(a * c[i] for a, c in zip(f, columns)) - y[i]) ** 2 for i in range(len(y)))
    tries = [[0.0] * len(columns)]
    for j, c in enumerate(columns):
        cc = sum(x * x for x in c)
        f = [0.0] * len(columns)
        f[j] = max(0.0, sum(x * z for x, z in zip(c, y)) / cc) if cc else 0.0
        tries.append(f)
    if len(columns) == 2:
        (a, b) = columns
        aa, ab, bb, ay, by = (sum(p * q for p, q in zip(*z)) for z in ((a, a), (a, b), (b, b), (a, y), (b, y)))
        det = aa * bb - ab * ab
        if det > 1e-12 * aa * bb:
            f = [(ay * bb - by * ab) / det, (by * aa - ay * ab) / det]
            if min(f) >= 0:
                tries.append(f)
    best = min(tries, key=score)
    return best, score(best)


def fit_power(sizes, costs, errors=None) -> dict | None:
    """cost = fixed + b * n^power, by relative error: {power, low, high, fixed, factor}. The range holds every power that fits not clearly worse than the
    best one (F, 90%). It needs four sizes: three numbers are fitted. `errors` are the costs' own relative errors where they are known, as for samples: a
    cost that rests on few of them then counts for less, and the range is no narrower than those errors allow (chi squared, 90%)."""
    pairs = [(n, c) for n, c in zip(sizes, costs) if c > 0]
    sure = [e for c, e in zip(costs, errors) if c > 0] if errors else [1.0] * len(pairs)
    if len(pairs) < 4 or pairs[-1][0] < 4 * pairs[0][0]:
        return None
    free, top = len(pairs) - 3, pairs[-1][0]
    if max(c for _, c in pairs) < 1.1 * min(c for _, c in pairs):       # it doesn't grow, and any power with a factor near 0 would fit
        return {"power": 0.0, "low": 0.0, "high": 0.0, "fixed": statistics.fmean(c for _, c in pairs), "factor": 0.0, "at": top}
    rows = []
    for i in range(0, 401):
        p = i / 100
        f, bad = least([[1 / c / e for (_, c), e in zip(pairs, sure)], [(n / top) ** p / c / e for (n, c), e in zip(pairs, sure)]], [1 / e for e in sure])
        rows.append((bad, p, f))
    bad, p, f = min(rows, key=lambda r: r[0])
    allowed = max(bad, 1e-9) * (1 + next(v for k, v in sorted(F90.items(), reverse=True) if k <= free) / free) if not errors else bad + 2.71 * max(1.0, bad / free)
    fits = [r[1] for r in rows if r[0] <= allowed]
    return {"power": p, "low": min(fits), "high": max(fits), "fixed": f[0], "factor": f[1], "at": top}


def at(fit, n) -> float:
    return fit["fixed"] + fit["factor"] * (n / fit["at"]) ** fit["power"]


def words_of(fit) -> str:
    """A power as a person would say it. A power can't tell n from n log n."""
    if fit is None:
        return "not known"
    if fit["high"] - fit["low"] > 1:
        return f"somewhere from n^{fit['low']:.1f} to n^{fit['high']:.1f}"
    p = fit["power"]
    return "not with n" if p < 0.15 else "like n, or n log n" if 0.9 <= p <= 1.2 else "like n squared" if 1.85 <= p <= 2.15 else "like n cubed" if 2.85 <= p <= 3.15 else f"like n^{p:.1f}, often a mix of parts that grow differently" if 1.2 < p < 1.85 else f"like n^{p:.1f}"


def fit_usl(ns, seconds) -> dict | None:
    """The Universal Scalability Law: speedup(n) = n / (1 + serial (n - 1) + crosstalk n (n - 1)). With no crosstalk it is Amdahl's. Needs four points and
    one thread among them."""
    if len(ns) < 4 or ns[0] != 1:
        return None
    y = [n * t / seconds[0] - 1 for n, t in zip(ns, seconds)]
    (s, k), bad = least([[n - 1 for n in ns], [n * (n - 1) for n in ns]], y)
    s = min(s, 1.0)
    return {"law": "usl", "serial": s, "crosstalk": k, "best_n": math.sqrt((1 - s) / k) if k > 1e-6 and s < 1 else None, "off": math.sqrt(bad / len(ns)), "points": len(ns), "source": "modelled"}


def bend(ns, costs) -> dict | None:
    """Where a curve changes its slope, on logarithmic axes: {after, before, slope, then}. Two straight pieces must fit clearly better than one (F, 90%) and
    differ by 0.15 in slope. It needs six values."""
    if len(ns) < 6 or min(costs) <= 0:
        return None
    x, y = [math.log(n) for n in ns], [math.log(c) for c in costs]

    def solve(columns):
        m = [[sum(p * q for p, q in zip(a, b)) for b in columns] + [sum(p * q for p, q in zip(a, y))] for a in columns]
        for i in range(len(m)):
            j = max(range(i, len(m)), key=lambda r: abs(m[r][i]))
            m[i], m[j] = m[j], m[i]
            if abs(m[i][i]) < 1e-12:
                return None
            for r in range(len(m)):
                if r != i:
                    f = m[r][i] / m[i][i]
                    m[r] = [u - f * v for u, v in zip(m[r], m[i])]
        f = [m[i][-1] / m[i][i] for i in range(len(m))]
        return f, sum((sum(a * c[i] for a, c in zip(f, columns)) - y[i]) ** 2 for i in range(len(y)))
    one = [1.0] * len(x)
    straight = solve([one, x])[1]
    best = None
    for a, b in zip(range(1, len(x) - 2), range(2, len(x) - 1)):
        for part in (0.0, 0.25, 0.5, 0.75, 1.0):
            k = x[a] + part * (x[b] - x[a])
            got = solve([one, x, [max(0.0, v - k) for v in x]])
            if got and (best is None or got[1] < best[0]):
                best = (got[1], a if part < 1 else b, k, got[0])
    if not best:
        return None
    bad, i, k, f = best
    free = len(x) - 4
    if abs(f[2]) < 0.15 or (straight - bad) / 2 < max(bad, 1e-6 * len(x)) / free * next(v for q, v in sorted(F90.items(), reverse=True) if q <= free):
        return None
    return {"after": ns[i], "before": ns[i + 1], "near": math.exp(k), "slope": f[1], "then": f[1] + f[2]}


# --- threads: what was lost ---

def lost(n, one, c, seen, start) -> list[dict]:
    """n threads for T seconds is n * T thread-seconds. This many of them did the one-thread work; here is where the rest went. The parts and the useful
    one add up to 1: what the plain runs and the watched run don't agree on is `unexplained`."""
    whole = n * c["seconds"]
    look_whole = n * seen["elapsed"] or 1
    idle = Counter()
    for r, t in seen["running"].items():
        if r < n:
            idle["outside" if r == 0 else "serial" if r == 1 else "waiting"] += (n - r) * t
    locked = min(seen["waits"][causal.LOCK], sum(idle.values()))
    for k in ("waiting", "serial"):                         # a thread in line for a lock is idle for that reason, whoever else runs
        take = min(locked, idle[k])
        idle[k] -= take
        idle["lock"] += take
        locked -= take
    idle = {k: v / look_whole for k, v in idle.items()}
    begun = min(idle.get("serial", 0.0), (n - 1) * start / whole) if whole else 0.0
    idle["serial"] = idle.get("serial", 0.0) - begun

    more = c["instructions"] / one["instructions"] - 1 if one["instructions"] else 0.0
    slow, fast = c["cpu"] - c["fast"], c["fast"]
    rate = (c["instructions"] - c["fast_instructions"]) / slow if slow > 1e-6 else 0.0
    best = c["fast_instructions"] / fast if fast > 1e-6 else 0.0
    slow_cores = slow * (1 - min(1.0, rate / best)) if best and c["fast_instructions"] else 0.0
    if one["fast"] < 0.5 * one["cpu"]:                      # the one-thread run wasn't on the fast cores either, so there is nothing to hold it against
        slow_cores = 0.0
    extra = one["cpu"] * more
    rest = c["cpu"] - one["cpu"] - extra - slow_cores
    parts = [("lock", idle.get("lock", 0.0), "sampled", "threads stood in line for a lock"),
             ("serial", idle["serial"], "sampled", "only one thread had something to do"),
             ("waiting", idle.get("waiting", 0.0), "sampled", "some threads had nothing to do while others worked: uneven shares, or waiting for each other"),
             ("outside", idle.get("outside", 0.0), "sampled", "no thread ran: a clock, a disk or another program"),
             ("launch", begun, "measured", "starting the program, which more threads don't shorten"),
             ("extra_work", extra / whole, "measured", f"{more:+.0%} instructions against one thread: spinning, copying or dividing the work"),
             ("slow_cores", slow_cores / whole, "measured", f"{slow / c['cpu']:.0%} of the processor time was on the efficient cores" if c["cpu"] else ""),
             ("slower_work", rest / whole, "measured", "each instruction took longer than with one thread: memory shared by all cores, lines that cores take from each other, or a lower clock"),
             ("no_core", c["ready"] / whole, "measured", "ready to run, and no core was free")]
    out = [{"id": i, "share": s, "source": how, "evidence": why} for i, s, how, why in parts if abs(s) >= 0.005]
    useful = one["cpu"] / whole
    return [{"id": "useful", "share": useful, "source": "measured", "evidence": "the work one thread did alone"}, *sorted(out, key=lambda p: -p["share"]),
            {"id": "unexplained", "share": 1 - useful - sum(p["share"] for p in out), "source": None, "evidence": "the watched run and the plain ones don't agree on this much"}]


def names_for(part, seen) -> dict | None:
    """The line behind a loss, where there is one: the one that ran alone, or the one where threads stood in line."""
    rows = {"serial": seen["alone"], "lock": seen["locks"]}.get(part)
    top = next(((k, t) for k, t in (rows or Counter()).most_common() if k), None)
    return top and {"file": top[0][0], "line": top[0][1], "function": top[0][2], "seconds": top[1]}


# --- what the hardware has ---

def sysctl(name) -> int:
    got = subprocess.run(["/usr/sbin/sysctl", "-n", name], capture_output=True, text=True).stdout.strip()
    return int(got) if got.isdigit() else 0


def machine() -> dict:
    """As macOS reports it."""
    return {"fast": sysctl("hw.perflevel0.physicalcpu") or os.cpu_count(), "slow": sysctl("hw.perflevel1.physicalcpu"), "l1": sysctl("hw.perflevel0.l1dcachesize"), "l2": sysctl("hw.perflevel0.l2cachesize")}


def why_bent(kind, points, where, has, each) -> dict:
    """What changed across a bend, from the counts on both sides, and the cache it fits. A cache is named only when the memory in use passes its size there."""
    i = next(k for k, p in enumerate(points) if p["n"] == where["after"])
    a, b = points[max(0, i - 1)]["counts"], points[min(len(points) - 1, i + 2)]["counts"]
    na, nb = points[max(0, i - 1)]["n"], points[min(len(points) - 1, i + 2)]["n"]
    per = (nb / na) if kind == "size" else 1.0

    def grew(key):
        return b[key] / a[key] / per if a[key] else 1.0
    cpi = (b["cycles"] / b["instructions"]) / (a["cycles"] / a["instructions"]) if a["instructions"] and b["instructions"] and a["cycles"] else 1.0
    said = {"work": (grew("instructions"), "the instructions"), "memory": (cpi, "the cycles for each instruction"), "kernel": (1 + (b["kernel"] / per - a["kernel"]) / a["seconds"], "the time in the operating system"),
            "waiting": ((b["seconds"] / max(b["cpu"], 1e-9)) / (a["seconds"] / max(a["cpu"], 1e-9)), "the time for each second of processor time")}
    up = where["then"] > where["slope"]
    name = max(said, key=lambda k: said[k][0]) if up else min(said, key=lambda k: said[k][0])
    ratio, what = said[name]
    out = {"id": name, "evidence": f"from {na:,} to {nb:,}, {what} went to {ratio:.2f} times" + (" for each item" if kind == "size" and name in ("work", "kernel") else ""), "source": "measured", "limit": None}
    if name == "memory":
        lo, hi = (na * each, nb * each) if each else (a["bytes"], b["bytes"])
        passed = [(n, s) for n, s in (("the first cache", has["l1"]), ("the second cache", has["l2"])) if s and lo < s <= hi]
        if passed:
            out["limit"] = {"name": passed[-1][0], "bytes": passed[-1][1], "source": "macOS"}
            out["evidence"] += f"; the memory {'it works on' if each else 'the program holds'} passed {passed[-1][0]}'s {size(passed[-1][1])} there"
        else:
            out["evidence"] += "; no cache size lies in between, so which one isn't known" + ("" if each else ". --bytes says how much memory one unit of the setting works on")
    return out


def size(b) -> str:
    return f"{b / (1 << 20):.3g} MB" if b >= 1 << 20 else f"{b / 1024:.3g} KB"


# --- everything together ---

def sweep(command, kind="setting", name="n", values=(), env=None, repeats=REPEATS, each=0, say=lambda *_: None) -> dict:
    """Run the command over the values and say what the curve shows. `each` is how many bytes one unit of the setting works on, when the person knows."""
    env, tools, load, has, cores = dict(env or {}), causal.build(), os.getloadavg()[0], machine(), os.cpu_count()
    values = sorted(set(values))
    ready = {v: filled(command, env, name, v) for v in values}
    rows, dice, done = defaultdict(list), random.Random(7), 0
    with tempfile.TemporaryDirectory(prefix="perf-scaling-") as tmp:
        start = explain.trivial(*explain.build(), tmp)[0]
        for _ in range(repeats):
            order = values[:]
            dice.shuffle(order)
            for v in order:
                say(done, repeats * len(values) + len(values), "runs")
                rows[v].append(counted(tools, ready[v][0], tmp, ready[v][1]))
                done += 1
        looks, functions = {}, {}
        for v in values if kind != "setting" else ():
            say(done, repeats * len(values) + len(values), "runs")
            done += 1
            if kind == "threads":
                was = {k: os.environ.get(k) for k in ready[v][1]}
                os.environ.update(ready[v][1])
                try:
                    looks[v] = causal.look(causal.run(tools, ready[v][0], tmp, "look", mode=causal.OBSERVE)[1])
                finally:
                    for k, x in was.items():
                        os.environ.pop(k) if x is None else os.environ.__setitem__(k, x)
            else:
                functions[v] = functions_of(tools, ready[v][0], tmp, ready[v][1])
    after = os.getloadavg()[0]
    points = []
    for v in values:
        m = middle(rows[v])
        points.append({"n": v, "seconds": {**spread([r["seconds"] for r in rows[v]]), "source": "measured"}, "counts": m})
    out = {"over": kind, "name": name, "work": "fixed" if kind != "size" else "per_n", "points": points, "fit": None, "bend": None, "stops": [], "grows": [], "machine": has, "cores": cores, "runs": done,
           "load": {"before": load, "after": after}, "reliable": max(load, after) <= cores, "source": "measured"}
    return {"threads": of_threads, "size": of_size, "setting": of_setting}[kind](out, looks or functions, start, each)


def common(out) -> list[str]:
    said = []
    if not out["reliable"]:
        said.append(f"The Mac was busy: a load of {max(out['load'].values()):.0f} on {out['cores']} cores. Times are unsure; counts of instructions aren't. Run it again when it is calm.")
    if out["points"][0]["seconds"]["value"] < 0.02:
        said.append("The shortest runs take less than 20 ms, and much of that is starting the program.")
    return said


def of_threads(out, looks, start, _) -> dict:
    points, has = out["points"], out["machine"]
    first = points[0]
    one = first["counts"]
    for p in points:
        a, b, n = first["seconds"], p["seconds"], p["n"]
        p["speedup"] = {"value": a["value"] / b["value"], "low": a["low"] / b["high"] if a["low"] and b["high"] else None, "high": a["high"] / b["low"] if a["high"] and b["low"] and b["low"] > 0 else None}
        p["efficiency"] = p["speedup"]["value"] * first["n"] / n
        p["lost"] = lost(n, one, p["counts"], looks[n], start) if first["n"] == 1 else []
        for x in p["lost"]:
            x["where"] = names_for(x["id"], looks[n])
        p["most"] = looks[n]["most"]
    even = [p for p in points if p["n"] <= has["fast"]] if has["slow"] else points
    out["fit"] = fit_usl([p["n"] for p in even], [p["seconds"]["value"] for p in even])
    best = min(points, key=lambda p: p["seconds"]["value"])
    same = [p for p in points if p["seconds"]["low"] is not None and best["seconds"]["high"] is not None and p["seconds"]["low"] <= best["seconds"]["high"]]
    out["best"] = {"n": best["n"], "enough": min([p["n"] for p in same] or [best["n"]])}
    last = points[-1]
    out["stops"] = [x for x in last["lost"] if x["id"] not in ("useful", "unexplained") and x["share"] >= 0.03]
    s = last["speedup"]["value"]
    out["answer"] = f"With {last['n']} threads it runs {s:.2f} times as fast as with {first['n']}, {last['efficiency']:.0%} of what {last['n'] / first['n']:.3g} times the threads could give."
    if out["stops"]:
        x = out["stops"][0]
        at_ = f" at {Path(x['where']['file']).name}:{x['where']['line']} ({x['where']['function']})" if x["where"] else ""
        out["answer"] += f" What costs most is {SAY[x['id']]}{at_}: {x['share']:.0%} of the threads' time."
    if out["best"]["enough"] < last["n"]:
        out["answer"] += f" {out['best']['enough']} threads are as fast as it gets."
    said = common(out)
    if has["slow"] and last["n"] > has["fast"]:
        said.append(f"This Mac has {has['fast']} fast and {has['slow']} efficient cores, and a program can't be tied to either. Beyond {has['fast']} threads some run on the efficient ones, so part of the bend at {has['fast']} is the "
                    "Mac's and not the program's. The law is fitted only up to there.")
    if last["most"] < last["n"]:
        said.append(f"No more than {last['most']} threads were seen running at once with {last['n']} asked for. Does the command pass the number on?")
    if first["n"] != 1:
        said.append("Without a run with one thread, where the time went can't be told. Begin at 1.")
    said.append("`slower_work` can't tell memory that is too slow for all cores from lines that cores take from each other: `python3 explorer.py memory FILE:FUNCTION` shows lines two threads both write.")
    out["caveats"] = said
    return out


SAY = {"lock": "waiting in line for a lock", "serial": "a part that only one thread does", "waiting": "threads with nothing to do while others work", "outside": "waiting for a clock, a disk or another program", "launch": "starting the program",
       "extra_work": "more instructions than one thread needs", "slow_cores": "the efficient cores", "slower_work": "slower instructions: memory or cache lines shared between cores", "no_core": "waiting for a free core"}


def of_size(out, functions, start, each) -> dict:
    points, ns = out["points"], [p["n"] for p in out["points"]]
    laws = {}
    for k, take in (("instructions", lambda p: p["counts"]["instructions"]), ("seconds", lambda p: max(1e-9, p["counts"]["seconds"] - start)), ("bytes", lambda p: p["counts"]["bytes"])):
        laws[k] = fit_power(ns, [take(p) for p in points])
    out["fit"] = {"law": "power", **laws, "source": "modelled"}
    total = {n: sum(f[0] for f in functions[n].values()) or 1 for n in ns}
    top = ns[-1]
    for k, (t, line, _) in functions[top].items():
        if not k:
            continue
        mine = [functions[n].get(k, (0.0, 0, 0)) for n in ns]
        costs = [t_ if looks >= FEW else 0.0 for t_, _, looks in mine]
        fit = fit_power(ns, costs, [math.sqrt(1 / max(1, looks) + 0.03 ** 2) for *_, looks in mine])       # samples scatter by the root of their number; 3% is what one run differs from another
        share = t / total[top]
        if share < 0.03 and not (fit and fit["low"] > STEEP):
            continue
        out["grows"].append({"file": k[0], "function": k[1], "line": line, "seconds": costs, "share": share, "fit": fit, "words": words_of(fit), "steep": bool(fit and fit["low"] >= STEEP), "source": "sampled",
                             "ten_times": at(fit, top * 10) if fit else None})
    out["grows"].sort(key=lambda g: (-(g["fit"]["power"] if g["fit"] else -1), -g["share"]))
    out["bend"] = bend(ns, [p["counts"]["seconds"] / p["n"] for p in points])
    if out["bend"]:
        out["bend"]["why"] = why_bent("size", points, out["bend"], out["machine"], each)
    main = laws["instructions"] or laws["seconds"]
    out["answer"] = (f"Its work grows {words_of(main)}: {ns[-1] / ns[0]:.3g} times the input takes {points[-1]['counts']['instructions'] / max(1, points[0]['counts']['instructions']):.3g} times the instructions and "
                     f"{points[-1]['counts']['seconds'] / points[0]['counts']['seconds']:.3g} times the time." if main else "Four sizes or more, the largest at least four times the smallest, are needed to say how it grows.")
    steep = next((g for g in out["grows"] if g["steep"]), None)
    if steep:
        out["answer"] += f" {steep['function']} at {Path(steep['file']).name}:{steep['line']} grows {steep['words']} and is {steep['share']:.0%} of the time at {top:,}."
    said = common(out)
    if any(g["fit"] is None for g in out["grows"]):
        said.append(f"Functions seen {FEW} times or more at fewer than four of the sizes have no law. Larger sizes help.")
    said.append("The laws hold for the sizes that were run. What a function takes at ten times the largest is modelled from its law, not measured.")
    said.append("Memory is the most the program held at once, its libraries included.")
    out["caveats"] = said
    return out


def of_setting(out, functions, start, each) -> dict:
    points, ns = out["points"], [p["n"] for p in out["points"]]
    best = min(points, key=lambda p: p["seconds"]["value"])
    same = [p["n"] for p in points if p["seconds"]["low"] is not None and p["seconds"]["low"] <= best["seconds"]["high"]] or [best["n"]]
    out["best"] = {"n": best["n"], "same": same}
    worst = max(points, key=lambda p: p["seconds"]["value"])
    sure = worst["seconds"]["low"] is not None and worst["seconds"]["low"] > best["seconds"]["high"]
    out["bend"] = bend(ns, [p["counts"]["seconds"] for p in points]) if sure else None
    if out["bend"]:
        out["bend"]["why"] = why_bent("setting", points, out["bend"], out["machine"], each)
    out["answer"] = (f"{out['name']} makes no difference that stands out from the noise." if not sure else
                     f"It is fastest with {out['name']} = {best['n']:,}: {best['seconds']['value']:.3g} s, against {worst['seconds']['value']:.3g} s with {worst['n']:,}." +
                     (f" {', '.join(f'{x:,}' for x in same if x != best['n'])} can't be told from it." if len(same) > 1 else ""))
    if out["bend"]:
        b = out["bend"]
        out["answer"] += f" The curve bends between {b['after']:,} and {b['before']:,}" + (f", where it passes {b['why']['limit']['name']}." if b["why"]["limit"] else ".")
    out["caveats"] = common(out) + (["A bend needs six values or more to be found."] if len(ns) < 6 else [])
    return out
