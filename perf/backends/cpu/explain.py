"""Why a program is slow on this Mac: exact cycles for each thread, sampled counters, what each event was measured to cost here, and
a replay of its addresses through simulated caches that says which level served them. Time none of that accounts for is left unexplained."""
from __future__ import annotations

import os
import re
import statistics
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import collect
import costs as chipcosts
import pipeline
import source
from source import Refused

EVENTS = ("BRANCH_MISPRED_NONSPEC", "L1D_CACHE_MISS_LD_NONSPEC", "L1D_TLB_MISS_NONSPEC", "L2_TLB_MISS_DATA", "MAP_DISPATCH_BUBBLE", "L1D_CACHE_MISS_LD")
ORDER = ("compute", "scalar", "dependency", "divide", "store_order", "branch", "tlb", "l1_miss", "memory", "sharing", "sync", "imbalance", "occupancy")


@dataclass
class Thread:
    tid: int
    start: int
    end: int
    cpu: float                  # ns on a core
    ins: int
    cyc: int
    cyc_e: int                  # of which on efficiency cores
    ins_e: int = 0
    lock_wall: float = 0
    lock_cpu: float = 0
    locks: int = 0
    waits: int = 0
    join: float = 0
    spans: list = field(default_factory=list)
    shares: dict = field(default_factory=dict)      # region -> part of its time on a core
    seen: Counter = field(default_factory=Counter)  # core -> samples
    moved: int = 0


def undisturbed(t) -> float:
    """The cycles its work would have taken on performance cores alone, whatever the system did with the thread."""
    fast = t.ins - t.ins_e
    return (t.cyc - t.cyc_e) + t.ins_e * (t.cyc - t.cyc_e) / fast if fast > 0.02 * t.ins else t.cyc_e


@dataclass
class Group:
    """An outermost loop with everything in it, or a function's straight code."""
    key: tuple
    regions: dict = field(default_factory=dict)     # region -> samples
    counts: Counter = field(default_factory=Counter)
    cycles: float = 0           # sampled
    split: dict = field(default_factory=dict)       # cause -> part of its time; what is missing is unexplained
    evidence: dict = field(default_factory=dict)
    ideal: float = 0            # part of its time that a perfect version would still need
    instead: float = 0          # part of its time that doing without its whole-number divisions would add


def _threads(out):
    ts = {}
    for x in out.splitlines():
        p = x.split()
        if x.startswith("@perf thread"):
            v = list(map(int, p[2:]))
            ts[v[0]] = Thread(v[0], v[1], v[2], v[3], v[4] + v[6], v[5] + v[7], v[7], v[6], v[8], v[9], v[10], v[11], v[12])
        elif x.startswith("@perf span") and int(p[2]) in ts:
            ts[int(p[2])].spans.append((p[3], int(p[4]), int(p[5])))
    m = re.search(r"^@perf image (\d+)", out, re.M)
    return ts, int(m[1]) if m else 0


class Program:
    """The code that ran: its regions by address, and its lines."""

    def __init__(self, built, costs):
        ops = pipeline.disassemble(built.run)
        self.lines = source.Lines(built.tmp / "run.dSYM")
        self.regions = []
        for f, o in ops.items():
            if o and not f.startswith(("perf_", "__", "0x")) and f not in ("main_", "run", "fill", "restore"):
                self.regions += pipeline.regions(f, o)
        self.costs, self.remarks = costs, built.remarks
        self.done = {}

    def find(self, pc):
        """(innermost region, outermost loop or its function) at an address, or None outside the program."""
        inside = [r for r in self.regions if r.lo <= pc <= r.hi]
        if not inside:
            return None
        inner = min(inside, key=lambda r: (r.hi - r.lo, not r.loop))
        loops = [r for r in inside if r.loop]
        if not loops:
            return inner, (inner.function, inner.lo, inner.hi)
        lo, hi, grown = inner.lo, inner.hi, True
        while grown:                                # loops can overlap without one holding the other
            near = [r for r in self.regions if r.loop and r.function == inner.function and r.lo <= hi and lo <= r.hi]
            now = min(r.lo for r in near), max(r.hi for r in near)
            grown, (lo, hi) = now != (lo, hi), now
        return inner, (inner.function, lo, hi)

    def analyse(self, r):
        if id(r) not in self.done:
            at = {x[1] for o in r.ops if (x := self.lines.find(o.addr))}
            # a remark is given at the loop's own line, which the back edge or the first instruction usually has
            words = [t for line, ok, t in self.remarks if line in at and not ok]
            self.done[id(r)] = pipeline.analyse(r, self.costs, words)
        return self.done[id(r)]


def _steps(rec, micros, threads, prog, slide):
    """Counted steps by thread, without those another program shared. The exact counts of each thread say when that happened."""
    by = defaultdict(list)
    for a, b, d in rec.steps(micros):
        if a.tid in threads and a.pcore and d["FIXED_INSTRUCTIONS"] > 0 and d["FIXED_CYCLES"] > 0:
            by[a.tid].append((a, b, d))
    dropped = total = 0
    for tid, steps in by.items():
        t = threads[tid]
        if t.cyc_e > 0.1 * t.cyc or not t.ins:
            continue
        want = t.cyc / t.ins
        cyc, ins = (sum(d[k] for _, _, d in steps) for k in ("FIXED_CYCLES", "FIXED_INSTRUCTIONS"))
        keep = sorted(steps, key=lambda s: s[2]["FIXED_CYCLES"] / s[2]["FIXED_INSTRUCTIONS"])
        total += len(keep)
        least = max(3, len(keep) * 0.6)
        while len(keep) > least and abs(cyc / ins / want - 1) > 0.03:
            d = keep.pop(0 if cyc / ins < want else -1)[2]
            cyc, ins, dropped = cyc - d["FIXED_CYCLES"], ins - d["FIXED_INSTRUCTIONS"], dropped + 1
        if keep and ins:                            # what still differs is other programs' cycles: the exact count decides
            for _, _, d in keep:
                d["FIXED_CYCLES"] *= want * ins / cyc
        by[tid] = keep
    groups, outside = {}, Group(("outside",))
    for tid, steps in by.items():
        mix = Counter()
        for a, b, d in steps:
            here = prog.find(b.pc - slide) if b.pc else None
            g = groups.setdefault(here[1], Group(here[1])) if here else outside
            if here:
                g.regions[id(here[0])] = (here[0], g.regions.get(id(here[0]), (0, 0))[1] + 1)
            g.counts.update(d)
            g.cycles += d["FIXED_CYCLES"]
            mix[g.key] += d["FIXED_CYCLES"]
        n = sum(mix.values())
        threads[tid].shares = {k: v / n for k, v in mix.items()}
    if outside.cycles:
        groups[outside.key] = outside
    return groups, dropped / total if total else 0


def _places(text, probe_lines):
    """What the address replay saw, by line: loads and stores, their bytes, and which level served them."""
    got = defaultdict(Counter)
    m = re.search(r"^@perf image (\d+)", text, re.M)
    for x in text.splitlines() if m else []:
        if x.startswith("@perf place"):
            v = list(map(int, x.split()[2:]))
            at = probe_lines.find(v[1] - 4 - int(m[1]))
            if at:
                got[at].update(dict(zip(("n", "l1", "l2", "false", "true", "forward", "writes", "atomics", "bytes", "seq"), v[2:])))
    return got


def places_in(text):
    return "@perf place" in text


def _explain(g, prog, places, costs, locks):
    """Split a group's cycles an instruction into causes."""
    ins, c = g.counts["FIXED_INSTRUCTIONS"], g.counts["FIXED_CYCLES"] / max(1, g.counts["FIXED_INSTRUCTIONS"])
    if g.key == ("outside",):
        return
    # each region's part in instructions: its samples are time, so divide by what an instruction of it costs
    rs = [(prog.analyse(r), n) for r, n in g.regions.values() if r.ops]
    rs = [(r, n) for r, n in rs if r.core > 0]
    if not rs or not ins:
        return
    work = [(r, n * len(r.ops) / r.core) for r, n in rs]
    whole = sum(w for _, w in work)
    core, ideal, volume, mine, instead = Counter(), 0.0, 0.0, set(), 0.0
    for r, w in work:
        k = w / whole / len(r.ops)
        for cause, v in r.parts.items():
            core[cause] += k * v
        ideal += k * (r.ideal if r.lanes > 1 else r.ideal / pipeline.width_free(r))
        instead += k * pipeline.remainder_cost(r, costs)
        volume += k * sum(pipeline.moved(o) for o in r.ops if "sp" not in o.mem)
        mine |= {x for o in r.ops if (x := prog.lines.find(o.addr))}
    base = sum(core.values())
    per = {k: v / ins for k, v in g.counts.items()}
    excess = c - base
    if excess < 0:                                  # the model is too slow here: keep its proportions, not its size
        core = Counter({k: v * c / base for k, v in core.items()})
        ideal, excess = ideal * c / base, 0.0
    split, ev = {k: v for k, v in core.items() if v > 0}, g.evidence
    # what each kind of wait could cost at most, from its count and its measured price. Waits overlap in this core, so when they come to
    # more than the time there is, each gets its part of it; when they come to less, the rest is unexplained.
    late = sum(w for r, w in work if pipeline.guesses_from_memory(r)) / whole
    wrong = costs["mispredict"] + late * costs["lat"]["load"]
    waits = Counter(branch=per["BRANCH_MISPRED_NONSPEC"] * wrong, tlb=per["L1D_TLB_MISS_NONSPEC"] * costs["tlb"] + per["L2_TLB_MISS_DATA"] * costs["walk"])
    seen = Counter()
    for at in mine:
        seen.update(places.get(at, {}))
    if seen["bytes"]:
        k = volume / seen["bytes"]                  # the replay ran the loop another number of times: compare by bytes
        l2, far = max(0, seen["l1"] - seen["l2"]) * k, seen["l2"] * k
        false, true = seen["false"] * k, seen["true"] * k
        waits["l1_miss"] = l2 * costs["l2"]
        waits["memory"] = far * costs["memory"]
        fight = 4 * max(costs["atomic_shared"], 40)         # a line another core holds: up to every core's turn with it
        waits["sharing"] += false * fight
        waits["sync" if locks or seen["atomics"] else "sharing"] += true * fight
        ev["memory"] = f"{1000 * far:.1f} lines from memory for every 1,000 instructions (replayed addresses)"
        ev["l1_miss"] = f"{1000 * l2:.1f} lines from the second cache for every 1,000 instructions (replayed addresses)"
        ev["sharing"] = f"{seen['false'] / max(1, seen['n']):.0%} of its loads and stores are to a line that cores keep taking from each other, at other bytes of it"
        ev["_far"] = far
    ev["branch"] = f"{1000 * per['BRANCH_MISPRED_NONSPEC']:.1f} mispredicted branches for every 1,000 instructions, at {wrong:.0f} cycles each"
    ev["tlb"] = f"{1000 * per['L1D_TLB_MISS_NONSPEC']:.1f} first-level and {1000 * per['L2_TLB_MISS_DATA']:.1f} second-level page-table misses for every 1,000 instructions"
    if not seen["bytes"]:                          # misses were counted, but nothing says which level served them
        waits["unknown"] = per["L1D_CACHE_MISS_LD_NONSPEC"] * costs["memory"]
    could = sum(waits.values())
    for cause, w in waits.items():
        if w and cause != "unknown":
            split[cause] = split.get(cause, 0) + w * min(1, excess / could)
    g.split = {k: v / c for k, v in split.items() if v / c > 0.0005}
    g.ideal, g.instead = ideal / c, instead / c


SAY = {
    "compute": ("useful work at the width of the core", "", ""),
    "scalar": ("work on one element at a time that could be vector", "Let the compiler vectorize it: remove what its report names, or work in fixed blocks and look for the exit after each block.",
               "One vector instruction does several of these."),
    "dependency": ("each step waits for the one before", "Keep several independent running results and combine them at the end, or restructure the chain.",
                   "The execution units sit idle while one long chain finishes."),
    "divide": ("dividing, which the core can't pipeline", "Multiply by a reciprocal worked out once, outside the loop, where the rounding allows it.", "A multiply is several times quicker and there are more units for it."),
    "store_order": ("loading what was only just stored", "Keep the value in a local variable instead of memory.", "A register is ready sooner than a store that has to be read back."),
    "branch": ("mispredicted branches", "Make the choice without a branch: a mask, a conditional move, or an index that moves on by 0 or 1; or sort the data first.", "The processor can't guess this branch from its past."),
    "tlb": ("looking up where pages are", "Put the data that is used together next to each other, so it covers fewer pages.", "It touches more pages than the processor keeps addresses for."),
    "l1_miss": ("waiting for the second cache", "Work on blocks that fit in the first cache, or make each element smaller.", "The data being reused is larger than the first cache."),
    "memory": ("waiting for main memory", "Go through the data in the order it is stored, or finish one block that fits in cache before the next.", "Lines are fetched from memory again and again."),
    "sharing": ("cores taking one cache line from each other", "Give each thread's data its own 128-byte line, or count locally and combine at the end.", "Different bytes, same line: only one core can hold it for writing."),
    "sync": ("locks and shared atomics", "Work out each thread's part privately and combine once at the end.", "The threads take turns instead of running together."),
    "imbalance": ("threads that finished early and waited", "Hand out small pieces of work as threads become free, instead of equal ranges at the start.", "Equal ranges here aren't equal work."),
    "occupancy": ("one thread running while others could", "Run more of the serial part in parallel.", "Cores stand idle during the serial part."),
}


def _advice(causes, ideal, detail, instead=0.0):
    out = []
    for c in causes:
        if c["id"] == "compute" or c["share"] < 0.05:
            continue
        _, do, because = SAY[c["id"]]
        s = c["share"]
        # at best nothing but the ideal work is left; at worst under half of this cause goes
        low, high = max(0.01, min(0.6 * ideal, 0.9 * (1 - s))), 1 - 0.4 * s
        if c["id"] == "divide" and instead:         # a remainder has no cheap reciprocal: the general replacement costs this much
            high = min(1.0, max(high, 1 - s + 1.2 * instead))
            do = "Avoid the division: a power of two and a mask, a multiply and a shift when the numbers are small, or one reciprocal in floating point."
        out.append({"cause": c["id"], "try": do, "predicted": {"low": round(low, 3), "high": round(high, 3)}, "why": because + (" " + detail[c["id"]] if c["id"] in detail else "")})
    return out[:3]


def _sure(s, b, prog, replay, rows):
    """The first sentence, when a function is one loop and the loop's own instructions account for its exact cycles; otherwise None."""
    prog = prog.result()
    at = _places(replay, source.Lines(b.tmp / "probe.dSYM"))
    whole = sum(v["n"] for v in at.values())
    for r in prog.regions:
        if r.loop and r.inner and r.function == s.function:
            mine = {x for o in r.ops if (x := prog.lines.find(o.addr))}
            if whole and sum(at[k]["n"] for k in mine if k in at) > 0.98 * whole:
                r = prog.analyse(r)
                best = min(rows, key=lambda x: x[3] + x[5])
                exact = (best[3] + best[5]) / (best[2] + best[4])
                cause, part = max(r.parts.items(), key=lambda x: x[1])
                if abs(exact / (r.core / len(r.ops)) - 1) < 0.05 and part > 0.6 * r.core:
                    return f"{s.function} spends most of its time on {SAY[cause][0]}."
    return None


def why(request) -> dict:
    s = source.subject(request)
    chip = chipcosts.chip()
    took, t0 = {}, time.perf_counter()

    def lap(k):
        nonlocal t0
        took[k], t0 = round(time.perf_counter() - t0, 2), time.perf_counter()
    if s.function is None and request.inputs:
        raise Refused("A program with a main takes no inputs here. Name a function to give it inputs.")
    with tempfile.TemporaryDirectory(prefix="perf-cpu-") as tmp:
        costs = chipcosts.costs()
        b = source.build(s, Path(tmp), chip)
        lap("build")
        caveats = []
        if s.function:
            if b.probe is None:
                raise Refused("It can't be watched while it runs. Give a file with a main.")
            replay = source.choose_inputs(s, b, request.inputs, chip)
            first = source.run(b, b.run, s.args("time", 0, 9), 15)
            rows = [list(map(int, x.split()[2:])) for x in first.splitlines() if x.startswith("@perf sample")]
            cyc = sorted((r[3] + r[5]) / r[0] for r in rows if r[3] > 9 * r[5]) or sorted((r[3] + r[5]) / r[0] for r in rows)
            metric = {"name": "one call", "unit": "cycles", "value": statistics.median(cyc), "low": cyc[0], "high": cyc[-1], "samples": len(cyc), "source": "measured"}
            args, micros = s.args("count", 450), 500
        else:
            first, args, micros = "", (), 1000
        lap("first run")
        with ThreadPoolExecutor(3) as ex:
            # the recorder needs over a second and a half to start the program; the replay is stopped after 0.7 s, so they don't meet
            probing = ex.submit(source.run, b, b.probe, (), 25) if not s.function and b.probe else None
            prog = ex.submit(Program, b, costs)
            plain = []                              # a program's run without the recorder fits in while the recording is read
            again = (lambda: plain.append(ex.submit(source.run, b, b.run, (), 20))) if not s.function else (lambda: None)

            def go(micros, then=lambda: None):
                return collect.record(source.sandboxed(b.tmp, b.run, *args), EVENTS, micros=micros, limit=20, cwd=b.tmp, ran=then)

            def poor(rec, micros):
                """Did a busy Mac's recorder lose most of the samples, or was the run too short for this rate?"""
                ts = _threads(rec.out)[0]
                cpu = sum(t.cpu for t in ts.values()) if ts else 4e8
                mine = {*ts} or {int(x.split()[2]) for x in rec.out.splitlines() if x.startswith("@perf phase")}
                return bool(mine) and sum(x.tid in mine for x in rec.samples) < max(60, 0.15 * cpu / 1000 / micros)
            sure = ex.submit(_sure, s, b, prog, replay, rows) if s.function else None
            if sure:
                sure.add_done_callback(lambda f: f.exception() or f.result() and request.early(f.result()))
            rec = go(micros, again)
            if not s.function and not _threads(rec.out)[0]:
                source.run(b, b.run, (), 20)        # says why, when it crashed
                raise Refused("The program ended without returning from main, so its threads weren't counted.")
            if poor(rec, micros):
                micros = 250
                rec = go(micros)
                if poor(rec, micros):
                    caveats.append("The recorder caught few samples, twice: the program is very short or the Mac is too busy. Run it again before relying on this.")
            lap("record")
            prog = prog.result()
            try:
                replay = probing.result() if probing else (replay if s.function else "")
            except Refused:
                replay = ""
            if not places_in(replay):
                caveats.append("Its addresses couldn't be replayed, so cache misses aren't split by level.")
        lap("replay")
        places = _places(replay, source.Lines(b.tmp / "probe.dSYM")) if replay else {}
        if s.function:
            m = re.search(r"^@perf phase (.*)$", rec.out, re.M)
            if not m:
                raise Refused("The recorded run printed no counts.")
            v = list(map(int, m[1].split()))
            slide = int(re.search(r"^@perf image (\d+)", rec.out, re.M)[1])
            mine = [x for x in rec.samples if x.tid == v[0]]
            span = (mine[0].t, mine[-1].t) if mine else (0, 1)
            threads = {v[0]: Thread(v[0], *span, span[1] - span[0], v[2] + v[4], v[3] + v[5], v[5], v[4])}
        else:
            threads, slide = _threads(rec.out)
            ts, _ = _threads(plain[0].result())
            both = sorted((max(t.end for t in x.values()) - min(t.start for t in x.values())) / 1e9 for x in (threads, ts) if x)
            metric = {"name": "the whole run", "unit": "seconds", "value": sum(both) / 2, "low": both[0], "high": both[-1], "samples": len(both), "source": "measured"}
        groups, dropped = _steps(rec, micros, threads, prog, slide)
        last = {}
        for x in rec.samples:
            if x.tid in threads:
                t = threads[x.tid]
                t.seen[x.core, x.pcore] += 1
                t.moved += x.tid in last and last[x.tid] != x.core
                last[x.tid] = x.core
        locks = sum(t.locks for t in threads.values()) > 100
        for g in groups.values():
            _explain(g, prog, places, costs, locks)
        out = _record(s, b, chip, costs, metric, threads, groups, prog, rec, slide, caveats, dropped, locks, request.threads is not None)
        lap("work out")
        out["target"]["took"] = took
        return out


def _per_thread(t, groups, costs, locks):
    """One thread's time on a core, by cause, in ns. What no cause covers is `unexplained`."""
    got = Counter(sync=t.lock_wall)
    inside = {k: v for k, v in t.shares.items() if k != ("outside",)}
    outside = t.shares.get(("outside",), 0)
    on, whole = max(0.0, t.cpu - t.lock_cpu), sum(inside.values()) + outside or 1
    if locks and t.locks and t.cyc:
        # samples in the system's code, beyond the waits already timed: the locks' own, up to what so many of them can cost
        there = max(0.0, t.cpu * outside / whole - t.lock_cpu)
        most = t.locks * (costs["lock"] + 4 * costs["atomic_shared"]) * t.cpu / t.cyc
        quick = min(on, max(min(there, most), min(on * 0.9, (t.locks - t.waits) * costs["lock"] * t.cpu / t.cyc)))
        got["sync"] += quick
        on -= quick
        outside = max(0.0, there - most) / t.cpu if t.cpu else 0
        whole = sum(inside.values()) + outside or 1
    left = on
    for k, v in inside.items():
        for cause, x in groups[k].split.items():
            got[cause] += on * v / whole * x
            left -= on * v / whole * x
    got["unexplained"] += max(0.0, left)
    return got


def _record(s, b, chip, costs, metric, threads, groups, prog, rec, slide, caveats, dropped, locks, threads_asked=False):
    start, end = min(t.start for t in threads.values()), max(t.end for t in threads.values())
    order = sorted(threads.values(), key=lambda t: t.start)
    main, workers = order[0], order[1:]
    per = {t.tid: _per_thread(t, groups, costs, locks) for t in order}
    waits, total, evidence = Counter(), Counter(), {}
    lost = 0.0
    if workers:
        marks = sorted([(t.start, 1) for t in workers] + [(t.end, -1) for t in workers])
        live = peak = 0
        for _, d in marks:
            live += d
            peak = max(peak, live)
        if main.cpu > 0.5 * (end - start):
            peak += 1
        first, last = min(t.start for t in workers), max(t.end for t in workers)
        for t in order:
            total.update(per[t.tid])
            if t is not main:
                lost += max(0.0, (t.end - t.start) - t.cpu - (t.lock_wall - t.lock_cpu) - t.join)
        parallel = sum(t.end - t.start for t in workers)
        idle = max(0.0, min(peak, len(workers)) * (last - first) - parallel)
        if len(workers) <= peak and idle and any(t.cyc for t in workers):
            # only what the work itself explains is imbalance; a thread that the system held back or put on a slow core finishes late too
            need = [undisturbed(t) for t in workers]
            uneven = (max(need) * len(need) - sum(need)) * sum(t.cpu for t in workers) / max(1, sum(t.cyc for t in workers))
            uneven += sum(max(t.lock_wall - t.lock_cpu for t in workers) - (t.lock_wall - t.lock_cpu) for t in workers)
            lost += max(0.0, idle - uneven)
            idle = min(idle, uneven)
        serial = max(0.0, (end - start) - (last - first)) * (peak - 1)
        waits["imbalance"], waits["occupancy"] = idle, serial
        ends = sorted((t.end - first) / 1e6 for t in workers)
        evidence["imbalance"] = f"the first thread was done after {ends[0]:.0f} ms and the last after {ends[-1]:.0f} ms"
        evidence["occupancy"] = f"{serial / max(1, peak - 1) / 1e6:.0f} ms ran on one thread"
        if lost > 0.05 * parallel:
            caveats.append(f"Other programs or the system held the threads back for {lost / parallel:.0%} of their time. That time is left out.")
    else:
        total.update(per[main.tid])
        lost = max(0.0, (end - start) - main.cpu)
        if not s.function and lost > 0.05 * (end - start):
            caveats.append(f"It was not on a core for {lost / (end - start):.0%} of the run (other programs, or waiting for input). That time is left out.")
    total.update(waits)
    whole = sum(total.values()) or 1
    share = {k: v / whole for k, v in total.items()}
    unexplained = share.pop("unexplained", 0.0)
    tiny = sum(v for v in share.values() if v < 0.005)
    share = {k: v for k, v in share.items() if v >= 0.005}
    unexplained += tiny
    cycles = sum(g.cycles for g in groups.values()) or 1
    if locks:
        evidence["sync"] = (f"{sum(t.locks for t in order):,} locks, {sum(t.waits for t in order):,} of them taken by another thread at the time; "
                            f"{sum(t.lock_wall for t in order) / 1e6:.0f} ms spent waiting")
    else:
        evidence["sync"] = "atomic updates of a line that other cores were updating too"
    for g in sorted(groups.values(), key=lambda g: -g.cycles):
        for k, v in g.evidence.items():
            if g.split.get(k, 0) > 0.005:
                evidence.setdefault(k, v)
    detail = {}
    for g in sorted(groups.values(), key=lambda g: -g.cycles):
        for r, _ in g.regions.values():
            r = prog.done.get(id(r))
            if r and r.reason:
                detail.setdefault("scalar", f"The compiler says: {r.reason}.")
            if r and r.lanes > 1:
                evidence.setdefault("scalar", f"the loop's arithmetic is on single elements; a vector holds {r.lanes}")
    source_of = {"branch": "sampled", "tlb": "sampled", "l1_miss": "simulated", "memory": "simulated", "sharing": "simulated", "imbalance": "measured", "occupancy": "measured",
                 "sync": "measured" if locks else "simulated"}
    causes = [{"id": k, "share": round(v, 4), "source": source_of.get(k, "modelled"), "detail": SAY[k][0],
               "evidence": evidence.get(k) or f"the loop's instructions, with latencies and widths measured on this chip ({whole and share[k]:.0%} of the time)"}
              for k, v in sorted(share.items(), key=lambda x: -x[1])]
    unexplained = round(max(0.0, 1 - sum(c["share"] for c in causes)), 4)
    on = sum(sum(per[t.tid].values()) for t in order)
    ideal = sum(g.ideal * g.cycles / cycles for g in groups.values()) * (on - sum(t.lock_wall for t in order)) / whole
    ideal = min(1.0, max(0.0, ideal))
    lines, units, spans, moves = Counter(), [], [], []
    owner = {}
    for x in rec.samples:
        if x.tid in threads and x.pc:
            at = prog.lines.find(x.pc - slide)
            here = prog.find(x.pc - slide)
            if at and here and at[0] == s.path.name:
                lines[at] += 1
                owner.setdefault(at, here[1])
    n = sum(1 for x in rec.samples if x.tid in threads) or 1

    def small(split):
        full = sum(split.values()) or 1
        return [{"id": k, "share": round(v / full, 3)} for k, v in sorted(split.items(), key=lambda x: -x[1]) if k != "unexplained" and v / full >= 0.01]

    def own(split):
        return [{"id": k, "share": round(min(1.0, v), 3)} for k, v in sorted(split.items(), key=lambda x: -x[1]) if v >= 0.01]
    shown = [{"file": at[0], "line": at[1], "share": round(c / n, 4), "causes": own(groups[owner[at]].split) if owner[at] in groups else [], "source": "sampled"} for at, c in lines.most_common(12) if c / n >= 0.01]
    run = max(1, end - start)
    if s.function is None:
        cores = Counter()
        for t in order:
            cores.update(t.seen)
        for (c, p), k in sorted(cores.items()):
            units.append({"id": f"core {c}", "kind": "performance core" if p else "efficiency core", "parent": None, "busy": round(min(1.0, k / max(1, sum(cores.values())) * sum(t.cpu for t in order) / run), 4),
                          "share": round(k / sum(cores.values()), 4), "causes": [], "source": "sampled"})
        allcpu = sum(t.cpu for t in order) or 1
        for i, t in enumerate(order):
            ident = "main" if t is main else f"thread {i}"
            units.append({"id": ident, "kind": "thread", "parent": None, "busy": round(min(1.0, t.cpu / run), 4), "share": round(t.cpu / allcpu, 4), "causes": small(per[t.tid]), "source": "sampled",
                          "cores": [{"core": f"core {c}", "share": round(k / sum(t.seen.values()), 3)} for (c, p), k in t.seen.most_common()], "moved": t.moved})
            edge = t.start
            for kind, a, z in sorted(t.spans, key=lambda x: x[2] - x[1])[-60:]:
                if z - a > run / 2000:
                    spans.append({"unit": ident, "name": "waiting for a lock" if kind == "l" else "waiting for a thread", "start": round((a - start) / 1e9, 6), "end": round((z - start) / 1e9, 6),
                                  "cause": "sync" if kind == "l" else None, "source": "measured"})
            spans.append({"unit": ident, "name": "running", "start": round((edge - start) / 1e9, 6), "end": round((t.end - start) / 1e9, 6), "cause": None, "source": "measured"})
            if workers and t is not main and last - t.end > run / 200:
                spans.append({"unit": ident, "name": "finished, others still running", "start": round((t.end - start) / 1e9, 6), "end": round((last - start) / 1e9, 6), "cause": "imbalance", "source": "measured"})
        spans.sort(key=lambda x: (x["start"], x["end"]))
        far = sum(g.evidence.get("_far", 0) * g.counts["FIXED_INSTRUCTIONS"] / max(1, g.cycles) * g.cycles / cycles for g in groups.values()) * sum(t.cyc for t in order) * chip["line"]
        ghz = sum(t.cyc for t in order) / allcpu
        most = chip["line"] / min(costs["line_read"]["memory"], costs["line_read"]["memory4"] / min(4, chip["p"])) * max(ghz, 1) * 1e9
        if far > 1e6:
            rate = far / (run / 1e9)
            units.append({"id": "memory", "kind": "memory", "parent": None, "busy": round(min(1.0, rate / most), 4), "share": 0.0, "causes": [], "source": "simulated"})
            moves.append({"from": "memory", "to": units[0]["id"] if len(cores) == 1 else max((u for u in units if "core" in u["kind"]), key=lambda u: u["share"])["id"], "bytes": int(far), "busy": round(min(1.0, rate / most), 4),
                          "limit": int(most), "source": "simulated"})
            if len(cores) > 1:
                caveats.append("Memory traffic is a total for all cores; it is shown against the busiest one.")
        on_e = sum(t.cyc_e for t in order) / max(1, sum(t.cyc for t in order))
        if on_e > 0.05:
            caveats.append(f"{on_e:.0%} of the cycles ran on efficiency cores, which are slower. The causes come from the performance cores.")
        jumps = sum(t.moved for t in order)
        if jumps > 10 * len(order):
            caveats.append(f"The system moved the threads between cores {jumps} times.")
    if threads_asked:
        caveats.append("The number of threads can't be set here: the program decides it, and a function runs on one.")
    if s.made_up:
        caveats.insert(0, "Made up here: " + "; ".join(s.made_up) + ". Other sizes or values can have another cause.")
    if s.function and not s.given:
        caveats.append("The sizes were chosen to fit in the first cache, so this doesn't show what larger data costs.")
    if dropped > 0.1:
        caveats.append(f"{dropped:.0%} of the counter samples were left out because another program had used the core in between.")
    load = os.getloadavg()[0]
    if load > chip["p"] + chip["e"]:
        caveats.append(f"The Mac was busy (load {load:.0f} on {chip['p'] + chip['e']} cores).")
    if unexplained > 0.05:
        away = sum(g.cycles for k, g in groups.items() if k == ("outside",)) / cycles
        caveats.append(f"{unexplained:.0%} of the time isn't explained" + (f"; {away:.0%} was in system libraries or the kernel." if away > 0.03 else "."))
    main_id = causes[0]["id"] if causes else None
    name = s.function or s.path.name
    where = f" (line {shown[0]['line']})" if shown else ""
    if not causes or causes[0]["share"] <= unexplained:
        answer = f"Most of {name}'s time isn't explained by what can be measured here."
    elif main_id == "compute":
        answer = f"{name} is mostly doing useful work{where}: {causes[0]['share']:.0%} of the time is at the core's own width."
    else:
        answer = f"{name} spends {causes[0]['share']:.0%} of its time on {SAY[main_id][0]}{where}."
    limit = {"value": metric["value"] * ideal, "unit": metric["unit"], "reason": "the same work with full vectors, no waiting, and data in the first cache", "source": "modelled"} if ideal > 0 else None
    return {"format": 1, "backend": "cpu", "target": {"name": chip["name"], "detail": f"macOS {chip['os']}, {s.compiler} {' '.join(s.flags)}"},
            "subject": {"file": str(s.path), "function": s.function or "main", "digest": s.digest},
            "workload": {"inputs": {p.name: p.value if p.role == "scalar" and p.kind in "fd" else int(p.value) for p in s.params}, "generated": bool(s.made_up)},
            "metric": metric, "limit": limit, "causes": causes, "unexplained": unexplained, "units": units, "lines": shown, "advice": _advice(causes, ideal, detail, sum(g.instead * g.cycles / cycles for g in groups.values())), "moves": moves, "spans": spans,
            "caveats": caveats, "answer": answer}


def prove(slow, fixed, case, pairs=7) -> dict:
    """New cost over old, the two run in turn. One thread is compared by exact cycles, several by time."""
    from backends import Request
    chip = chipcosts.chip()
    with tempfile.TemporaryDirectory(prefix="perf-ab-") as tmp:
        built = []
        for i, f in enumerate((slow, fixed)):
            d = Path(tmp) / str(i)
            d.mkdir()
            s = source.subject(Request(path=Path(f), function=case.get("function")))
            built.append((s, source.build(s, d, chip, probe=i == 0 and bool(s.function))))
        s0, b0 = built[0]
        if s0.function:
            source.choose_inputs(s0, b0, case.get("inputs") or {}, chip)
            if [(p.name, p.type) for p in s0.params] != [(p.name, p.type) for p in built[1][0].params]:
                raise Refused("The two versions take different arguments, so they can't be compared.")

        def cost(s, b):
            if s.function:
                rows = [list(map(int, x.split()[2:])) for x in source.run(b, b.run, s0.args("time", 0, 5)).splitlines() if x.startswith("@perf sample")]
                return min((r[3] + r[5]) / r[0] for r in rows)
            ts, _ = _threads(source.run(b, b.run, (), 20))
            return next(iter(ts.values())).cyc if len(ts) == 1 else max(t.end for t in ts.values()) - min(t.start for t in ts.values())
        ratios = []
        for i in range(pairs):
            got = [0, 0]
            for k in (0, 1) if i % 2 == 0 else (1, 0):
                got[k] = cost(*built[k])
            ratios.append(got[1] / got[0])
    ratios.sort()
    return {"ratio": statistics.median(ratios), "low": ratios[1], "high": ratios[-2], "pairs": pairs}
