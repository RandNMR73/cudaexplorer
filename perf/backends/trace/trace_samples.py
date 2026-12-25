"""Reads profiles that are samples or counts by function, not a timeline, and says where the time went.

pprof (Go and many others; github.com/google/pprof, proto/profile.proto), the text of `perf script`, collapsed stacks (flame graphs, py-spy, async-profiler),
speedscope (speedscope.app/file-format-schema.json), V8's .cpuprofile (Chrome, Node.js) and Callgrind (valgrind.org, cl-format). Written from those
formats' own descriptions. A sample says where, not why: only time in functions whose names say that they wait, or that are a runtime's own work, gets a cause.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from trace_read import NotATrace

KEPT = 60                               # functions and lines in the record
DEEP = 4096                             # frames of one stack
SECONDS = {"nanoseconds": 1e-9, "microseconds": 1e-6, "milliseconds": 1e-3, "seconds": 1.0}
WAITS = (("sync", r"futex|pthread_cond_(timed)?wait|pthread_mutex_lock|pthread_join|lll_lock_wait|semaphore|__psynch_|Object\.wait|Unsafe\.park|sync\.\(\*(Mutex|WaitGroup|Cond)\)|lock\.acquire"),
         ("network", r"^(__)?(libc_)?(recv|recvfrom|recvmsg|accept|accept4|connect|send|sendto|sendmsg)$|socketRead|inet_csk_accept|tcp_recvmsg|sock_recv"),
         ("storage", r"^(__)?(libc_)?(fsync|fdatasync|pread64|pwrite64)$|io_schedule|folio_wait"),
         ("waiting", r"^\(idle\)$|^(__)?(libc_)?(poll|ppoll|select|epoll_wait|nanosleep|clock_nanosleep|usleep|kevent|waitpid|wait4)$|mach_msg|hrtimer_nanosleep|do_idle|cpuidle|swapper|intel_idle|default_idle|time\.Sleep|Thread\.sleep"),
         ("overhead", r"^\(garbage collector\)$|^runtime\.(gc|mallocgc|scanobject|greyobject|markroot|bgsweep)|_PyGC|gc_collect_main|G1[A-Z]\w+(Task|Closure)|GCTaskThread"))


@dataclass
class Samples:
    tool: str
    unit: str                                       # "s", or what is counted
    total: float = 0.0
    own: dict = field(default_factory=lambda: defaultdict(float))        # (function, library or file) -> its own cost
    under: dict = field(default_factory=lambda: defaultdict(float))      # the same, with everything it called
    lines: dict = field(default_factory=lambda: defaultdict(float))      # (file, line, function) -> its own cost
    threads: dict = field(default_factory=lambda: defaultdict(float))
    count: int = 0
    machine: str = ""
    notes: list = field(default_factory=list)

    def add(self, cost, stack, thread=""):
        """One sample. `stack` is [(function, file, line)], the outermost first."""
        if not math.isfinite(cost) or cost < 0:
            raise NotATrace(f"This {self.tool} file holds a cost of {cost}.")
        if not stack or not cost:
            return
        self.count += 1
        self.total += cost
        fn, file, line = stack[-1]
        self.own[fn, file] += cost
        if line:
            self.lines[file, line, fn] += cost
        for at in {(f, o) for f, o, _ in stack[-DEEP:]}:
            self.under[at] += cost
        if thread:
            self.threads[thread] += cost


def name(x, most=200):
    return "".join(c for c in str(x) if c.isprintable()).strip()[:most] or "?"


def base(x):
    """A file without its folders, which say more about a person's computer than about the program."""
    return re.split(r"[/\\]", name(x, 1000).split("?")[0])[-1][:120]


# ---------------------------------------------------------------- pprof

def _fields(data):
    """(number, value) of one protobuf message: an int for a varint, bytes for a string or a message inside."""
    at, end = 0, len(data)

    def varint(at):
        v = shift = 0
        while True:
            if at >= end or shift > 63:
                raise NotATrace("This pprof file is cut off or damaged.")
            b = data[at]
            v |= (b & 127) << shift
            at, shift = at + 1, shift + 7
            if b < 128:
                return v, at
    while at < end:
        key, at = varint(at)
        kind = key & 7
        if kind == 0:
            v, at = varint(at)
        elif kind in (1, 5, 2):
            size, at = varint(at) if kind == 2 else (8 if kind == 1 else 4, at)
            if size > end - at:
                raise NotATrace("This pprof file is cut off or damaged.")
            v, at = data[at:at + size], at + size
        else:
            raise NotATrace("This isn't a pprof file, or it is damaged.")
        yield key >> 3, v


def _many(v):
    """A repeated number: packed into one field, or one by one."""
    if isinstance(v, int):
        return [v]
    out, n, shift = [], 0, 0
    for b in v:
        n |= (b & 127) << shift
        shift += 7
        if b < 128:
            out.append(n)
            n = shift = 0
        elif shift > 63:
            raise NotATrace("This pprof file is damaged.")
    return out


def _signed(v):
    return v - (1 << 64) if v >> 63 else v


def pprof(data) -> Samples:
    kinds, samples, places, functions, maps, words, chosen, took = [], [], {}, {}, {}, [], 0, 0
    for k, v in _fields(data):
        if k in (1, 2, 3, 4, 5, 6) and isinstance(v, int):
            raise NotATrace("This isn't a pprof file.")
        if k == 1:
            d = dict(_fields(v))
            kinds.append((d.get(1, 0), d.get(2, 0)))
        elif k == 2:
            where, cost = [], []
            for n, x in _fields(v):
                if n == 1:
                    where += _many(x)
                elif n == 2:
                    cost += map(_signed, _many(x))
            samples.append((where, cost))
        elif k == 3:
            d = dict(_fields(v))
            maps[d.get(1, 0)] = d.get(5, 0)
        elif k == 4:
            ident, mapped, address, lines = 0, 0, 0, []
            for n, x in _fields(v):
                if n == 1:
                    ident = x
                elif n == 2:
                    mapped = x
                elif n == 3:
                    address = x
                elif n == 4:
                    d = dict(_fields(x))
                    lines.append((d.get(1, 0), _signed(d.get(2, 0))))
            places[ident] = (mapped, address, lines)
        elif k == 5:
            d = dict(_fields(v))
            functions[d.get(1, 0)] = (d.get(2, 0), d.get(4, 0))
        elif k == 6:
            words.append(v.decode("utf-8", "replace"))
        elif k == 10:
            took = v
        elif k == 14:
            chosen = v
    if not kinds or not words or words[0]:
        raise NotATrace("This isn't a pprof file, or it is cut off.")

    def word(i):
        return words[i] if isinstance(i, int) and 0 <= i < len(words) else "?"
    names = [(word(t), word(u)) for t, u in kinds]
    pick = next((i for i, (t, _) in enumerate(names) if chosen and t == word(chosen)), None)
    if pick is None:
        pick = next((i for i, (_, u) in enumerate(names) if u in SECONDS), len(names) - 1)
    what, unit = names[pick]
    by = SECONDS.get(unit)
    out = Samples("pprof", "s" if by else name(what if unit == "count" else unit if unit == what else f"{unit} of {what}", 40))
    for where, cost in samples:
        if len(cost) != len(names):
            raise NotATrace("A sample in this pprof file has the wrong number of values.")
        stack = []
        for ident in where[:DEEP]:                      # the innermost first, and so are the inlined ones inside a place
            mapped, address, lines = places.get(ident, (0, 0, []))
            for f, line in lines:
                fn, file = functions.get(f, (0, 0))
                stack.append((name(word(fn)), base(word(file)), line if 0 < line < 1e8 else None))
            if not lines:
                stack.append((f"{address:#x}", base(word(maps.get(mapped, 0))), None))
        out.add(max(0, cost[pick]) * (by or 1), stack[::-1])
    if len(names) > 1:
        out.notes.append(f"The file also counts {', '.join(name(t, 40) for i, (t, _) in enumerate(names) if i != pick)[:200]}. This answer is about {name(what, 40)}.")
    if by and isinstance(took, int) and took:
        out.notes.append(f"The recording lasted {took * 1e-9:.3g} s. With several threads the samples can add up to more, and time asleep usually isn't in them.")
    return out


# ---------------------------------------------------------------- text

_HEAD = re.compile(r"^(\S.{0,40}?)\s+-?\d+(?:/-?\d+)?\s+(?:\[\d+\]\s+)?\d+\.\d+:\s+(?:(\d+)\s+)?([A-Za-z][\w:./-]{0,60}?):(?:\s+(.*))?$")
_FRAME = re.compile(r"^\s*([0-9a-f]+)\s+(.*?)(?:\+0x[0-9a-f]+)?\s+\(([^()]*(?:\([^()]*\))?[^()]*)\)\s*$")


def perf_script(text) -> Samples | None:
    """`perf script`: a line for each sample, and with call chains the innermost frame first, then an empty line."""
    rows, by_event = text.splitlines(), {}
    now = None                                          # (event, weight, thread, frames)

    def done():
        if now and now[3]:
            by_event.setdefault(now[0], []).append(now[1:])
    for row in rows:
        head = _HEAD.match(row)
        if head:
            done()
            now = (head[3], float(head[2] or 1), name(head[1], 40), [])
            f = _FRAME.match(head[4] or "")
            if f:
                now[3].append([name(f[2]), base(f[3]), None])
        elif now and row.strip():
            f, at = _FRAME.match(row), re.match(r"^\s+(\S+):(\d{1,8})\s*$", row)
            if f:
                now[3].append([name(f[2]), base(f[3]), None])
            elif at and now[3] and int(at[2]):
                now[3][-1][1:] = [base(at[1]), int(at[2])]
    done()
    if not by_event:
        return None
    event = max(by_event, key=lambda e: len(by_event[e]))
    clock = event.split(":")[0] in ("cpu-clock", "task-clock")
    out = Samples("perf script", "s" if clock else event.split(":")[0])
    for weight, thread, frames in by_event[event]:
        out.add(weight * (1e-9 if clock else 1), [tuple(f) for f in reversed(frames)], thread)
    if len(by_event) > 1:
        out.notes.append(f"The file also has samples of {', '.join(name(e, 40) for e in by_event if e != event)[:200]}. This answer is about {event}.")
    return out


def folded(text) -> Samples | None:
    """Collapsed stacks: `outer;inner;innermost 12` on each line."""
    rows = [r for r in text.splitlines() if r.strip()]
    if not rows or not any(";" in r for r in rows[:1000]) or not all(re.search(r"\S\s+\d+(\.\d+)?$", r) for r in rows):
        return None
    out = Samples("collapsed stacks", "samples")
    for r in rows:
        stack, cost = r.rsplit(None, 1)
        frames = []
        for f in stack.split(";")[:DEEP]:
            at = re.match(r"^(.*?) \((.+?):(\d{1,8})\)$", f)            # py-spy's: function (file.py:12)
            frames.append((name(at[1]), base(at[2]), int(at[3]) or None) if at else (name(f), "", None))
        out.add(float(cost), frames)
    return out


def callgrind(text) -> Samples | None:
    if not re.search(r"^events:", text[:20000], re.M) or not re.search(r"^fn=", text, re.M):
        return None
    events, places, known, at = [], 1, {}, {"fl": "?", "fn": "?", "ob": ""}
    last, call, out = [0], False, None

    def called(kind, v):
        m = re.match(r"\((\d+)\)\s*(.*)$", v)
        if not m:
            return v
        if m[2]:
            known[kind, m[1]] = m[2]
        return known.get((kind, m[1]), "?")
    for row in text.splitlines():
        row = row.strip()
        k = re.match(r"(fl|fi|fe|fn|ob|cob|cfi|cfl|cfn)=(.*)$", row)
        if k:
            kind = {"fi": "fl", "fe": "fl", "cfi": "fl", "cfl": "fl", "cfn": "fn", "cob": "ob"}.get(k[1], k[1])
            v = called(kind, k[2].strip())
            if not k[1].startswith("c"):
                at[kind] = v
        elif row.startswith("events:"):
            events = row[7:].split()
            out = out or Samples("Callgrind", "instructions" if events[:1] == ["Ir"] else name(events[0] if events else "events", 40))
        elif row.startswith("positions:"):
            places = max(1, len(row[10:].split()))
        elif row.startswith("calls="):
            call = True
        elif out and re.match(r"[+\-*\d]", row):
            f = row.split()
            where = []
            for i, x in enumerate(f[:places]):
                old = last[i] if i < len(last) else 0
                where.append(old if x == "*" else old + int(x) if x[0] in "+-" else int(x, 0))
            last = where
            if not call and len(f) > places:              # the line after calls= is what the callee cost, which its own lines hold
                out.add(float(f[places]), [(name(at["fn"]), base(at["fl"]), where[-1] if 0 < where[-1] < 1e8 else None)])
            call = False
    if not out:
        return None
    out.under.clear()
    out.notes.append("Callgrind counts instructions in a virtual processor. Fewer of them can still take longer, so this says where the work is and not where the time went.")
    return out


# ---------------------------------------------------------------- JSON

def speedscope(doc) -> Samples:
    frames = [(name(f["name"]), base(f.get("file") or ""), f.get("line") if isinstance(f.get("line"), int) and f["line"] > 0 else None) for f in doc["shared"]["frames"]]
    units = {p.get("unit") for p in doc["profiles"]}
    if len(units) != 1:
        raise NotATrace("The profiles in this speedscope file count different things.")
    unit = units.pop()
    by = SECONDS.get(unit)
    out = Samples("speedscope", "s" if by else {"none": "samples"}.get(unit, name(unit, 40)))

    def frame(i):
        if not isinstance(i, int) or not 0 <= i < len(frames):
            raise NotATrace("This speedscope file names a frame it doesn't hold.")
        return frames[i]
    for i, p in enumerate(doc["profiles"]):
        thread = name(p.get("name") or f"profile {i + 1}", 60)
        if p["type"] == "sampled":
            if len(p["samples"]) != len(p["weights"]):
                raise NotATrace("This speedscope file has a sample without a weight.")
            for stack, w in zip(p["samples"], p["weights"]):
                out.add(float(w) * (by or 1), [frame(x) for x in stack[:DEEP]], thread)
        else:
            stack, now = [], float(p["startValue"])
            for e in p["events"]:
                t = float(e["at"])
                if t < now:
                    raise NotATrace("The events in this speedscope file aren't in order.")
                out.add((t - now) * (by or 1), stack[-DEEP:], thread)
                now = t
                if e["type"] == "O":
                    stack.append(frame(e["frame"]))
                elif stack:
                    stack.pop()
    return out


def cpuprofile(doc) -> Samples:
    """V8's. Line numbers in it count from 0, and times are microseconds."""
    nodes, up = {n["id"]: n for n in doc["nodes"]}, {}
    for n in doc["nodes"]:
        for c in n.get("children") or ():
            up[c] = n["id"]
        if n.get("parent") is not None:
            up[n["id"]] = n["parent"]
    out, stacks = Samples("V8 CPU profile", "s"), {}

    def stack(i):
        if i not in stacks:
            got, at, seen = [], i, set()
            while at in nodes and at not in seen and len(got) < DEEP:
                seen.add(at)
                f = nodes[at]["callFrame"]
                got.append((name(f.get("functionName") or "(anonymous)"), base(f.get("url") or ""), int(f.get("lineNumber", -1)) + 1 or None))
                at = up.get(at)
            stacks[i] = got[::-1]
        return stacks[i]
    ids, steps = doc.get("samples") or [], doc.get("timeDeltas") or []
    if ids and len(ids) == len(steps):
        for i, us in zip(ids, [*steps[1:], 0]):           # a delta is the time since the sample before
            out.add(max(0.0, float(us)) * 1e-6, stack(i))
    else:
        each = (float(doc["endTime"]) - float(doc["startTime"])) * 1e-6 / max(1, sum(n.get("hitCount", 0) for n in doc["nodes"]))
        for n in doc["nodes"]:
            out.add(n.get("hitCount", 0) * each, stack(n["id"]))
    out.notes.append("A line here is where its function starts: V8 keeps no nearer one in this file.")
    return out


def read(path, data) -> Samples | None:
    """The samples in a file's bytes (already unzipped), or None when it is none of these formats."""
    try:
        start = data.lstrip()[:1]
        if start == b"{":
            doc = json.loads(data)
            if isinstance(doc.get("shared"), dict) and "frames" in doc["shared"] and "profiles" in doc:
                got = speedscope(doc)
            elif isinstance(doc.get("nodes"), list) and "startTime" in doc:
                got = cpuprofile(doc)
            else:
                return None
        elif data and data[0] & 7 in (0, 2) and 1 <= data[0] >> 3 <= 15 and re.search(rb"[\0-\x08\x0e-\x1f]", data[:4096]) and not data.startswith(b"MKPROF"):       # a field of a Profile, and not text
            got = pprof(data)
        else:
            text = data.decode("utf-8", "replace")
            got = callgrind(text) or perf_script(text) or folded(text)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError, RecursionError) as err:
        raise NotATrace(f"{Path(path).name} is damaged: {type(err).__name__}: {err}"[:300]) from None
    if got is not None and (got.total <= 0 or not math.isfinite(got.total)):
        raise NotATrace(f"This {got.tool} file holds no samples.")
    return got


# ---------------------------------------------------------------- the record

def _cause(fn):
    return next((c for c, p in WAITS if re.search(p, fn)), None)


def explain(s: Samples, path) -> dict:
    path, total = Path(path), s.total
    by, said = defaultdict(float), defaultdict(lambda: defaultdict(float))
    timed = s.unit in ("s", "samples", "cycles", "cpu-cycles")
    for (fn, _), v in s.own.items():
        c = _cause(fn) if timed else None
        if c:
            by[c] += v / total
            said[c][fn] += v
    causes = [{"id": c, "share": min(1.0, v), "source": "recorded", "detail": "functions that wait, by their names" if c != "overhead" else "the language's own memory clean-up, by its functions' names",
               "evidence": f"{v:.1%} of the samples ended in {', '.join(sorted(said[c], key=said[c].get, reverse=True)[:3])}"} for c, v in sorted(by.items(), key=lambda x: -x[1]) if v >= 0.001]
    left = max(0.0, 1 - sum(c["share"] for c in causes))
    top = sorted(s.own.items(), key=lambda x: (-x[1], x[0]))
    many = defaultdict(int)
    for fn, _ in s.own:
        many[fn] += 1
    stages, used = [], set()
    for (fn, file), v in top[:KEPT]:
        n = f"{fn} ({file})" if file and many[fn] > 1 else fn
        if n in used:
            continue
        used.add(n)
        c = _cause(fn) if timed else None
        stages.append({"name": n, "parent": None, "share": min(1.0, v / total), "causes": [{"id": c, "share": 1.0}] if c else [], "limit": None, "bytes": None, "saves": None, "source": "recorded"})
    lines = [{"file": f, "line": n, "share": min(1.0, v / total), "causes": [], "source": "recorded", "function": fn} for (f, n, fn), v in sorted(s.lines.items(), key=lambda x: -x[1])[:KEPT] if f]
    units, everyone = [], sum(s.threads.values()) or 1.0
    most = max(s.threads.values(), default=1.0)
    for t, v in sorted(s.threads.items(), key=lambda x: -x[1])[:64]:
        units.append({"id": t, "kind": "thread", "parent": None, "busy": min(1.0, v / most), "share": min(1.0, v / everyone), "causes": [], "source": "recorded"})
    (fn, file), v = top[0]
    # the inner functions often belong to a library, so the one below which most happens, and which isn't everything, says more
    outer = max(((x, w) for (x, _), w in s.under.items() if w < 0.95 * total and x != fn), key=lambda x: x[1], default=None)
    value, unit = (total * 1e3, "ms") if s.unit == "s" else (total, s.unit)
    what = "time" if timed else s.unit
    answer = f"{v / total:.0%} of the {what} was in {fn}" + (f" ({file})" if file else "") + " itself" + (f"; {outer[1] / total:.0%} was in {outer[0]} and what it called" if outer and outer[1] > v else "") + "."
    if causes:
        answer += f" {causes[0]['share']:.0%} went to {causes[0]['id']}, by the names of the functions."
    caveats = [f"This profile was saved earlier ({s.tool}). Nothing was run, and the file doesn't name the machine it came from.",
               "It says where the time went and not why: work is under unexplained. A cause is given only where a function's name says that it waits or cleans up." if timed else f"It counts {s.unit}, not time.",
               *(["Thread shares are of the busiest thread's samples."] if units else []), *s.notes]
    return {"format": 1, "backend": "trace", "target": {"name": s.machine or "a machine the profile doesn't name", "detail": s.tool},
            "subject": {"file": path.name, "function": "", "digest": hashlib.sha256(path.read_bytes()).hexdigest()}, "workload": {"inputs": "whatever the recorded run used", "generated": False},
            "metric": {"name": "time in the samples" if s.unit == "s" else "cost in the file", "unit": unit, "value": value, "low": value, "high": value, "samples": max(1, s.count), "source": "recorded"},
            "limit": None, "causes": causes, "unexplained": left, "units": units, "moves": [], "spans": [], "stages": stages, "lines": lines, "advice": [], "caveats": caveats, "answer": answer}
