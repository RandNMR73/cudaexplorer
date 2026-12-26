"""What a run says to a person: operations, every kind of overhead one by one, what to try, and the sentence at the top."""
from __future__ import annotations

import ctypes
import shlex
import statistics
from collections import Counter, defaultdict
from pathlib import Path

import energy as E
from record import CAUSES, NO_CORE, OURS, most

from . import less
from . import records as R

FAULTS = {"Zero Fill": "first touch of fresh memory", "Copy On Write": "a shared page copied", "Page Cache Hit": "a page already in memory",
          "Decompress Memory": "a page unpacked"}
FROM_DISK = {"File Backed Page In"}
FUNCTIONS = Path(__file__).resolve().parent.parent / "backends" / "cpu" / "backend.py"      # explains single functions, once it is here
TRY = {
    "waiting for the answer": "Ask for several things at once, or for all of them in one request, instead of one after the other. If it is one slow answer, look at the other side",
    "connecting": "Keep the connection open and use it again",
    "finding the name": "Look the name up once and keep the answer for as long as it is valid, or keep the connection open",
    "sending": "Send less, or send it while other work goes on",
    "waiting for somebody to connect": "Nothing here is slow: it waited for a caller",
    "a forced write to the disk": "Force once for a group of writes, such as one transaction for many rows, instead of after each, if a crash may lose the last group",
    "reading a file": "Read in larger pieces, or start the read before the data is needed",
    "writing a file": "Write in larger pieces, or from another thread",
    "opening and looking up files": "Open each file once and keep it, and look for fewer files",
    "a timer: sleep": "Wait for the thing itself (a signal, a file descriptor, a join) instead of a fixed time",
    "a timer: nothing came before the time was up": "Wait for the thing itself, or for a shorter time",
    "another program": "Start it earlier and do other work meanwhile, or do its work in this program",
    "another process, through a pipe": "Start that work earlier, or do other work meanwhile",
    "ready, but no core was free": "Run fewer threads than there are cores: it wants more of them than this Mac has",
    "wake-up delay": "Hand over larger pieces of work, so that threads wait for each other less often",
    "a timer that came late": "Sleep once for longer instead of often for a short time",
    "page faults": "Use memory again instead of asking for fresh memory each time; after a fork, change fewer pages",
    "starting a process": "Keep one helper running and send it work, or do the work in this program",
    "starting a thread": "Keep threads and give them work, instead of a new one for each piece",
    "loading libraries": "Load only what is used, and later",
    "importing modules": "Import large modules only where they are used: python3 -X importtime shows which",
    "the interpreter's own start and end": "Do more in one run instead of starting the interpreter often",
    "memory allocation": "Use one buffer again, or allocate in larger pieces",
    "garbage collection": "Make fewer objects that hold other objects",
    "running Python code in the interpreter": "Do less of it first: go round fewer times, or keep a result instead of working it out again. Then move what is left of the inner loop into a library written in C, such as NumPy, or into a compiled function",
    "waiting for a lock": "Hold the lock for less time",
    "waiting for the interpreter's lock": "Threads can't run Python code at the same time: use processes, or a library that lets go of the lock",
    "logging": "Log less inside the loop",
    "other work in the kernel": "Make fewer calls into the system in this line",
}


def advise(ranked, item_line, wall, item_function=None, crowded=True) -> list:
    out = []
    for t, cause, item in ranked:
        share = min(1.0, t / wall)
        if share < 0.05 or len(out) == 3:
            break
        if item == OURS or item == NO_CORE and not crowded:         # no change to the program saves either
            continue
        own = item == "the program's own code"
        line = item_line[cause, item].most_common(1)
        fewer = less.hint(*line[0][0]) if line and cause in ("overhead", "compute") else None       # doing less comes before doing it faster
        if fewer:
            said, own = fewer, False
        elif own:
            said = own_work(item_line[cause, item], (item_function or {}).get((cause, item)) or Counter())
        else:
            said = TRY.get(item.split(":")[0] if item.startswith("page faults") else item) or ("Make fewer and larger calls, for example through a buffer" if item.startswith("system call") else None)
        if not said or fewer and any(a["try"].startswith(fewer) for a in out):          # one slow line can show under two causes
            continue
        at = f" (at {Path(line[0][0][0]).name}:{line[0][0][1]})" if line else ""
        out.append({"cause": cause, "try": said + ("" if own else at), "predicted": None, "at_most": round(share, 3),
                    "why": "That is all the time it takes from start to end: arithmetic, not a prediction."})
    return out


def own_work(lines, functions) -> str:
    """Where the program's own work is: the function most of it is in, and the line."""
    total = sum(functions.values()) or sum(lines.values())
    if not total or not lines:
        return "This is the program's own work, and no line of it is known: build it with -g to see where it is"
    (file, line), t = lines.most_common(1)[0]
    (home, name), spent = functions.most_common(1)[0] if functions else ((file, ""), 0)
    here = f"Start with {name}: {min(1.0, spent / total):.0%} of the program's own work is in it, and its costliest line is" if name and home == file else "Start at"
    said = f"{here} {Path(file).name}:{line}"
    if not (name and home == file and FUNCTIONS.exists() and Path(file).suffix in (".c", ".cc", ".cpp", ".cxx")):
        return said + ". This answer doesn't say why the line is slow"
    no = not_alone(file, name)
    return said + (f". This answer doesn't say why the line is slow, and {name} can't be explained on its own: {no}" if no else
                   f". Why that line is slow: `python3 explorer.py why {shlex.quote(f'{file}:{name}')}`")


def not_alone(file, name) -> str:
    """Why `why FILE:FUNCTION` would refuse this function, or nothing when it takes it: a command that can't work isn't worth printing."""
    import backends
    import source                       # beside backends/cpu/backend.py, which has put its folder on the path
    try:
        source.subject(backends.Request(path=Path(file), function=name))
    except source.Refused as err:
        return str(err).rstrip(".")
    return ""


def largest(ranked, item_line, wall, crowded) -> tuple:
    """(cause, item, share, line) of the largest part that a change to the program could shorten: not this profiler's own, and not time in which other programs had
    the cores, unless this program itself wants more than there are. Shares are of the whole run, as in the table below the sentence."""
    for t, cause, item in ranked:
        if item != OURS and (crowded or item != NO_CORE):
            top = item_line[cause, item].most_common(1)
            return cause, item, min(1.0, t / wall), f", {most(top[0][1] / t, 'most of it')} at {Path(top[0][0][0]).name}:{top[0][0][1]}" if top and t else ""
    return None, "", 0.0, ""


START = {"a timer: sleep": "Sleeping takes", "the program's own code": "The program's own calculation takes", "running Python code in the interpreter": "Running Python code, step by step, takes",
         NO_CORE: "Waiting for a free core takes"}
KINDS = {"system": "the operating system's work", "overhead": "overhead", "launch": "starting up", "waiting": "waiting for others", "network": "the network", "storage": "files and the disk",
         "sync": "waiting for locks and signals", "compute": "calculation"}


def sentence(cause, item, share, where, ranked, wall, unexplained, by_cause) -> str:
    """The first sentence. It names the largest part, and every row of the table that is larger than it, so that the two can't disagree."""
    aside = {OURS: 0.0, NO_CORE: 0.0}
    for t, _, i in ranked:
        if i in aside and i != item:
            aside[i] += t / wall
    named = {c: t / wall - sum(aside[i] for _, k, i in ranked if k == c and i in aside and i != item) for c, t in by_cause.items() if c}
    if cause is None or unexplained > max(named.values(), default=0):
        said = f"{most(unexplained)} of the time can't be explained here ({unexplained:.0%}); the largest part that has a name is {item or 'nothing'} ({share:.0%})."
    else:
        said = f"{START.get(item) or f'{item[0].upper()}{item[1:]} takes'} {share:.0%} of the time{where}."
        top = max(named, key=named.get)
        if top != cause and named[top] > share + 0.005:
            said += f" All {KINDS.get(top, top)} together takes more, {named[top]:.0%}."
        elif item in ("the program's own code", "running Python code in the interpreter") and max(aside.values()) <= share and unexplained <= share:
            said += " No wait and no overhead costs more."
    before, after = [], ""
    if aside[NO_CORE] > max(share, 0.05):
        before.append(f"For {aside[NO_CORE]:.0%} of the time it was ready to run and other programs had the cores, so run it again when the Mac is quieter.")
    if aside[OURS] > max(share, 0.05):
        after = f" The shares are of little use: this profiler's own work was {aside[OURS]:.0%} of the run it watched, more than any part of the program. Give it more work."
    return " ".join([*before, f"Apart from that, {said[0].lower()}{said[1:]}" if before else said]) + after


def failure(name, code, said) -> str:
    """The first sentence about a program that ended with an error."""
    how = f"signal {code - 128}" if code > 128 else f"an error, code {code}"
    return f"{name} failed: it ended with {how}." + (f" The last it said: {said}{'' if said.endswith(('.', '!', '?')) else '.'}" if said else "")


def spread(times) -> dict:
    s = sorted(times)
    return {"total": sum(s), "median": statistics.median(s), "p99": s[int(len(s) * 0.99)] if len(s) >= 100 else None, "longest": s[-1]}


def operations(run, names, at, steps, wall) -> list:
    """Every kind of call that took a while anywhere in the run, on the path or not."""
    blocking, held = defaultdict(float), {}
    for s in steps:
        if s.call is not None:
            blocking[id(s.call)] += s.b - s.a
    rows = defaultdict(lambda: [[], 0.0, 0, 0])
    for p in run.all:
        looker = p.looker
        for tid, calls in p.calls.items():
            if tid == looker:
                continue
            for c in calls:
                cause, item, other, _ = run.meaning(p, c)
                line = at(p, c.stack)
                r = rows[cause, item, other, line[:2] if line else None]
                r[0].append(c.t1 - c.t0)
                r[1] += blocking.get(id(c), 0.0)
                r[2] += bool(c.errno)
                r[3] += c.bytes
    out = []
    for (cause, item, other, line), (times, block, failed, size) in rows.items():
        out.append({"name": item, "unit": None, "with": other, "cause": cause, "count": len(times), "failed": failed, "seconds": spread(times), "blocking": min(1.0, block / wall),
                    "bytes": size or None, "file": line[0] if line else None, "line": line[1] if line else None, "source": "measured"})
    small = defaultdict(lambda: [0, 0.0, 0, 0])
    for p in run.all:
        for tid, many in p.many.items():
            for m in many:
                k = p.kinds[m.kind]
                line = at(p, m.stack)
                r = small[k, line[:2] if line else None]
                r[0], r[1], r[2], r[3] = r[0] + m.n, r[1] + m.spent, r[2] + m.failed, r[3] + m.bytes
    for (k, line), (n, spent, failed, size) in small.items():
        if spent < wall * 0.002:
            continue
        memory = k in ("malloc", "free")
        out.append({"name": f"memory allocation: {k}" if memory else f"system call: {k}", "unit": None, "with": None, "cause": "overhead" if memory else "system", "count": n,
                    "failed": min(failed, n), "seconds": {"total": spent, "median": None, "p99": None, "longest": None}, "blocking": None, "bytes": size or None,
                    "file": line[0] if line else None, "line": line[1] if line else None, "source": "sampled" if memory else "measured"})
    out.sort(key=lambda o: (-(o["blocking"] or 0), -o["seconds"]["total"]))
    return out[:60]


def units(run) -> tuple:
    """Every process and thread, and what each (process, thread) is called."""
    out, work, called = [], {}, {}
    for p in run.all:
        for tid in p.threads():
            c = run.clocks[p, tid]
            work[p, tid] = (c.v[-1] - (c.v[0] if tid != p.main or p.how == 2 else 0)) if c.v else 0.0
    total = sum(work.values()) or 1
    seen = Counter()
    for p in run.all:
        seen[p.pid] += 1
        name = f"{Path(p.program).name or 'process'} {p.pid}" + (f" ({seen[p.pid]})" if seen[p.pid] > 1 else "")
        mine = [t for t in p.threads()]
        life = max((p.ended or p.last) - p.loaded, 1e-9)
        out.append({"id": name, "kind": "process", "parent": None, "busy": min(1.0, sum(work[p, t] for t in mine) / life), "share": min(1.0, sum(work[p, t] for t in mine) / total),
                    "causes": [], "source": "measured"})
        for t in sorted(mine, key=lambda t: -work[p, t])[:64]:
            waits, blocked = Counter(), 0.0
            for c in run.waits[p, t]:
                waits[run.meaning(p, c)[0]] += c.t1 - c.t0
                blocked += c.t1 - c.t0
            first = run.begins(p, t)
            span = max((p.stops.get(t) or p.ended or p.last) - first, 1e-9)
            told = run.states.split(t, first, first + span) if run.states else None
            if told:
                n = sum(told.values())
                states = {"running": (told["Running"] + told["Interrupted"]) / n, "ready": (told["Runnable"] + told["Preempted"]) / n, "source": "measured"}
            else:                               # neither on a core nor in a call that waits: it stood in line for a core
                states = {"running": min(1.0, work[p, t] / span), "source": "sampled"}
                states["ready"] = max(0.0, 1 - states["running"] - min(1.0, blocked / span))
            states["blocked"] = max(0.0, 1 - states["running"] - states["ready"])
            called[p, t] = f"{name} {'main thread' if t == p.main else f'thread {t}'}"
            out.append({"id": called[p, t], "kind": "thread", "parent": name, "busy": states["running"], "share": min(1.0, work[p, t] / total),
                        "causes": [{"id": i, "share": min(1.0, v / span)} for i, v in waits.most_common(4) if v / span >= 0.001], "source": "measured", "states": states})
        if len(out) > 300:
            break
    return out, called


def spans(steps, called, wall, start) -> list:
    """The critical path in order, the pieces of one kind on one thread joined, without those too short to see."""
    out, before = [], None
    for s in steps:
        unit, name = called.get((s.process, s.tid)), s.item or "running"
        if not unit:
            continue
        by, before = before if before != unit else None, unit
        last = out[-1] if out else None
        if last and last["unit"] == unit and last["name"] == name and s.a - start - last["end"] < wall / 2000:
            last["end"] = max(last["end"], s.b - start)
        elif s.b - s.a >= wall / 2000:
            out.append({"unit": unit, "name": name, "start": max(0.0, s.a - start), "end": s.b - start, "cause": None if s.running else s.cause, "source": s.source,
                        "by": by, "with": None if s.running or not s.other else str(getattr(s.other, "program", s.other))})
    return out[:2000]


# --- every kind of overhead ---

def heat():
    """macOS's own word for how much heat holds the chip back: 0 is not at all. None when it can't be read."""
    try:
        c = ctypes.CDLL(None)
        token, state = ctypes.c_int(), ctypes.c_uint64()
        if c.notify_register_check(b"com.apple.system.thermalpressurelevel", ctypes.byref(token)) or c.notify_get_state(token, ctypes.byref(state)):
            return None
        c.notify_cancel(token)
        return state.value
    except (OSError, AttributeError):
        return None


def row(name, seen, why="", count=None, seconds=None, blocking=None, line=None, source=None) -> dict:
    return {"name": name, "seen": seen, "count": count, "seconds": seconds, "blocking": blocking, "file": line[0] if line else None, "line": line[1] if line else None,
            "source": source, "why": why}


ALWAYS_UNSEEN = [
    ("code signing checks", "they happen in the kernel and in another process when a program or library is first loaded: part of starting a process, and not to be told apart"),
    ("time a page fault waited for the disk", "only the kernel's recording times single faults, and there is none for them in this run; page-ins are counted"),
    ("the network's trip apart from the other machine's time", "the only round trip macOS shows without admin rights counts until the other side's confirmation, which often travels "
     "with its answer: it read 111 ms on this Mac for a server that took 100 ms and no trip at all. Opening a connection is timed on its own and is about one trip"),
    ("single requests to the disk", "Xcode's Disk I/O Latency and Filesystem Activity instruments hang without admin rights; a call that waits for the disk is timed as a whole"),
    ("system calls made without the C library", "a program that enters the kernel by itself passes the library by; only the count of all calls has them"),
]


def overheads(run, work, steps, by_item, item_line, base, wall, recorded, once) -> list:
    out = []
    on_path = defaultdict(float)
    for (cause, item), t in by_item.items():
        on_path[item] += t

    def line(item):
        rows = [c for (cause, i), c in item_line.items() if i == item and c]
        return rows[0].most_common(1)[0][0] if rows else None

    def path(item):
        return min(1.0, on_path.get(item, 0.0) / wall)
    # system calls, by name
    calls, count = defaultdict(float), Counter()
    for p in run.all:
        for rows in p.many.values():
            for m in rows:
                if p.kinds[m.kind] not in ("malloc", "free"):
                    calls[p.kinds[m.kind]] += m.spent
                    count[p.kinds[m.kind]] += m.n
        for tid, rows in p.calls.items():
            for c in rows:
                count[p.kinds[c.kind]] += 1
    for k, t in sorted(calls.items(), key=lambda x: -x[1])[:12]:
        out.append(row(f"system call: {k}", "seen", "the time of the short ones; a long one is in the table of waits", count[k], t, path(f"system call: {k}"), line(f"system call: {k}"), "measured"))
    unix = sum(p.tasks[-1][4] - p.tasks[0][4] for p in run.all if p.tasks)
    mach = sum(p.tasks[-1][5] - p.tasks[0][5] for p in run.all if p.tasks)
    out.append(row("all calls into the kernel", "seen", f"{unix:,} Unix and {mach:,} Mach calls by the kernel's count, this profiler's own among them", unix + mach, None, None, None, "measured"))
    # memory
    faults, cow, disk, packed = (sum(p.tasks[-1][i] - p.tasks[0][i] for p in run.all if p.tasks) for i in (1, 3, 2, 10))
    exact = [x for rows in run.states.faults.values() for x in rows] if recorded else []
    named = Counter()
    for _, _, k, _ in exact:
        named[k] += k != OURS
    for k, n in (+named).most_common():
        item = f"page faults: {FAULTS.get(k, k.lower())}"
        disk = k in FROM_DISK
        out.append(row(item if not disk else "page faults: read from the disk", "seen", "every one, timed by the kernel", n, sum(b - a for a, b, x, _ in exact if x == k),
                       path("a page read from the disk" if disk else item), line("a page read from the disk" if disk else item), "measured"))
    t = on_path.get("page faults", 0.0)
    ours = sum(p.bytes // R.PAGE for p in run.all)
    if not exact:
        out.append(row("page faults", "estimated", f"{faults:,} in all, about {min(ours, faults):,} of them this profiler's own: {cow:,} copied a page and {disk:,} read one from a file or the disk. The time is the kernel time of samples outside a system call",
                       faults, t, path("page faults"), line("page faults"), "sampled"))
    out.append(row("memory compression and swap", "seen" if not packed else "estimated", "pages of this program that had to be unpacked; how long that took isn't known" if packed else
                   "no page of this program had to be unpacked", packed, 0.0 if not packed else None, None, None, "measured"))
    allocations = sum(p.allocs for p in run.all)
    spent = sum(m.spent for p in run.all for rows in p.many.values() for m in rows if p.kinds[m.kind] in ("malloc", "free"))
    out.append(row("memory allocation", "estimated", "every call is counted and one in 61 is timed", allocations, spent, path("memory allocation"), line("memory allocation"), "sampled"))
    # the scheduler
    out.append(row("waiting for a free core", "seen", "all threads of the first process together, by the kernel's count in the run with nothing added", None, base["runnable"] * R.TICK,
                   path("ready, but no core was free"), line("ready, but no core was free"), "measured"))
    out.append(row("context switches it chose", "seen", "it stopped to wait; the time of a switch itself is in the kernel's part", base["chosen_switches"], None, None, None, "measured"))
    out.append(row("context switches forced on it", "seen", "its turn ended or something more urgent came", base["forced_switches"], None, None, None, "measured"))
    wakes = [s.b - s.a for s in steps if s.item == "wake-up delay"]
    out.append(row("wake-up delay", "seen", "from the signal to the woken thread going on, for the waits on the path", len(wakes), sum(wakes), path("wake-up delay"),
                   line("wake-up delay"), "measured"))
    late = [(c.t1 - c.t0) - c.b * 1e-9 for p in run.all for rows in p.calls.values() for c in rows if p.kinds[c.kind] == "sleep" and c.b and c.why == R.TIMEOUT]
    late = [max(0.0, x) for x in late]
    out.append(row("timers that came late", "seen", "how much longer each sleep took than was asked for", len(late), sum(late), path("a timer that came late"), line("a timer that came late"), "measured"))
    ptime, all_time = base["p_user"] + base["p_system"], base["cpu_user"] + base["cpu_system"]
    if recorded:
        moves = falls = 0
        for t, rows in run.states.cores.items():
            for (_, x), (_, y) in zip(rows, rows[1:]):
                moves += x != y
                falls += "P Core" in x and "E Core" in y
        out.append(row("moves between cores", "seen", f"{falls:,} of them from a fast core to an efficient one. What the cold caches then cost isn't known", moves, None, None, None, "measured"))
        n = sum(s == "Interrupted" for rows in run.states.rows.values() for _, _, s in rows)
        out.append(row("interrupts", "seen", "while a thread of this program was on the core", n, sum(b - a for rows in run.states.rows.values() for a, b, s in rows if s == "Interrupted"),
                       path("interrupts"), None, "measured"))
    else:
        out.append(row("moves between cores", "unseen", "only the kernel's recording shows single moves, and there is none for this run"))
        out.append(row("interrupts", "unseen", "only the kernel's recording shows them, and there is none for this run"))
    slow = 1 - ptime / all_time if all_time else 0
    out.append(row("time on efficient cores", "seen", f"{slow:.0%} of its processor time, on the slower cores", None, (all_time - ptime) * R.TICK, None, None, "measured"))
    if ptime:
        pressure = heat()
        out.append(row("clock and heat", "seen", f"fast cores ran at {base['p_cycles'] / (ptime * R.TICK) / 1e9:.2f} GHz on average. Right after the run macOS said heat was "
                       f"{'not known' if pressure is None else 'not holding the chip back' if pressure == 0 else f'holding it back (level {pressure})'}", None, None, None, None, "measured"))
    # starting
    for item, name in (("starting a process", "starting processes"), ("starting a thread", "starting threads"), ("loading libraries", "loading libraries after the start"),
                       ("importing modules", "importing modules"), ("the interpreter's own start and end", "the interpreter's own start and end")):
        n = {"starting a process": len(run.all) + sum(1 for p in run.all for x in p.children if x[3] != 3 and x[2] not in run.by_pid), "starting a thread": sum(len(p.starts) for p in run.all)}.get(item)
        out.append(row(name, "seen" if n is not None else "estimated", "the first includes loading the program's libraries and this profiler" if item == "starting a process" else "", n,
                       on_path.get(item, 0.0), path(item), line(item), "measured" if n is not None else "sampled"))
    python = any("ython" in i[1].rsplit("/", 1)[-1] for p in run.all for i in p.images)
    out.append(row("garbage collection", "estimated", "from the names of functions in the samples: Python, Go and V8", None, on_path.get("garbage collection", 0.0), path("garbage collection"),
                   line("garbage collection"), "sampled"))
    if python:
        gil = [c.t1 - c.t0 for p in run.all for rows in p.calls.values() for c in rows if p.kinds[c.kind] == "cond" and run.meaning(p, c)[1] == "waiting for the interpreter's lock"]
        out.append(row("the interpreter's lock", "seen", "all threads together. While one waits another runs, so little of it may be on the path", len(gil), sum(gil),
                       path("waiting for the interpreter's lock"), None, "measured"))
    logs = count["os_log"]
    out.append(row("logging", "seen", "through macOS's log; what a program prints is under write", logs, calls.get("os_log", 0.0), path("logging"), line("logging"), "measured"))
    mine = on_path["this profiler"]
    out.append(row("this profiler", "estimated", "its own part of the watched run, from samples and from what loading it into a program that does nothing costs. " + (
        "With --once there is no run without it to compare with" if once else f"The run with nothing added took {base['seconds']:.3f} s and the watched one {wall:.3f} s; that difference has "
        "the noise of two runs in it"), None, mine, path("this profiler"), None, "sampled"))
    return out + [row(n, "unseen", w) for n, w in ALWAYS_UNSEEN if not (exact and "page fault" in n)]


def energy(base, once, more) -> dict:
    """What macOS says the program's cores used, as the record's `energy`; nothing when macOS gives nothing. `more`: it started others; None when that can't be seen."""
    if not base.get("energy_nj"):
        return {}
    return {"energy": E.of(
        base["energy_nj"] / 1e9, base["seconds"], "estimate", "measured",
        "macOS's own count for the processor cores this program ran on, not the memory, the graphics chip, the screen or the disk"
        + (", and only for the first process, not those it started" if more else ", and only for the first process, not any it may have started" if more is None else "")
        + (". This profiler's own work is in it" if once else ""),
        fast=base["p_energy_nj"] / 1e9, wakeups=base["interrupt_wakeups"], notes=["macOS doesn't let anything look inside, so the energy can't be split by line."])}


def unseen_all(base) -> list:
    out = [row("waiting for a free core", "seen", "all threads of the first process together", None, base["runnable"] * R.TICK, None, None, "measured"),
           row("context switches it chose", "seen", "", base["chosen_switches"], None, None, None, "measured"),
           row("context switches forced on it", "seen", "", base["forced_switches"], None, None, None, "measured"),
           row("page faults", "seen", f"{base['major_faults']:,} of them read from the disk; the time isn't known", base["minor_faults"] + base["major_faults"], None, None, None, "measured")]
    return out + [row(n, "unseen", "this program refuses the library that would show it") for n in (
        "system calls by name", "memory compression and swap", "memory allocation", "wake-up delay", "timers that came late", "moves between cores", "interrupts", "starting processes",
        "starting threads", "loading libraries after the start", "garbage collection", "logging", "code signing checks", "single requests to the disk")]
