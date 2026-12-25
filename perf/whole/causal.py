"""What the whole program would gain if one line were faster, found by experiment. See docs/PERF_CAUSAL.md.

causal.c is loaded into the program. It holds every other thread whenever the chosen line runs, and takes the held time off the clock: what is left is
the time the program would take with that line faster (Coz's idea, credited there). This file finds the lines worth trying, tells the library which
addresses belong to them, runs the experiments in a mixed order, and works out each gain with its range.
"""
from __future__ import annotations

import hashlib
import math
import os
import random
import statistics
import struct
import subprocess
import tempfile
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path

from . import explain
from . import records as R
from .names import LIBRARY_CODE, Names

HERE = Path(__file__).resolve().parent
MAGIC = 0x4C5355414331
OBSERVE, TOTAL, MANY = range(3)
IMAGE, SAMPLE, WAIT, TICK, GONE, EXPERIMENT, POINT, END = range(1, 9)
RUNNING, LOCK, THREAD, OTHER = range(4)
EVENT, BEGIN, FINISH = 1, 2, 3                  # kinds of marks, as coz.h numbers them
SPEEDS = (25, 50, 75)                           # per cent faster. 50 is twice as fast
BLOCKS = 5                                      # each speed of each line is run this often, and compared with a run beside it
TRIES, NEAR = 3, 0.03                           # a run that other programs disturbed is made again, at most so often; so near the calmest one counts as calm
MILLISECOND = 24000                             # ticks
INSTRUCTIONS = 80_000                           # the most addresses to name: asking takes about a second for each 5000
T90 = {1: 6.314, 2: 2.920, 3: 2.353, 4: 2.132, 5: 2.015, 6: 1.943, 7: 1.895, 8: 1.860, 9: 1.833, 10: 1.812, 12: 1.782, 15: 1.753, 20: 1.725, 30: 1.697, 60: 1.671}


class Failed(explain.Failed):
    """An experiment that can't be made, in words a person can act on."""


# --- the library, and what it is asked ---

def build():
    """(the starter, our library). Both are built once for each version of their source."""
    source = (HERE / "causal.c").read_bytes()
    starter, _ = explain.build()
    out = explain.CACHE / f"causal-{hashlib.sha256(source).hexdigest()[:16]}.dylib"
    if not out.exists():
        tmp = out.with_name(f".{out.name}.{os.getpid()}")
        got = subprocess.run(["/usr/bin/clang", "-O2", "-Wno-deprecated-declarations", "-dynamiclib", str(HERE / "causal.c"), "-o", str(tmp)], capture_output=True, text=True, timeout=120)
        if got.returncode:
            raise Failed("clang couldn't build the library: " + got.stderr.strip()[-400:])
        os.replace(tmp, out)
    return starter, out


def ask(path, mode, table=None, line=0, faster=0, lines=(), speeds=(), length=0.25, visits=10, seed=1):
    """Write what the library reads at its start. `table` is {image path: [(start, end, line)]}."""
    table = {k: v for k, v in (table or {}).items() if v and len(k.encode()) < 1023}
    if len(table) > 64:
        table = dict(sorted(table.items(), key=lambda x: -len(x[1]))[:64])
    rows = [(i, a, b, n) for i, k in enumerate(table) for a, b, n in sorted(table[k])]
    lines, speeds = list(lines)[:256], [s * 10 for s in speeds][:32]
    head = struct.pack("<12Q", MAGIC, mode, MILLISECOND, line, faster * 10, int(length / R.TICK), seed, visits, len(lines), len(speeds), len(table), len(rows))
    head += struct.pack("<256I32I", *lines, *[0] * (256 - len(lines)), *speeds, *[0] * (32 - len(speeds)))
    Path(path).write_bytes(head + b"".join(k.encode().ljust(1024, b"\0") for k in table) + b"".join(struct.pack("<4I", *r) for r in rows))


def signed(v):
    return v - (1 << 64) if v >> 63 else v


class Log:
    """What one run of the library wrote."""

    def __init__(self, path):
        self.images, self.experiments, self.points, self.end = [], [], {}, None
        self.events = []                        # samples, waits, ticks and threads that ended, in the order they were written
        data = b""
        with open(path, "rb") as f:             # the file is 512 MB of zeros: read only what was written
            while more := f.read(1 << 22):
                data += more
                if not any(more[-4096:]):
                    break
        w, i = memoryview(data[:len(data) // 8 * 8]).cast("Q"), 0
        while i < len(w) and w[i]:
            kind, words, extra = w[i] & 0xFFFF, w[i] >> 16 & 0xFFFFFF, w[i] >> 40
            j, end = i + 1, i + words
            if not words or end > len(w):
                break
            if kind == SAMPLE:                  # thread, the ticks it stands for, the stack
                self.events.append((SAMPLE, w[j], w[j + 1], tuple(w[j + 3:end])))
            elif kind == WAIT:                  # thread, what for, the stack
                self.events.append((WAIT, w[j], w[j + 1], tuple(w[j + 2:end])))
            elif kind == TICK:                  # when, how long since the one before, threads running, waiting for a lock, for a thread, for something else
                self.events.append((TICK, *w[j:end]))
            elif kind == GONE:
                self.events.append((GONE, w[j]))
            elif kind == IMAGE:
                self.images.append((w[j], bytes(w[j + 2:end])[:extra].decode("utf-8", "replace")))
            elif kind == POINT:
                self.points[w[j]] = (w[j + 1], bytes(w[j + 2:end])[:extra].decode("utf-8", "replace"))
            elif kind == EXPERIMENT:
                v = [signed(x) for x in w[j:end]]
                self.experiments.append({"line": v[0], "faster": v[1] // 10, "ticks": v[3] - v[2] - v[4], "real": v[3] - v[2], "held": v[4], "on_line": v[5], "points": list(zip(v[6::2], v[7::2]))})
            elif kind == END:
                self.end = dict(zip(("began", "ended", "clock", "last", "on_line", "all", "dropped", "clean"), map(signed, w[j:end])))
            i = end


def run(tools, command, tmp, name, **how) -> tuple[dict, Log]:
    """Run the program once with the library: (what the kernel counted, what the library wrote). `held` is how much longer that made it, in seconds."""
    starter, library = tools
    ask(f"{tmp}/{name}.ask", **how)
    env = dict(os.environ, PERF_WHOLE_ADD=str(library), PERF_CAUSAL_ASK=f"{tmp}/{name}.ask", PERF_CAUSAL_OUT=f"{tmp}/{name}.log")
    env.pop("PERF_CAUSAL_PID", None)
    try:
        c = explain.plain(starter, command, tmp, env)
        if c["status"]:
            raise Failed(f"The program ended with code {c['status']} during an experiment. It may refuse a library being loaded into it, or not bear being held up.")
        logs = [Log(f) for f in sorted(Path(tmp).glob(f"{name}.log.*"), key=lambda f: f.stat().st_mtime)]
        log = next((x for x in reversed(logs) if x.end), None)
        if not log:
            raise Failed(nothing(command, bool(logs)))
    finally:
        for f in Path(tmp).glob(f"{name}.*"):
            f.unlink()
    c["held"] = log.end["last"] * R.TICK        # what the last thread really waited: what it still owed at the end was never spent
    return c, log


def nothing(command, begun) -> str:
    if begun:
        return "The program ended without a word to the library, by a signal or by becoming another program, so nothing was measured."
    return (f"{command[0]} doesn't take the library: programs of Apple's own (/bin, /usr/bin) and those signed as hardened drop it. Name the program itself rather than a script that starts it, "
            "or build your own copy.")


# --- which lines there are ---

class Image:
    """The part of an executable file that says where its functions begin."""

    def __init__(self, path):
        data, at, found = Path(path).read_bytes(), 0, None
        self.starts, self.size = [], 0
        if data[:4] == b"\xca\xfe\xba\xbe":     # several processors in one file
            for i in range(struct.unpack_from(">I", data, 4)[0]):
                cpu, _, offset, _, _ = struct.unpack_from(">5I", data, 8 + i * 20)
                at = offset if cpu == 0x0100000C else at
        if data[at:at + 4] != b"\xcf\xfa\xed\xfe":
            return
        p = at + 32
        for _ in range(struct.unpack_from("<I", data, at + 16)[0]):
            cmd, size = struct.unpack_from("<2I", data, p)
            if cmd == 0x19 and data[p + 8:p + 24].rstrip(b"\0") == b"__TEXT":
                self.size = struct.unpack_from("<Q", data, p + 32)[0]
            if cmd == 0x26:                     # LC_FUNCTION_STARTS: distances, seven bits at a time
                found = struct.unpack_from("<2I", data, p + 8)
            p += size
        here = n = shift = 0
        for b in data[at + found[0]:at + found[0] + found[1]] if found else b"":
            n |= (b & 127) << shift
            shift += 7
            if not b & 128:
                if not n:
                    break
                here += n
                self.starts.append(here)
                n = shift = 0

    def around(self, offset):
        i = bisect_right(self.starts, offset) - 1
        return None if i < 0 else (self.starts[i], self.starts[i + 1] if i + 1 < len(self.starts) else min(self.size, self.starts[i] + 65536))


def own(frames):
    """The innermost frame in the person's own code: (file, line, function), or None. The same rule as Names.line."""
    return next(((file, line, name) for name, file, line in frames if file.startswith("/") and line and not LIBRARY_CODE.search(file)), None)


def key(who, by):
    return (who[0], who[2]) if by == "function" else (who[0], who[1])


class Code:
    """The lines of the person's own code that ran, and every address that belongs to each."""

    def __init__(self, log):
        class Seen:
            images, codes, program = log.images, {}, ""       # the program's own path is only needed to say whose memory it is
        self.names, self.short, stacks = Names(Seen), False, Counter()
        for e in log.events:
            if e[0] in (SAMPLE, WAIT):
                stacks[e[3]] += e[2] if e[0] == SAMPLE else 0
        for s in stacks:
            self.names.add((s, ()))
        Names.resolve([self.names])
        self.at = {s: self.names.line((s, ())) for s in stacks}         # stack -> (file, line, function)
        self.time = Counter()
        for s, t in stacks.items():
            self.time[self.at[s]] += t
        self.table = self._table(stacks)

    def _table(self, stacks) -> dict:
        """{image: [(start, end, (file, line, function))]} for every function of the person's own that was seen: all of it, not only the addresses that were."""
        want = defaultdict(Counter)
        for s, t in stacks.items():
            for pc in s:
                base, path = self.names.image(pc)
                if path and own(self.names.known.get(pc, ())):
                    want[path][pc - base] += t + 1
        out, left = {}, INSTRUCTIONS
        for path, offsets in want.items():
            try:
                image = Image(path)
            except (OSError, struct.error):
                continue
            spans, every = Counter(), []
            for x, t in offsets.items():
                if image.around(x):
                    spans[image.around(x)] += t
            for (a, b), _ in spans.most_common():
                if (b - a) // 4 > left:
                    self.short = True
                    continue
                left -= (b - a) // 4
                every += range(a, b, 4)
            every.sort()
            got, rows = Names._atos(path, every), []
            Names._no_line(path, got)
            for x in every:
                who = own(got.get(x, ()))
                if who and rows and rows[-1][1] == x and rows[-1][2] == who:
                    rows[-1][1] = x + 4
                elif who:
                    rows.append([x, x + 4, who])
            out[path] = [tuple(r) for r in rows]
        return out

    def numbered(self, by):
        """({image: rows with a number for each line or function}, {key: number}). 0 is everything else."""
        number = {}
        for rows in self.table.values():
            for _, _, who in rows:
                number.setdefault(key(who, by), len(number) + 1)
        return {p: [(a, b, number[key(who, by)]) for a, b, who in rows] for p, rows in self.table.items()}, number


# --- looking once, before any experiment ---

def look(log) -> dict:
    """What a run without experiments shows: how many threads ran at once and where, and what the others waited for. Everything is in seconds; thread_time and
    the waits are summed over threads."""
    code, end = Code(log), log.end
    out = {"code": code, "elapsed": (end["ended"] - end["began"]) * R.TICK, "running": Counter(), "waits": Counter(), "alone": Counter(), "locks": Counter(), "thread_time": 0.0, "most": 0}
    waiting, here = {}, []
    for e in log.events:
        if e[0] == SAMPLE:
            waiting.pop(e[1], None)
            here.append(e)
        elif e[0] == WAIT:
            waiting[e[1]] = e
        elif e[0] == GONE:
            waiting.pop(e[1], None)
        else:
            _, _, dt, n, locked, held, other = e
            t = dt * R.TICK
            out["running"][n] += t
            out["most"] = max(out["most"], n)
            out["thread_time"] += n * t
            for kind, k in ((LOCK, locked), (THREAD, held), (OTHER, other)):
                out["waits"][kind] += k * t
            if n == 1 and here:
                out["alone"][code.at[here[0][3]]] += t
            for w in waiting.values():
                if w[2] == LOCK:
                    out["locks"][code.at[w[3]]] += t
            here = []
    return out


def candidates(seen, by, most, wanted=()) -> list[dict]:
    """The lines or functions to try, the hottest first: {key, file, line, function, time}. `time` is its share of all the time threads ran."""
    code, total = seen["code"], sum(seen["code"].time.values()) or 1
    groups = defaultdict(lambda: [0, Counter()])
    for who, t in code.time.items():
        if who:
            groups[key(who, by)][0] += t
            groups[key(who, by)][1][who] += t
    rows = []
    for k, (t, lines) in groups.items():
        file, line, function = lines.most_common(1)[0][0]
        rows.append({"key": k, "file": file, "line": line, "function": function, "time": t / total})
    rows.sort(key=lambda r: -r["time"])
    out = []
    for w in wanted:
        hit = [r for r in rows if named(r, w)]
        if not hit:
            known = "; ".join(f"{Path(r['file']).name}:{r['line']} ({r['function']})" for r in rows[:6]) or "none"
            raise Failed(f"No thread was seen running {w}, so making it faster can't be tried. Seen: {known}.")
        out += [r for r in hit[:1] if r not in out]
    return out or [r for r in rows if r["time"] >= 0.02][:most]


def named(row, want) -> bool:
    file, _, at = want.rpartition(":")
    if not at.isdigit():
        return want in (row["function"], row["function"].split("(")[0])
    return row["line"] == int(at) and (row["file"] == file or row["file"].endswith("/" + file.lstrip("./")))


# --- experiments ---

def disturbed(c) -> float:
    """How much of a run's processor time was lost to other programs: time threads stood ready without a core, and time on the efficient cores. From the kernel's
    counts and not from how long the run took, so choosing by it favours no answer. `runnable` is the waiting alone: explain.counted takes the running out."""
    cpu = c.get("cpu_user", 0) + c.get("cpu_system", 0)
    return (c["runnable"] + max(0, cpu - c["p_user"] - c["p_system"])) / cpu if cpu else 0.0


def calm(go, best) -> tuple:
    """The least disturbed of up to TRIES runs: (counts, what `go` gave, how often it ran). `best` holds the calmest one of this same version so far; a run
    near it is taken at once."""
    got = []
    for _ in range(TRIES):
        c, x = go()
        got.append((disturbed(c), len(got), c, x))
        if best and got[-1][0] <= min(best) + NEAR:
            break
    least = min(got)
    best.append(least[0])
    return least[2], least[3], len(got)


def spread(values) -> dict:
    """The mean, and a range that holds the true one 9 times in 10 if the runs scatter as noise does (Student's t)."""
    n, mean = len(values), statistics.fmean(values)
    if n < 2:
        return {"value": mean, "low": None, "high": None, "samples": n}
    wide = next(v for k, v in sorted(T90.items(), reverse=True) if k <= n - 1) * statistics.stdev(values) / math.sqrt(n)
    return {"value": mean, "low": mean - wide, "high": mean + wide, "samples": n}


def whole_runs(tools, command, tmp, code, rows, by, speeds, blocks, say) -> tuple[list, list, int]:
    """Total time: one run for each line and speed, in blocks. Each block has every pair once and two runs without any speed-up, all in a mixed order, and
    a gain is taken inside a block, so that a slow drift of the machine is in both sides."""
    table, number = code.numbered(by)
    plan, gains, bases, dice = [(r["key"], s) for r in rows for s in speeds], defaultdict(list), [], random.Random(7)
    best, runs = defaultdict(list), 0
    for b in range(blocks):
        order, got = [*plan, (None, 0), (None, 0)], defaultdict(list)
        dice.shuffle(order)
        for i, (k, s) in enumerate(order):
            say(b * len(order) + i, blocks * len(order), "runs")
            c, _, n = calm(lambda: run(tools, command, tmp, "e", mode=TOTAL, table=table, line=number[k] if k else 0, faster=s, seed=b * 1000 + i + 1), best[k, s])      # noqa: B023 - called at once
            runs += n
            got[k, s].append(c["seconds"] - c["held"])
        base = statistics.fmean(got[None, 0])
        bases += got[None, 0]
        for k, s in plan:
            gains[k, s].append(1 - got[k, s][0] / base)
    return [{**r, "curve": [{"faster": s, "gain": spread(gains[r["key"], s])} for s in speeds]} for r in rows], bases, runs


def goal_of(points, kind, want) -> dict:
    """Where in the list the marks of a goal are: {kind, name, at, end}. `want` is a mark's name, or '' when there is only one. The end of a region counts as progress."""
    ends = {n: i for i, (k, n) in points.items() if k == FINISH}
    have = {n: (i, ends[n]) for i, (k, n) in points.items() if k == BEGIN and n in ends} if kind == "latency" else {**{n: (i, None) for n, i in ends.items()}, **{n: (i, None) for i, (k, n) in points.items() if k == EVENT}}
    if not want and len(have) == 1:
        want = next(iter(have))
    if want not in have:
        raise Failed((f"The program reached no {'region' if kind == 'latency' else 'mark'} called {want}. " if want else "") + (f"Name one: {', '.join(sorted(have))}." if have else
                     f"It reached no {'region with a begin and an end' if kind == 'latency' else 'mark'} at all. docs/PERF_CAUSAL.md says how to put one in."))
    return {"kind": kind, "name": want, "at": have[want][0], "end": have[want][1]}


def cost_of(kind, some) -> float | None:
    """What one visit costs over several experiments, in seconds. Latency is by Little's law: how many were inside on average, over how many came in a second."""
    ticks, n = sum(e["ticks"] for e in some), sum(e["visits"] for e in some)
    if n <= 0 or ticks <= 0:
        return None
    return (ticks if kind == "rate" else max(0, sum(e["inside"] for e in some))) / n * R.TICK


def inside_runs(some, kind, rows, number, speeds) -> tuple[list, dict]:
    """Marks: many short experiments in one run. The range comes from drawing the experiments again and again (bootstrap). Lines are tried at random moments
    and not only while they run, so a program with phases needs no correction, which Coz has to make."""
    some = [e for e in some if e["ticks"] > 0]
    none, dice, out = [e for e in some if not e["faster"]], random.Random(7), []
    base = cost_of(kind, none)
    if base is None:
        raise Failed("Too few visits to the mark to compare anything. Let the program run longer, or put the mark where more passes.")

    def drawn(these):
        return [cost_of(kind, dice.choices(these, k=len(these))) for _ in range(400)]
    for r in rows:
        curve = []
        for s in speeds:
            mine = [e for e in some if e["line"] == number[r["key"]] and e["faster"] == s]
            value, both = cost_of(kind, mine), []
            if len(mine) > 2 and len(none) > 2:
                both = sorted(1 - a / b for a, b in zip(drawn(mine), drawn(none)) if a is not None and b)
            curve.append({"faster": s, "gain": None if value is None else {"value": 1 - value / base, "low": both[len(both) // 20] if both else None, "high": both[-1 - len(both) // 20] if both else None, "samples": len(mine)}})
        out.append({**r, "curve": curve})
    bases = sorted(x for x in drawn(none) if x is not None)
    return out, {"value": base, "low": bases[len(bases) // 20], "high": bases[-1 - len(bases) // 20], "samples": len(none), "unit": "s"}


def visits_of(log, kind, name) -> list[dict]:
    """The experiments of one run with only the goal's marks. A mark's place in the list can differ from run to run."""
    g = goal_of(log.points, kind, name)
    return [{**{k: e[k] for k in ("line", "faster", "ticks", "real", "held")}, "visits": e["points"][g["at"]][0], "inside": e["points"][g["at"]][1]} for e in log.experiments if len(e["points"]) > max(g["at"], g["end"] or 0)]


# --- what it means ---

def judge(rows) -> list[dict]:
    """Rank by gain and say where that disagrees with the time spent. `promised` is what a plain profile suggests: the line's share of the time, times how much
    of it goes."""
    for i, r in enumerate(sorted(rows, key=lambda r: -r["time"]), 1):
        r["time_rank"] = i
    for r in rows:
        known = [c for c in r["curve"] if c["gain"]]
        for c in known:
            c["promised"] = r["time"] * c["faster"] / 100
        r["best"] = max(known, key=lambda c: c["gain"]["value"], default=None)
        r["half"] = min(known, key=lambda c: abs(c["faster"] - 50), default=None)
        sure = [c for c in known if c["gain"]["low"] is not None]
        if not sure:
            r["verdict"], r["agrees"] = "unknown", None
            continue
        r["verdict"] = ("gains" if any(c["gain"]["low"] > 0 and c["gain"]["value"] >= 0.01 for c in sure) else "slower" if any(c["gain"]["high"] < -0.01 for c in sure) else "nothing")
        r["agrees"] = not any(c["gain"]["low"] > c["promised"] * 1.25 + 0.01 or c["gain"]["high"] < c["promised"] * 0.75 - 0.01 for c in sure)
    rows.sort(key=lambda r: -(r["best"]["gain"]["value"] if r["best"] else -9))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows


def place(r) -> str:
    return f"{Path(r['file']).name}:{r['line']}" + (f" ({r['function'].split('(')[0]})" if r["function"] else "")


def per_cent(v) -> str:
    return f"{100 * v:.0f}%" if abs(v) >= 0.0995 or abs(v) < 0.0005 else f"{100 * v:.1f}%"


def sentence(rows, goal) -> str:
    what = {"total": "the whole run", "rate": f"the time for each {goal['name']}", "latency": f"the time from begin to end of {goal['name']}"}[goal["kind"]]
    sure, hot = [r for r in rows if r["verdict"] == "gains"], min(rows, key=lambda r: r["time_rank"], default=None)
    if not rows:
        return "No line of your own code took enough time to try."
    if not sure:
        if all(r["verdict"] == "unknown" for r in rows):
            return "Too few experiments to say what any line would gain."
        return f"No line that was tried shortens {what} by more than the noise. What limits it is somewhere else: waiting, a disk, or code that wasn't tried."
    top = sure[0]
    c = top["half"] if top["half"]["gain"]["low"] is not None and top["half"]["gain"]["low"] > 0 else top["best"]
    out = f"Making {place(top)} {c['faster']}% faster would shorten {what} by {per_cent(c['gain']['value'])} ({per_cent(c['gain']['low'])} to {per_cent(c['gain']['high'])})."
    if hot is not top and hot["half"]:
        out += f" Most time goes to {place(hot)}, {per_cent(hot['time'])} of it, but " + (
            "making that faster gains nothing that can be seen." if hot["verdict"] == "nothing" else f"the same there gives {per_cent(hot['half']['gain']['value'])}.")
    elif not top["agrees"]:
        out += f" Its share of the time, {per_cent(top['time'])}, would suggest {per_cent(c['promised'])}."
    return out


def caveats(seen, load, cores) -> list[str]:
    code, out = seen["code"], []
    if load > cores:
        out.append(f"The Mac was busy: a load of {load:.0f} on {cores} cores. A held thread then gives its core to another program, so the gains are unsure. Run it again when it is calm.")
    if seen["most"] > cores:
        out.append(f"Up to {seen['most']} threads were ready at once on {cores} cores. Holding some gives the others a core they would not have had, so gains can come out too large.")
    if seen["running"][0] > 0.1 * seen["elapsed"]:
        out.append(f"For {seen['running'][0] / seen['elapsed']:.0%} of the run no thread ran at all: it waited for a clock, a disk or another program. No faster line can shorten that, and waits aren't tried here.")
    none = code.time[None] / (sum(code.time.values()) or 1)
    if none > 0.05:
        out.append(f"{none:.0%} of the time was in code without lines of your own, so it wasn't tried. Building with -g (Rust: debug = 1) gives lines.")
    if code.short:
        out.append("The program is too large to name every address, so its coldest functions were left out.")
    out.append("A faster line is imitated by holding the other threads. That can't show what a real change does to memory: less data fetched, or lines no longer shared, can gain more.")
    if seen["most"] > 1:
        out.append("A thread that spins on a flag, pipes between threads and Swift's async tasks aren't seen as one thread waking another, so lines there can come out wrong.")
    return out


def experiment(command, goal="total", at="", by="line", wanted=(), most=4, speeds=SPEEDS, blocks=BLOCKS, seconds=60, say=lambda *_: None) -> dict:
    """Everything: look once, try the lines, and judge. `goal` is total, rate (visits to a mark) or latency (begin to end), and `at` the mark's name."""
    tools, load, cores = build(), os.getloadavg()[0], os.cpu_count()
    with tempfile.TemporaryDirectory(prefix="perf-causal-") as tmp:
        first, _, runs = calm(lambda: (explain.plain(tools[0], command, tmp), None), [])
        alone = first["seconds"]
        _, log = run(tools, command, tmp, "look", mode=OBSERVE)
        seen, runs, name = look(log), runs + 1, None
        if not any(seen["code"].time):
            raise Failed(python_words(log) or "No line of your own code was seen. Build the program with -g (Rust: debug = 1), and let it run for a tenth of a second or more.")
        if goal != "total":
            name = goal_of(log.points, goal, at)["name"]
        rows = candidates(seen, by, most, wanted)
        if goal == "total":
            rows, bases, more = whole_runs(tools, command, tmp, seen["code"], rows, by, speeds, blocks, say)
            runs += more
            baseline = {**spread(bases), "unit": "s"}
        else:
            (table, number), some, spent = seen["code"].numbered(by), [], 0.0
            while spent < seconds and runs < 200:
                say(int(spent), int(seconds), "seconds")
                c, log = run(tools, command, tmp, "e", mode=MANY, table=table, lines=[number[r["key"]] for r in rows], speeds=speeds, seed=runs)
                some += visits_of(log, goal, name)
                runs, spent = runs + 1, spent + c["seconds"]
            rows, baseline = inside_runs(some, goal, rows, number, speeds)
        after = os.getloadavg()[0]
    rows = judge(rows)
    for r in rows:
        r.pop("key")
    about, said = {"kind": goal, "name": name}, caveats(seen, max(load, after), cores)
    if goal == "total" and alone < 0.1:
        said.insert(0, f"The run takes only {alone * 1000:.0f} ms, so few looks fell on each line. Give it more to do for a surer answer.")
    return {"goal": about, "by": by, "threads": seen["most"], "rows": rows, "baseline": baseline, "alone": alone, "runs": runs, "answer": sentence(rows, about), "source": "experiment",
            "load": {"before": load, "after": after}, "cores": cores, "reliable": max(load, after) <= cores, "caveats": said}


def python_words(log) -> str | None:
    if not any("ython" in p for _, p in log.images):
        return None
    return ("This is a Python program. Its lines run inside the interpreter, one thread at a time because of Python's global lock, and only machine code can be timed and held here, so no Python "
            "line can be tried. With one thread the plain answer (`why`) already is the gain: a line can save what it takes. With threads the lock makes them take turns, so the same holds "
            "for the time they compute, not for the time they wait. `scaling` works for Python, and lines of your own C, C++ or Rust extension can be tried here when it is built with -g.")
