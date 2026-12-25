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
from dataclasses import dataclass, field, replace
from pathlib import Path

import collect
import costs as chipcosts
import energy
import joules
import pipeline
import source
import spend
from source import Refused

EVENTS = ("BRANCH_MISPRED_NONSPEC", "L1D_CACHE_MISS_LD_NONSPEC", "L1D_TLB_MISS_NONSPEC", "L2_TLB_MISS_DATA", "MAP_DISPATCH_BUBBLE", "L1D_CACHE_MISS_LD", "MAP_REWIND")
ORDER = ("compute", "scalar", "dependency", "divide", "store_order", "branch", "frontend", "tlb", "l1_miss", "memory", "sharing", "sync", "system", "imbalance", "occupancy")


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
    kernel: float = 0           # ns inside the system, of `cpu`
    faults: int = 0             # pages the whole program was given on first use
    spans: list = field(default_factory=list)
    shares: dict = field(default_factory=dict)      # region -> part of its time on a core
    seen: Counter = field(default_factory=Counter)  # core -> samples
    moved: int = 0
    name: str = ""


class Small(Refused):
    """The program ran, but the function took too little of it to be explained there."""
    seconds, samples = 0.0, 0


ENOUGH = 40         # samples, for a time that was only sampled to be told


def _only(s, prog, threads, groups, rec, slide):
    """What belongs to one function of a whole program's run: its own code and what the compiler merged into it, in every thread, from every
    caller. Returns the threads with that part of their time, its groups and samples, and its part of the run's time on a core."""
    own = {k: g for k, g in groups.items() if k[0] == s.symbol or k[0].startswith(s.symbol + ".")}
    samples = [x for x in rec.samples if x.tid in threads and x.pc and (at := prog.find(x.pc - slide)) and at[1] in own]
    whole, kept = sum(t.cpu for t in threads.values()) or 1, {}
    for tid, t in threads.items():
        p = sum(v for k, v in t.shares.items() if k in own)
        if p:
            n = replace(t, shares={k: v / p for k, v in t.shares.items() if k in own}, lock_wall=0, lock_cpu=0, locks=0, waits=0, join=0, kernel=0, spans=[], seen=Counter(), moved=0,
                        **{k: getattr(t, k) * p for k in ("cpu", "ins", "cyc", "cyc_e", "ins_e")})
            n.seen.update((x.core, x.pcore) for x in samples if x.tid == tid)
            kept[tid] = n
    part = sum(t.cpu for t in kept.values()) / whole
    if len(samples) < ENOUGH:
        err = Small("the program's own run never got to it" if not samples else f"it takes only {part:.1%} of the program's own run")
        err.seconds, err.samples = sum(t.cpu for t in kept.values()) / 1e9, len(samples)
        raise err
    return kept, own, replace(rec, samples=samples), part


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
    steps: int = 0
    entered: int = 0            # steps that began in another group
    unchecked: float = 0        # part of its samples that don't fit the thread's exact counts, so nothing is said about it


def _threads(out):
    ts = {}
    for x in out.splitlines():
        p = x.split()
        if x.startswith("@perf thread"):
            v = list(map(int, p[2:]))
            ts[v[0]] = Thread(v[0], v[1], v[2], v[3], v[4] + v[6], v[5] + v[7], v[7], v[6], v[8], v[9], v[10], v[11], v[12], *v[13:14])
        elif x.startswith("@perf span") and int(p[2]) in ts:
            ts[int(p[2])].spans.append((p[3], int(p[4]), int(p[5])))
    m = re.search(r"^@perf faults (\d+)", out, re.M)
    for t in ts.values():
        t.faults = int(m[1]) if m else 0
    m = re.search(r"^@perf image (\d+)", out, re.M)
    return ts, int(m[1]) if m else 0


class Program:
    """The code that ran: its regions by address, and its lines."""

    def __init__(self, built, costs):
        ops = pipeline.disassemble(built.run)
        self.lines = source.Lines(built.tmp / "run.dSYM")
        self.ops, self.regions = ops, []
        for f, o in ops.items():
            if o and not f.startswith(("perf_", "__", "0x")):
                self.regions += pipeline.regions(f, o)
        self.costs, self.remarks = costs, built.remarks
        self.done, self.beside = {}, {}

    def find(self, pc):
        """(innermost region, outermost loop or its function) at an address, or None outside the program."""
        inside = [r for r in self.regions if r.lo <= pc <= r.hi]
        if not inside:
            return None
        inner = min(inside, key=lambda r: (r.hi - r.lo, not r.loop))
        loops = [r for r in inside if r.loop]
        if not loops:
            key = inner.function, inner.lo, inner.hi
            return inner, self.beside.get(key, key)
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

    def apart(self, r):
        """A function's code outside its loops, as if no call waited for the one before."""
        if ("apart", id(r)) not in self.done:
            self.done["apart", id(r)] = pipeline.analyse(replace(r), self.costs, again=False)
        return self.done["apart", id(r)]


def _recorders(rec, threads, plain) -> float:
    """Instructions the recorder adds with each sample, inside the system but in this thread's counts: what it ran with the recorder beyond the
    `plain` run before. In code that waits for memory they are a good part of all there are. Only for one thread: several that wait for one
    another don't run the same number twice."""
    if not plain or len(threads) != 1:
        return 0.0
    t = next(iter(threads.values()))
    n = sum(x.tid == t.tid for x in rec.samples)
    return max(0.0, t.ins - plain) / n if n else 0.0


def _steps(rec, micros, threads, prog, slide, extra=0.0):
    """Counted steps by thread, without those another program shared. The exact counts of each thread say when that happened. Where the steps
    still don't fit them, or can't be compared, that part of the time is `unchecked`. `extra` instructions of each step are the recorder's."""
    by = defaultdict(list)
    for a, b, d in rec.steps(micros):
        if a.tid in threads and a.pcore and d["FIXED_INSTRUCTIONS"] > 0 and d["FIXED_CYCLES"] > 0:
            d["FIXED_INSTRUCTIONS"] = max(0.1 * d["FIXED_INSTRUCTIONS"], d["FIXED_INSTRUCTIONS"] - extra)
            by[a.tid].append((a, b, d))
    dropped, total, doubt = 0, 0, {}
    for tid, steps in by.items():
        t = threads[tid]
        fast = t.ins - t.ins_e                      # the steps are from performance cores, and the system counts those apart
        if fast < 0.1 * t.ins or not t.ins:
            doubt[tid] = 1.0                        # hardly any of it ran where the steps are from
            continue
        want = (t.cyc - t.cyc_e) / max(0.1 * fast, fast - extra * sum(x.tid == tid and x.pcore for x in rec.samples) if extra else fast)
        cyc, ins = (sum(d[k] for _, _, d in steps) for k in ("FIXED_CYCLES", "FIXED_INSTRUCTIONS"))
        keep = sorted(steps, key=lambda s: s[2]["FIXED_CYCLES"] / s[2]["FIXED_INSTRUCTIONS"])
        total += len(keep)
        least = max(3, len(keep) * 0.6)
        while len(keep) > least and abs(cyc / ins / want - 1) > 0.03:
            d = keep.pop(0 if cyc / ins < want else -1)[2]
            cyc, ins, dropped = cyc - d["FIXED_CYCLES"], ins - d["FIXED_INSTRUCTIONS"], dropped + 1
        if keep and ins:                            # what still differs is other programs' cycles: the exact count decides how long it took,
            odd = 1 - min(cyc / ins / want, want * ins / cyc)       # but the other counts of those steps can't be put right
            doubt[tid] = odd if odd > 0.03 else 0.0
            for _, _, d in keep:
                d["FIXED_CYCLES"] *= want * ins / cyc
        by[tid] = keep
    prog.beside = _beside([here for steps in by.values() for _, b, _ in steps if b.pc and (here := prog.find(b.pc - slide))])
    groups, outside = {}, Group(("outside",))
    for tid, steps in by.items():
        mix = Counter()
        for a, b, d in steps:
            here = prog.find(b.pc - slide) if b.pc else None
            g = groups.setdefault(here[1], Group(here[1])) if here else outside
            if here and (here[0].loop or here[0].lo == here[1][1]):
                g.regions[id(here[0])] = (here[0], g.regions.get(id(here[0]), (0, 0))[1] + 1)
            g.counts.update(d)
            before = prog.find(a.pc - slide) if a.pc else None
            g.steps, g.entered = g.steps + 1, g.entered + ((before[1] if before else outside.key) != g.key)
            g.cycles += d["FIXED_CYCLES"]
            g.unchecked += d["FIXED_CYCLES"] * doubt[tid]
            mix[g.key] += d["FIXED_CYCLES"]
        n = sum(mix.values())
        threads[tid].shares = {k: v / n for k, v in mix.items()}
    if outside.cycles:
        groups[outside.key] = outside
    for g in groups.values():
        g.unchecked /= g.cycles
    return groups, dropped / total if total else 0


def _beside(found) -> dict:
    """A function's few instructions around its only loop, as keys of groups: {theirs: the loop's}. One pass over them is far shorter than a step, so
    a step that ends there, often in a wait for what the loop loaded last, has counted the loop."""
    loops, out = defaultdict(set), {}
    for r, key in found:
        if r.loop:
            loops[r.function].add((key, len(r.ops)))
    for r, key in found:
        if not r.loop and len({k for k, _ in loops[r.function]}) == 1 and len(r.ops) <= max(n for _, n in loops[r.function]) and not any(o.name in ("bl", "blr") for o in r.ops):
            out[key] = next(iter(loops[r.function]))[0]
    return out


def _unblend(groups, prog, places, each):
    """Loops that take turns faster than the samples come all get the same counts: each step went through all of them, so its cycles an
    instruction are the average of them all. How long each took is still sampled. How many instructions each ran is known too: its turns, from the
    bytes the replay saw at its lines. That is only used when it adds up to the `each` instructions a call took; otherwise nothing changes."""
    total = sum(g.steps for g in groups.values()) or 1
    loops = [g for g in groups.values() if g.key != ("outside",) and g.steps > 0.02 * total]
    # were the samples independent of one another, a step would begin in another group as often as the others have the time
    if len(loops) < 2 or not each or any(g.entered < 0.5 * g.steps * (1 - g.steps / total) for g in loops):
        return
    ran, taken = {}, set()
    for g in loops:
        r = max(g.regions.values(), key=lambda x: x[1], default=(None, 0))[0]
        moved = sum(map(pipeline.moved, r.ops)) if r and r.loop and r.inner else 0
        lines = {x for o in r.ops if o.mem and (x := prog.lines.find(o.addr))} if moved else set()
        there = sum(places[x]["bytes"] for x in lines if x in places)
        if not there or lines & taken:
            return
        taken |= lines
        ran[g.key] = there / moved * len(r.ops) / REPLAYED
    whole = sum(ran.values())
    if abs(whole / each - 1) > 0.05:
        return
    ins, cyc, cycles = (sum(f(g) for g in loops) for f in (lambda g: g.counts["FIXED_INSTRUCTIONS"], lambda g: g.counts["FIXED_CYCLES"], lambda g: g.cycles))
    both = Counter()
    for g in loops:
        both.update(g.counts)
    for g in loops:
        part = ran[g.key] / whole
        g.counts = Counter({k: v * part for k, v in both.items()})          # a miss or a wrong guess can't be told apart by loop: all get the average
        g.counts["FIXED_INSTRUCTIONS"], g.counts["FIXED_CYCLES"] = ins * part, cyc * g.cycles / cycles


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
                if 2 * v[8] < v[2]:
                    got[at]["read1"] += v[3]
    return got


def _missed(groups, prog, places, threads, within=None):
    """The costly lines whose loads and stores the replay didn't get to, or hardly: what it saw elsewhere says nothing about them.
    `within` keeps to one function's own code."""
    cycles, sampled = sum(g.cycles for g in groups.values()) or 1, sum(g.counts["FIXED_INSTRUCTIONS"] for g in groups.values()) or 1
    ran, out = sum(t.ins for t in threads.values()), set()
    for g in groups.values():
        if g.key == ("outside",) or within and g.key[0] != within and not g.key[0].startswith(within + "."):
            continue
        rs = [(prog.analyse(r), n) for r, n in g.regions.values() if r.ops]
        whole, work = sum(n for _, n in rs) or 1, sum(n * len(r.ops) / r.core for r, n in rs if r.core) or 1
        for r, n in rs:
            mem = [o for o in r.ops if o.kind in ("load", "store", "atomic") and "sp" not in o.mem and "r29" not in pipeline._regs(o.mem)]
            if not mem or not r.core or n / whole * g.cycles / cycles < 0.05:
                continue
            lines = {x for o in mem if (x := prog.lines.find(o.addr))}
            seen = sum(places[x]["n"] for x in lines if x in places)
            did = ran * g.counts["FIXED_INSTRUCTIONS"] / sampled * (n * len(r.ops) / r.core / work) * len(mem) / len(r.ops)
            if seen < 20000 and did > 20 * seen:
                out |= lines
    return out


def _explain(g, prog, places, costs, locks, missed=()):
    """Split a group's cycles an instruction into causes. `missed` are lines the replay didn't get to."""
    ins, c = g.counts["FIXED_INSTRUCTIONS"], g.counts["FIXED_CYCLES"] / max(1, g.counts["FIXED_INSTRUCTIONS"])
    if g.key == ("outside",):
        return
    # each region's part in instructions: its samples are time, so divide by what an instruction of it costs
    rs = [(prog.analyse(r), n) for r, n in g.regions.values() if r.ops]
    rs = [(r, n) for r, n in rs if r.core > 0]
    if not rs or not ins:
        return
    if any(not r.loop for r, _ in rs):                  # whether one call waits for the last isn't in the function's code: take what fits the time better
        def each(rs):
            return sum(n for _, n in rs) / sum(n * len(r.ops) / r.core for r, n in rs)
        free = [(r if r.loop else prog.apart(r), n) for r, n in rs]
        if abs(c - each(free)) < abs(c - each(rs)):
            rs = free
    work = [(r, n * len(r.ops) / r.core) for r, n in rs]
    whole = sum(w for _, w in work)
    core, ideal, volume, blind, instead, soft, seen = Counter(), 0.0, 0.0, 0.0, 0.0, 0.0, Counter()
    for r, w in work:
        k = w / whole / len(r.ops)
        for cause, v in r.parts.items():
            core[cause] += k * v
        ideal += k * pipeline.least(r, costs)
        soft += k * r.soft
        instead += k * pipeline.remainder_cost(r, costs)
        # what the replay saw at this loop's own lines, for each instruction here. It ran the loop another number of times, so compare by
        # bytes. A loop it didn't get to has no rate: another loop's would be wrong
        moved, lines, there = k * sum(pipeline.moved(o) for o in r.ops if "sp" not in o.mem), {x for o in r.ops if (x := prog.lines.find(o.addr))}, Counter()
        for at in lines:
            there.update(places.get(at, {}))
        volume += moved
        if moved and (lines & set(missed) or not there["bytes"]):
            blind += moved
        elif moved:
            for key, v in there.items():
                seen[key] += v * moved / there["bytes"]
    base = sum(core.values())
    per = {k: v / ins for k, v in g.counts.items()}
    ev = g.evidence
    # what each kind of wait could cost at most, from its count and its measured price. Waits overlap in this core, so when they come to
    # more than the time there is, each gets its part of it; when they come to less, the rest is unexplained.
    late = sum(w for r, w in work if pipeline.guesses_from_memory(r)) / whole
    wrong = costs["mispredict"] + late * costs["lat"]["load"]
    # the second level's counter has no form for finished instructions only: it also counts what the core fetched after a wrong guess and threw
    # away, which nobody waited for. A finished access that missed there also missed in the first level, so there are no more of them than that
    near, walks = per["L1D_TLB_MISS_NONSPEC"] * costs["tlb"], min(per["L2_TLB_MISS_DATA"], per["L1D_TLB_MISS_NONSPEC"]) * costs["walk"]
    # undoing a wrong guess takes longer the more had been started after it. The price has the few cycles of a loop with little under way in it;
    # what the counter saw beyond those is added
    undo = max(0.0, per["MAP_REWIND"] - per["BRANCH_MISPRED_NONSPEC"] * costs["rewind"]) if "rewind" in costs else 0.0
    waits = Counter(branch=per["BRANCH_MISPRED_NONSPEC"] * wrong + undo, tlb=near + walks)
    spread = ev["_spread"] = dict(chipcosts.SPREAD, tlb=(near * chipcosts.SPREAD["tlb"] + walks * chipcosts.SPREAD["walk"]) / (near + walks) if near + walks else 0.0)
    # cycles in which the front end had nothing to hand on, beyond those that follow a wrong guess
    waits["frontend"] = max(0.0, per["MAP_DISPATCH_BUBBLE"] - per["BRANCH_MISPRED_NONSPEC"] * costs.get("refill", costs["mispredict"]))
    ev["frontend"] = f"{1000 * waits['frontend']:.0f} cycles for every 1,000 instructions in which no instruction arrived, though the branches were guessed right"
    if seen["bytes"]:
        l2, far, false, true = max(0, seen["l1"] - seen["l2"]), seen["l2"], seen["false"], seen["true"]
        # the replay has no prefetcher. The counter says how many loads really found their line missing; the others never waited
        reads = seen["read1"]
        if reads > per["L1D_CACHE_MISS_LD_NONSPEC"]:
            late = (l2 + far - reads + per["L1D_CACHE_MISS_LD_NONSPEC"]) / (l2 + far)
            l2, far = l2 * late, far * late
        waits["l1_miss"] = l2 * costs["l2"]
        waits["memory"] = far * costs["memory"]
        fight = 4 * max(costs["atomic_shared"], 40)         # a line another core holds: up to every core's turn with it
        waits["sharing"] += false * fight
        waits["sync" if locks or seen["atomics"] else "sharing"] += true * fight
        ev["memory"] = f"{1000 * far:.1f} lines from memory for every 1,000 instructions (replayed addresses)"
        ev["l1_miss"] = f"{1000 * l2:.1f} lines from the second cache for every 1,000 instructions (replayed addresses)"
        ev["sharing"] = f"{seen['false'] / (seen['n'] or 1):.0%} of its loads and stores are to a line that cores keep taking from each other, at other bytes of it"
        ev["_far"], ev["_l2"] = far, l2
    ev["branch"] = f"{1000 * per['BRANCH_MISPRED_NONSPEC']:.1f} mispredicted branches for every 1,000 instructions, at {wrong:.0f} cycles each"
    ev["tlb"] = f"{1000 * per['L1D_TLB_MISS_NONSPEC']:.1f} first-level and {1000 * min(per['L2_TLB_MISS_DATA'], per['L1D_TLB_MISS_NONSPEC']):.1f} second-level page-table misses for every 1,000 instructions"
    if not seen["bytes"] or blind > 0.05 * volume:  # misses were counted, but nothing says which level served them
        waits["unknown"] = max(0.0, per["L1D_CACHE_MISS_LD_NONSPEC"] - seen["read1"]) * costs["memory"]
    could = sum(waits.values())
    # loading what was just stored costs anything from nothing to its full price. So that price competes with the counted waits for the time
    # there is, instead of coming first
    if soft and c < base + could:
        kept = max(0.0, c - base + soft) * soft / (soft + could)
        core["store_order"] -= soft - kept
        base -= soft - kept
    # following pointers, the load itself and its miss are one wait, one after the other on the same chain. When they come to more than the time
    # there is, as when the start of the next chain overlaps the end of this one, both give way alike
    chain = sum(w / whole / len(r.ops) * r.parts["dependency"] for r, w in work if pipeline.chases(r))
    if chain and base - chain < c < base + could:
        gone = chain * (1 - (c - base + chain) / (chain + could))
        core["dependency"] -= gone
        base -= gone
    excess = c - base
    if excess < 0:                                  # the model is too slow here: keep its proportions, not its size
        core = Counter({k: v * c / base for k, v in core.items()})
        ideal, excess = ideal * c / base, 0.0
    split = {k: v for k, v in core.items() if v > 0}
    for cause, w in waits.items():
        if w and cause != "unknown":
            split[cause] = split.get(cause, 0) + w * min(1, excess / could)
    # a price is a range: it moves with what else uses the caches. What is left may belong to the same events, up to the top of their ranges
    more = {k: w * spread.get(k, 0.05) for k, w in waits.items() if w and k != "unknown"}
    left = excess - could
    if left > 0 and sum(more.values()):
        for cause, w in more.items():
            split[cause] += w * min(1, left / sum(more.values()))
    g.split = {k: v / c * (1 - g.unchecked) for k, v in split.items() if v / c * (1 - g.unchecked) > 0.0005}
    g.ideal, g.instead = ideal / c, instead / c


SAY = {
    "compute": ("useful work at the width of the core", "", ""),
    "scalar": ("work on one element at a time that could be vector", "Let the compiler vectorize it: remove what its report names, or work in fixed blocks and look for the exit after each block, without reading past the end.",
               "One vector instruction does several of these."),
    "dependency": ("a chain in which each step waits for the one before", "Keep several independent running results and combine them at the end, where the steps may be done in another order (rounding can change the last digits), or restructure the chain.",
                   "The execution units sit idle while one long chain finishes."),
    "divide": ("dividing, which the core can't pipeline", "Where the divisor stays the same, multiply by its reciprocal, worked out once before the loop, if a difference in the last digit is allowed.", "A multiply is several times quicker and there are more units for it."),
    "store_order": ("loading what was only just stored", "Keep the value in a local variable instead of memory, if nothing else reads or writes that memory in between.", "A register is ready sooner than a store that has to be read back."),
    "branch": ("mispredicted branches", "Make the choice without a branch: a mask, a conditional move, or an index that moves on by 0 or 1. Sorting the data first also helps, where its order doesn't matter.", "The processor can't guess this branch from its past."),
    "frontend": ("instructions that arrived late", "Make fewer jumps: turn short choices into arithmetic or conditional moves, or keep the common path in one line.",
                 "The branches are guessed right, but each jump leaves a gap in the supply of instructions."),
    "system": ("the operating system's own work", "Ask it for less: reuse memory instead of taking fresh pages, and make fewer, larger calls.", "A page costs the system about a thousand cycles the first time it is touched."),
    "tlb": ("looking up where pages are", "Put the data that is used together next to each other, so it covers fewer pages.", "It touches more pages than the processor keeps addresses for."),
    "l1_miss": ("waiting for the second cache", "Work on blocks that fit in the first cache, or make each element smaller.", "The data being reused is larger than the first cache."),
    "memory": ("waiting for main memory", "Go through the data in the order it is stored, where the result doesn't depend on the order, or finish one block that fits in cache before the next.", "Lines are fetched from memory again and again."),
    "sharing": ("cores taking one cache line from each other", "Give each thread's data its own 128-byte line, or count locally and combine at the end.", "Different bytes, same line: only one core can hold it for writing."),
    "sync": ("locks and shared atomics", "Work out each thread's part privately and combine once at the end, if no thread needs the others' results before that.", "The threads take turns instead of running together."),
    "imbalance": ("threads that finished early and waited", "Hand out small pieces of work as threads become free, instead of equal ranges at the start.", "Equal ranges here aren't equal work."),
    "occupancy": ("one thread running while others could", "Run more of the serial part in parallel, as far as its steps don't need each other.", "Cores stand idle during the serial part."),
}


ONE_PLACE = ("scalar", "dependency", "divide", "store_order", "branch", "frontend", "tlb", "l1_miss", "memory")       # put right loop by loop; the others belong to the threads or the system


def _one_place(groups) -> dict:
    """For each cause, the part of it in the loop (with those inside it) that has most of it."""
    out = {}
    for cause in ONE_PLACE:
        parts = [g.split.get(cause, 0) * g.cycles for g in groups.values()]
        if sum(parts) > 0:
            out[cause] = max(parts) / sum(parts)
    return out


def _advice(causes, ideal, detail, instead=0.0, clock=1.0, samples=0, spread=chipcosts.SPREAD, one_place=None):
    out = []
    for c in causes:
        if c["id"] == "compute" or c["share"] < 0.05:
            continue
        _, do, because = SAY[c["id"]]
        s = c["share"]
        # low: the fewest cycles the same operations could take on this chip's units (known to 10%), and never more than what the other causes
        # leave, which is as uncertain as this cause's price. high: an assumption, that a fair try removes at least 40% of this cause in the place
        # that has most of it: a change to one loop leaves the others as they are
        # `clock` is the part of the measured time that a run nobody disturbed would take. Shares counted from few samples are uncertain by
        # themselves: two standard errors
        rough = max(0.5, 1 - 2 / samples ** 0.5) if samples else 1.0
        low, high = max(0.0, rough * clock * min(0.9 * ideal, (1 - spread.get(c["id"], 0.1)) * (1 - s))), 1 - 0.4 * s * (one_place or {}).get(c["id"], 1.0)
        if c["id"] == "divide" and instead:         # a remainder has no cheap reciprocal: the general replacement costs this much
            high = min(1.0, max(high, 1 - s + 1.2 * instead))
            do = "Avoid the division: a power of two and a mask for numbers that are never negative, a multiply and a shift when the numbers are small enough for it to be exact, or one reciprocal in floating point."
        out.append({"cause": c["id"], "try": do, "predicted": {"low": float(f"{low:.3g}"), "high": round(high, 3)}, "why": because + (" " + detail[c["id"]] if c["id"] in detail else "")})
    return out[:3]


REPLAYED = 3        # calls the replay looks at: see call.c


def _closed(s, prog, places, exact, each):
    """The function's one loop, when its own instructions account for its exact cycles to within 5%: then no wait is left for a counter
    to explain. None when there are other loops that matter, or time over.
    A vectorized loop and the one for its leftover elements have the same lines, and can take the same cycles an instruction. So a loop also has
    to move the bytes that a call moved in the `each` instructions a call took. If more than one still fits, or none does, the counters decide."""
    whole, moved = (sum(v[k] for v in places.values()) for k in ("n", "bytes"))
    fit = []
    for r in prog.regions:
        if r.loop and r.inner and r.function == s.function:
            mine = {x for o in r.ops if (x := prog.lines.find(o.addr))}
            if whole and sum(places[k]["n"] for k in mine if k in places) > 0.98 * whole:
                if abs(each / len(r.ops) * sum(map(pipeline.moved, r.ops)) * REPLAYED / moved - 1) > 0.05:
                    continue
                r = prog.analyse(r)
                # with a stored value handed over at full price, or for nothing: in between, a counter has to tell it from other waits
                if r.core and any(abs(exact * len(r.ops) / x - 1) <= 0.05 for x in (r.core, r.core - r.soft) if x > 0):
                    fit.append(r)
    return fit[0] if len(fit) == 1 else None


@dataclass
class Run:
    """What the measuring half needs to know, whatever language it came from and whoever built it: a command, the machine code it runs,
    and how to read its exact counts. `_function` and `_program` make one from a C or C++ file."""
    cmd: list                       # started as it is
    cwd: Path
    prog: "Program"                 # its machine code and line table
    micros: int                     # how often to sample
    metric: dict
    threads: object                 # (recording) -> {tid: Thread}, slide, metric
    exact: float = 0                # cycles an instruction, timed without the recorder. 0: not known
    alone: object = None            # the one loop that explains `exact` by itself, if there is one: then nothing is recorded
    replay: object = None           # () -> text of the address replay, to run once the program has ended
    again: object = None            # (lines) -> places, from a second replay that looks at nothing before the program gets to these lines
    plain: int = 0                  # instructions of a program's one thread, run without the recorder
    each: float = 0                 # instructions of one call, if it is a call that runs
    used: dict = None               # the energy of one call: see spend.per_call
    places: dict = field(default_factory=dict)
    lines: object = None            # the replay's own line table
    unsure: str = ""                # why the answer can't be relied on, if that is known before anything is recorded


def _timed(b, args):
    """(cycles a call on performance cores, sorted; cycles an instruction there; did it run there at all; the energy of a call, or None;
    instructions a call). The system may move the thread at any time, but it counts the two kinds of core apart, and a call takes the same instructions on both."""
    for _ in range(3):
        said = source.run(b, b.run, args, 15)
        rows = [list(map(int, x.split()[2:])) for x in said.splitlines() if x.startswith("@perf sample")]
        fast, each = [r for r in rows if r[2] > 0.2 * (r[2] + r[4])], statistics.median((r[2] + r[4]) / r[0] for r in rows)
        if len(fast) >= min(3, len(rows)):
            return sorted((r[2] + r[4]) / r[0] * r[3] / r[2] for r in fast), statistics.median(r[3] / r[2] for r in fast), True, spend.per_call(said), each
    return sorted((r[3] + r[5]) / r[0] for r in rows), statistics.median((r[3] + r[5]) / (r[2] + r[4]) for r in rows), False, None, each


def _said(out):
    last = [x.strip() for x in out.splitlines() if x.strip()][-1:]
    return f" The last thing it or the recorder said: {last[0][:200]}" if last else " Neither it nor the recorder said anything."


def _function(s, b, costs, chip, request, lap) -> Run:
    """A function on its own, called with data made up here."""
    if b.probe is None:
        raise Refused("It can't be watched while it runs. Give a file with a main.")
    replay = source.choose_inputs(s, b, request.inputs, chip)
    lap("choose inputs")
    cyc, exact, fast, used, each = _timed(b, s.args("time", 0, 9))
    metric = {"name": "one call", "unit": "cycles", "value": statistics.median(cyc), "low": cyc[0], "high": cyc[-1], "samples": len(cyc), "source": "measured"}
    lap("timed run")
    prog = Program(b, costs)
    lines = source.Lines(b.tmp / "probe.dSYM")
    places = _places(replay, lines)

    def threads(rec):
        m = re.search(r"^@perf phase (.*)$", rec.out, re.M)
        if not m:
            raise Refused("The recorded run printed no counts, twice." + _said(rec.out))
        v = list(map(int, m[1].split()))
        mine = [x for x in rec.samples if x.tid == v[0]]
        span = (mine[0].t, mine[-1].t) if mine else (0, 1)
        # rates of events come from the recording; the time to divide is the clean timing's, which is what the answer reports
        ins = v[2] + v[4]
        slide = int(re.search(r"^@perf image (\d+)", rec.out, re.M)[1])
        return {v[0]: Thread(v[0], *span, span[1] - span[0], ins, int(ins * exact), 0)}, slide, metric
    alone = None if request.options.get("record") or not fast else _closed(s, prog, places, exact, each)
    lap("read the code")
    return Run(source.sandboxed(b.tmp, b.run, *s.args("count", 450)), b.tmp, prog, 500, metric, threads, exact=exact, alone=alone, places=places, lines=lines, used=used, each=each,
               unsure="" if fast else "it only ever ran on efficiency cores, and the causes are worked out for performance cores")


def _program(s, b, costs, chip, request, lap) -> Run:
    """A program with a main, run as it is."""
    def length(ts):
        return (max(t.end for t in ts.values()) - min(t.start for t in ts.values())) / 1e9
    first, _ = _threads(source.run(b, b.run, (), 20))
    if not first:
        raise Refused("The program ended without returning from main, so its threads weren't counted.")
    wall = length(first)
    lap("timed run")

    def threads(rec):
        ts, slide = _threads(rec.out)
        if not ts:
            raise Refused("The program ran to its end on its own, but under the recorder it ended without returning from main, twice." + _said(rec.out))
        both = sorted((wall, length(ts)))
        return ts, slide, {"name": "the whole run", "unit": "seconds", "value": sum(both) / 2, "low": both[0], "high": both[1], "samples": 2, "source": "measured"}
    r = Run(source.sandboxed(b.tmp, b.run), b.tmp, Program(b, costs), 1000 if wall > 0.25 else 250, {}, threads, plain=next(iter(first.values())).ins if len(first) == 1 else 0)
    if s.within:
        r.micros = min(500, r.micros)
    if b.probe:
        r.replay, r.lines = lambda: source.run(b, b.probe, (), 25), source.Lines(b.tmp / "probe.dSYM")

        def again(lines):
            exe = b.focus(lines) or b.probe
            table = source.Lines(exe.with_suffix(".dSYM"))
            return _places(source.run(b, exe, (), 15, table.spans(lines)), table)
        r.again = again
    lap("read the code")
    return r


def _look_again(run, missed, groups, prog, threads, within=None):
    """Replay once more, looking at nothing until the program gets to the lines that cost time and weren't seen. Returns those still missing."""
    try:
        again = run.again(missed)
    except Refused:
        return missed
    for at in missed & set(again):
        run.places[at] = again[at]
    return _missed(groups, prog, run.places, threads, within)


def _record_run(run, took, caveats):
    """Record it, and again if the recorder lost most of it. The replay takes its turn while the recording is saved and read: nothing is
    timed then. Returns the recording, the sampling step and why it can't be relied on, if so."""
    with ThreadPoolExecutor(1) as ex:
        probing, unsure, micros = [], "", run.micros

        def go(micros):
            then = (lambda: probing or probing.append(ex.submit(run.replay))) if run.replay else (lambda: None)
            return collect.record(run.cmd, EVENTS, micros=micros, limit=20, cwd=run.cwd, ran=then)

        def poor(rec, micros):
            """Did a busy Mac's recorder lose most of the samples, or was the run too short for this rate?"""
            ts = _threads(rec.out)[0]
            cpu = sum(t.cpu for t in ts.values()) if ts else 4e8
            mine = {*ts} or {int(x.split()[2]) for x in rec.out.splitlines() if x.startswith("@perf phase")}
            return bool(mine) and sum(x.tid in mine for x in rec.samples) < max(60, 0.15 * cpu / 1000 / micros)
        rec = go(micros)
        took.update(rec.took)
        if "@perf " not in rec.out:                 # it ran to its end before, without the recorder: give the recorder a second try
            if probing:
                probing[0].exception()
            rec = go(micros)
            took["record again"] = sum(rec.took.values())
        if poor(rec, micros):
            if probing:
                probing[0].exception()              # let it end, so that it doesn't share the cores with the next run
            micros = 250
            rec = go(micros)
            took["record again"] = sum(rec.took.values())
            if poor(rec, micros):
                unsure = "the recorder caught few samples, twice"
        if run.replay:
            try:
                run.places = _places(probing[0].result() if probing else "", run.lines)
            except Refused:
                pass
    if not run.places:
        caveats.append("Its addresses couldn't be replayed, so cache misses aren't split by level.")
    return rec, micros, unsure


def why(request) -> dict:
    s = source.subject(request)
    if not s.within:
        return _why(s, request)
    t0 = time.perf_counter()
    try:
        return _why(s, request)
    except source.Failed:                           # the program itself broke: that is the answer, and made-up inputs would hide it
        raise
    except Refused as err:                          # made-up inputs are the second choice, and the answer says so
        reason = str(err)
    try:
        s = source.subject(request, alone=True)
        s.instead = reason
        rec = _why(s, request)
    except Refused as err:
        raise Refused(f"{s.function} couldn't be explained in the program's own run: {reason.rstrip('.')}. With made-up inputs: {err}") from None
    rec["target"]["took"] = {"whole program first": round(time.perf_counter() - t0 - sum(rec["target"]["took"].values()), 2), **rec["target"]["took"]}
    return rec


def _why(s, request) -> dict:
    chip, before = chipcosts.chip(), os.getloadavg()[0]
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
        run = (_function if s.function and not s.within else _program)(s, b, costs, chip, request, lap)
        prog, one, caveats, unsure, missed = run.prog, run.alone, [], "", set()
        if one:
            # nothing was sampled: one group whose counts are the exact ones, and no event has any time left to have cost
            rec, slide, metric, dropped = collect.Recording((), [], "", 0), 0, run.metric, 0
            threads = {1: Thread(1, 0, 10**9, 1e9, 10**9, int(run.exact * 1e9), 0)}
            g = Group((one.function, one.lo, one.hi), {id(one): (one, 1)}, Counter({**dict.fromkeys(EVENTS, 0), "FIXED_INSTRUCTIONS": 10**9, "FIXED_CYCLES": run.exact * 1e9}), run.exact * 1e9)
            groups, threads[1].shares = {g.key: g}, {g.key: 1.0}
            caveats.append("Counters weren't recorded: the loop's own instructions already account for its exact cycles to within 5%.")
        else:
            rec, micros, unsure = _record_run(run, took, caveats)
            t0 = time.perf_counter()
            threads, slide, metric = run.threads(rec)
            unsure = unsure or run.unsure
            groups, dropped = _steps(rec, micros, threads, prog, slide, _recorders(rec, threads, run.plain))
            if run.again and run.places and (missed := _missed(groups, prog, run.places, threads, s.symbol if s.within else None)):
                lap("work out")
                missed = _look_again(run, missed, groups, prog, threads, s.symbol if s.within else None)
                lap("replay the costly lines")
        _unblend(groups, prog, run.places, run.each)
        last = {}
        for x in rec.samples:
            if x.tid in threads:
                t = threads[x.tid]
                t.seen[x.core, x.pcore] += 1
                t.moved += x.tid in last and last[x.tid] != x.core
                last[x.tid] = x.core
        locks = sum(t.locks for t in threads.values()) > 100
        for g in groups.values():
            _explain(g, prog, run.places, costs, locks, missed)
        part = 1.0
        for i, t in enumerate(sorted(threads.values(), key=lambda t: t.start)):
            t.name = f"thread {i}" if i else "main"
        if s.within:
            span = max(t.end for t in threads.values()) - min(t.start for t in threads.values())
            caveats += _around(s, prog, threads, groups)
            threads, groups, rec, part = _only(s, prog, threads, groups, rec, slide)
            cost, rough = sum(t.cpu for t in threads.values()) / 1e9, min(1.0, 2 / len(rec.samples) ** 0.5)
            metric = {"name": f"{s.function}'s time on a core in the whole run", "unit": "seconds", "value": cost, "low": cost * (1 - rough), "high": cost * (1 + rough), "samples": len(rec.samples), "source": "sampled"}
            caveats.insert(0, f"Explained in the program's own run, with its real arguments and data: {s.function} took {part:.0%} of the {span / 1e9:.2f} s run's time on a core. "
                              "To see it with other sizes, give one of its arguments a value.")
        here = sorted(at[1] for at in missed if at[0] == s.path.name)
        blind = f"The replay of its addresses didn't reach line{'s' * (len(here) > 1)} {', '.join(map(str, here[:4]))}, so cache misses there are in the unexplained part." if here else ""
        if blind:
            caveats.insert(0, blind)
        out = _record(s, b, chip, costs, metric, threads, groups, prog, rec, slide, caveats, dropped, locks, request.threads is not None, one, unsure, before, run.used)
        if s.within:
            out["workload"]["part"] = round(part, 4)
        if blind and out["unexplained"] > 0.05:
            out["answer"] += " " + blind
        out["caveats"] += s.notes
        lap("work out")
        out["target"]["took"] = took
        return out


def _around(s, prog, threads, groups):
    """What the reader has to know about a function that was explained inside its program."""
    at = {r.ops[0].addr for r in prog.regions if not r.loop and r.function == s.symbol and r.ops}
    calls = Counter()
    for f, ops in prog.ops.items():
        for o in ops:
            if o.name in ("bl", "b") and (m := re.search(r"0x([0-9a-f]+)", o.text)):
                if int(m[1], 16) in at and f != s.symbol:
                    calls["in"] += 1
                elif f == s.symbol and o.name == "bl":
                    calls["out"] += 1
    out = []
    if calls["in"] > 1:
        out.append(f"It is called from {calls['in']} places. Their time is counted together.")
    if calls["out"]:
        out.append("It calls other functions that weren't merged into it. Their time isn't in this answer.")
    if s.kept_out:
        out.append("The compiler would have merged it into its callers. It was kept apart here, so that its time can be told from theirs.")
    away = sum(t.cpu * t.shares.get(("outside",), 0) for t in threads.values()) / (sum(t.cpu for t in threads.values()) or 1)
    if away > 0.1:
        out.append(f"{away:.0%} of the run was in system libraries or the kernel. How much of that was for this function can't be told.")
    if any(t.locks for t in threads.values()):
        out.append("Waiting for locks isn't in this answer, because it can't be told which function waited. Explain the whole program for that.")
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
        got["unexplained"] += on * v / whole * groups[k].unchecked
        left -= on * v / whole * groups[k].unchecked
    # what is left was in no code of the program's own. The system says exactly how much of it was its own time
    got["system"] = max(0.0, min(left, t.kernel - t.lock_cpu))
    got["unexplained"] += max(0.0, left - got["system"])
    return got


def _record(s, b, chip, costs, metric, threads, groups, prog, rec, slide, caveats, dropped, locks, threads_asked=False, one=None, unsure="", before=0.0, used=None):
    start, end = min(t.start for t in threads.values()), max(t.end for t in threads.values())
    order = sorted(threads.values(), key=lambda t: t.start)
    main, workers = order[0], [] if s.within else order[1:]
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
    elif s.within:
        for t in order:
            total.update(per[t.tid])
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
    alone = s.function and not s.within
    evidence["system"] = f"{sum(t.kernel for t in order) / 1e6:.0f} ms inside the system; the program was given {main.faults:,} pages on first use"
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
    source_of = {"branch": "sampled", "tlb": "sampled", "l1_miss": "simulated", "memory": "simulated", "sharing": "simulated", "frontend": "sampled", "system": "measured", "imbalance": "measured", "occupancy": "measured",
                 "sync": "measured" if locks else "simulated"}
    causes = [{"id": k, "share": round(v, 4), "source": source_of.get(k, "modelled"), "detail": SAY[k][0],
               "evidence": evidence.get(k) or f"the loop's instructions, with latencies and widths measured on this chip ({whole and share[k]:.0%} of the time)"}
              for k, v in sorted(share.items(), key=lambda x: -x[1])]
    unexplained = round(max(0.0, 1 - sum(c["share"] for c in causes)), 4)
    on = sum(sum(per[t.tid].values()) for t in order)
    ideal = sum(g.ideal * g.cycles / cycles for g in groups.values()) * (on - sum(t.lock_wall for t in order)) / whole
    ideal = min(1.0, max(0.0, ideal))
    # the clock also counts what the shares leave out: time held off the cores, and the longer way round on efficiency cores. Undisturbed, the
    # least time is that much shorter. One thread's fixes are compared by its cycles on performance cores, where neither counts
    clock = 1.0 if s.function else whole / (whole + lost) * sum(map(undisturbed, order)) / max(1, sum(t.cyc for t in order))
    clock = min(1.0, clock)
    lines, units, spans, moves = Counter(), [], [], []
    owner, sampled = {}, defaultdict(Counter)
    for x in rec.samples:
        if x.tid in threads and x.pc:
            at = prog.lines.find(x.pc - slide)
            here = prog.find(x.pc - slide)
            if at and here:
                sampled[here[1]][at] += 1
            if at and here and at[0] == s.path.name:
                lines[at] += 1
                owner.setdefault(at, here[1])
    n = sum(1 for x in rec.samples if x.tid in threads) or 1
    if one:                                         # no samples: a line's part is its part of the loop's instructions
        for o in one.ops:
            at = prog.lines.find(o.addr)
            if at and at[0] == s.path.name:
                lines[at] += 1
                owner.setdefault(at, (one.function, one.lo, one.hi))
                sampled[one.function, one.lo, one.hi][at] += 100        # not samples: they can't be too few
        n = len(one.ops)

    def small(split):
        full = sum(split.values()) or 1
        return [{"id": k, "share": round(v / full, 3)} for k, v in sorted(split.items(), key=lambda x: -x[1]) if k != "unexplained" and v / full >= 0.01]

    def own(split):
        return [{"id": k, "share": round(min(1.0, v), 3)} for k, v in sorted(split.items(), key=lambda x: -x[1]) if v >= 0.01]
    shown = [{"file": at[0], "line": at[1], "share": round(c / n, 4), "causes": own(groups[owner[at]].split) if owner[at] in groups else [], "source": "modelled" if one else "sampled"} for at, c in lines.most_common(12) if c / n >= 0.01]
    run = max(1, end - start)
    if not alone:
        cores = Counter()
        for t in order:
            cores.update(t.seen)
        for (c, p), k in sorted(cores.items()):
            units.append({"id": f"core {c}", "kind": "performance core" if p else "efficiency core", "parent": None, "busy": round(min(1.0, k / max(1, sum(cores.values())) * sum(t.cpu for t in order) / run), 4),
                          "share": round(k / sum(cores.values()), 4), "causes": [], "source": "sampled"})
        allcpu = sum(t.cpu for t in order) or 1
        for t in order:
            ident = t.name
            units.append({"id": ident, "kind": "thread", "parent": None, "busy": round(min(1.0, t.cpu / run), 4), "share": round(t.cpu / allcpu, 4), "causes": small(per[t.tid]), "source": "sampled",
                          "cores": [{"core": f"core {c}", "share": round(k / sum(t.seen.values()), 3)} for (c, p), k in t.seen.most_common()], "moved": t.moved})
            if s.within:                            # when it ran within the run was only sampled
                continue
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
    if s.instead:
        caveats.insert(0, f"The inputs are made up because the real ones couldn't be used: {s.instead}")
    if alone and s.sized and s.bytes <= chip["l1_kb"] << 10:         # not when it reaches more by itself, such as a large table
        caveats.append("The lengths made up here fit in the first cache, so this doesn't show what longer inputs cost.")
    if dropped > 0.1:
        caveats.append(f"{dropped:.0%} of the counter samples were left out because another program had used the core in between.")
    unchecked = sum(g.unchecked * g.cycles for g in groups.values()) / cycles
    if unchecked > 0.005:
        caveats.append(f"The samples don't fit the program's exact counts for {unchecked:.0%} of the time: other programs' work is mixed in. That part is counted as unexplained.")
    load, cores_here = max(before, os.getloadavg()[0]), chip["p"] + chip["e"]
    if load > cores_here:
        caveats.append(f"The Mac was busy (load {load:.0f} on {cores_here} cores).")
    if not unsure and workers and lost > 0.25 * sum(t.end - t.start for t in workers):
        unsure = f"the threads were kept off the cores for {lost / sum(t.end - t.start for t in workers):.0%} of their time, so they rarely ran together"
    if not unsure and dropped > 0.35:
        unsure = f"other programs were mixed into {dropped:.0%} of the samples"
    if not unsure and not alone and sum(t.cyc_e for t in order) > 0.5 * sum(t.cyc for t in order):
        unsure = "most of it ran on efficiency cores, and the causes come from the performance cores"
    lead = causes[0]["share"] - (causes[1]["share"] if len(causes) > 1 else 0) if causes else 0
    if not unsure and unchecked > lead:
        unsure = f"{unchecked:.0%} of the time couldn't be checked against the exact counts, which is more than the first cause leads by"
    if unexplained > 0.05:
        away = sum(g.cycles for k, g in groups.items() if k == ("outside",)) / cycles
        caveats.append(f"{unexplained:.0%} of the time isn't explained" + (f"; {away:.0%} was in system libraries or the kernel." if away > 0.03 else "."))
    main_id = causes[0]["id"] if causes else None
    pages = {k: g.split.get("tlb", 0) * g.cycles for k, g in groups.items() if "_spread" in g.evidence}         # how well the price of a look-up is known depends on how far it went
    spread = dict(chipcosts.SPREAD, **({"tlb": sum(v * groups[k].evidence["_spread"]["tlb"] for k, v in pages.items()) / sum(pages.values())} if sum(pages.values()) else {}))
    name = s.function or s.path.name
    where = f" (line {shown[0]['line']})" if shown else ""
    if not causes or causes[0]["share"] <= unexplained:
        answer = f"{'Most' if unexplained >= 0.5 else 'The largest part'} of {name}'s time isn't explained by what can be measured here: {unexplained:.0%}."
    elif main_id == "compute":
        answer = f"{name} is {'mostly doing useful work' if causes[0]['share'] >= 0.5 else 'doing useful work more than waiting for any one thing'}{where}: {causes[0]['share']:.0%} of the time is at the core's own width."
    else:
        answer = f"{name} spends {causes[0]['share']:.0%} of its time on {SAY[main_id][0]}{where}."
    if len(causes) > 1 and causes[0]["share"] > unexplained:
        a, c = causes[:2]
        # each share is as uncertain as the price its count was multiplied by
        err = sum(x["share"] * spread.get(x["id"], 0.05) for x in (a, c))
        if a["share"] - c["share"] < err:
            answer = f"{name} spends its time on {SAY[a['id']][0]} ({a['share']:.0%}) and {SAY[c['id']][0]} ({c['share']:.0%}){where}: too close to say which is more."
            caveats.append(f"The first two causes are {a['share'] - c['share']:.0%} apart, and what these events cost is known to about {err:.0%} of the time.")
    if s.made_up:                                   # whoever reads one sentence must know that it isn't about their own data
        answer = f"On made-up inputs ({', '.join(s.made_up)}; {_size(s.bytes)} of data), {answer}"
    if unsure:
        answer = f"Not reliable: {unsure}. What was seen: {answer}"
        caveats.insert(0, f"Don't act on this one: {unsure}. Run it again when the Mac is quieter (load {load:.0f} on {cores_here} cores).")
    limit = {"value": metric["value"] * ideal * clock, "unit": metric["unit"], "reason": "the same work with full vectors, no waiting, and data in the first cache", "source": "modelled"} if ideal > 0 else None
    return {"format": 1, "backend": "cpu", "target": {"name": chip["name"], "detail": f"macOS {chip['os']}, {s.compiler} {' '.join(s.flags)}", "load": [round(before, 1), round(os.getloadavg()[0], 1)], "reliable": not unsure},
            "subject": {"file": str(s.path), "function": s.function or "main", "digest": s.digest},
            "workload": {"inputs": {p.name: p.value if p.role == "scalar" and p.kind in "fd" else int(p.value) for p in s.params}, "generated": bool(s.made_up), "made_up": s.made_up, "bytes": s.bytes if alone else None},
            "metric": metric, "limit": limit, "causes": causes, "unexplained": unexplained, "units": units, "lines": shown, "advice": _advice(causes, ideal, detail, sum(g.instead * g.cycles / cycles for g in groups.values()), clock if workers else 1.0, 0 if one else n, spread, _one_place(groups)), "moves": moves, "spans": spans, **_energy(s, groups, prog, sampled, order, main, rec, used, run),
            "caveats": caveats, "answer": answer}


def _size(n):
    for unit in ("bytes", "KB", "MB"):
        if n < 1024 or unit == "MB":
            return f"{n:.0f} {unit}"
        n /= 1024


def _energy(s, groups, prog, sampled, order, main, rec, used, run) -> dict:
    """The record's `energy`: a call's from the timed samples, a program's from what each thread used."""
    if s.within:                                    # the threads' energy is of everything they ran
        return {"energy": energy.unknown("a run of the function by itself: in the program's own run only whole threads have their energy counted")}
    if s.function:
        if not used:
            return {"energy": energy.unknown("a calmer Mac: too few of the timed calls stayed on a performance core for the energy of a call to be told")}
        shares = spend.share(used["joules"], used["hz"], used["seconds"] * used["hz"], groups, prog, sampled, s.path.name)
        return {"energy": energy.of(used["joules"], used["seconds"], "estimate", "measured", spend.COVERS.format("one call"), low=used["low"], high=used["high"], steady=spend.steady(used),
                                    clock={"hz": used["hz"], "most": None, "kind": "measured"}, **shares)}
    each = spend.per_thread(rec.out)
    total, ticks = sum(e["joules"] for e in each.values()), sum(e["ticks"] for e in each.values())
    if not total or not ticks:
        return {}
    fast, cycles = sum(e["fast"] for e in each.values()), sum(e["cycles"] for e in each.values())
    hz = cycles / (ticks * joules.TICK) * 1e9
    shares = spend.share(total, hz, cycles * total / fast if fast else 0, groups, prog, sampled, s.path.name)
    units = [{"id": "main" if t is main else f"thread {i}", "joules": each[t.tid]["joules"], "kind": "estimate"} for i, t in enumerate(order) if t.tid in each]
    return {"energy": energy.of(total, run / 1e9, "estimate", "measured", spend.COVERS.format("the program's threads"), units=units, fast=fast, clock={"hz": hz, "most": None, "kind": "measured"} if cycles else None, **shares)}


def _sampled_proof(spent, slow, fixed) -> dict:
    """New time over old, when both are only sampled. A good fix leaves so little time that one run has a handful of samples, so it is run
    until there are enough. `spent` gives (seconds, samples) of a run."""
    got = {slow: [], fixed: []}
    for i in range(3):
        for f in (slow, fixed) if i % 2 == 0 else (fixed, slow):
            got[f].append(spent(f))
    while sum(n for _, n in got[fixed]) < ENOUGH and len(got[fixed]) < 12:
        got[fixed].append(spent(fixed))
    a, b = (statistics.fmean(x for x, _ in got[f]) for f in (slow, fixed))
    rough = 2 * sum(1 / max(1, sum(n for _, n in got[f])) for f in (slow, fixed)) ** 0.5       # two standard errors
    return {"ratio": b / a, "low": b / a * max(0.0, 1 - rough), "high": b / a * (1 + rough), "pairs": 3, "held_back": 0.0}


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
            built.append((s, source.build(s, d, chip, probe=i == 0 and bool(s.function) and not s.within)))
        s0, b0 = built[0]
        if s0.within:                               # a function inside its program: its own time in each, not the whole run's
            def spent(f):
                q = Request(path=Path(f), function=s0.function)
                try:
                    m = _why(source.subject(q), q)["metric"]
                    return m["value"], m["samples"]
                except Small as err:                # hardly any time left is a good result, not a failure
                    if not err.seconds:
                        raise
                    return err.seconds, err.samples
            return _sampled_proof(spent, slow, fixed)
        if s0.function:
            source.choose_inputs(s0, b0, case.get("inputs") or {}, chip)
            if [(p.name, p.type) for p in s0.params] != [(p.name, p.type) for p in built[1][0].params]:
                raise Refused("The two versions take different arguments, so they can't be compared.")

        def cost(s, b):
            if s.function:
                return _timed(b, s0.args("time", 0, 5))[0][0], 0.0
            ts, _ = _threads(source.run(b, b.run, (), 20))
            if len(ts) == 1:
                return undisturbed(next(iter(ts.values()))), 0.0
            work = [t for t in ts.values() if t.cpu > 0.02 * max(x.cpu for x in ts.values())]
            life = sum(t.end - t.start - t.join for t in work)
            return max(t.end for t in ts.values()) - min(t.start for t in ts.values()), max(0.0, 1 - sum(t.cpu + t.lock_wall - t.lock_cpu for t in work) / life)
        tries = []
        for i in range(pairs if s0.function else 3 * pairs):
            got = [0, 0]
            for k in (0, 1) if i % 2 == 0 else (1, 0):
                got[k] = cost(*built[k])
            tries.append((max(got[0][1], got[1][1]), got[1][0] / got[0][0]))
            if sum(held < 0.05 for held, _ in tries) >= pairs:
                break
        # the pairs that other programs disturbed least, chosen by how long the threads were kept waiting for a core and not by the result
        tries.sort(key=lambda x: x[0])
        ratios = [x for _, x in tries[:pairs]]
        held = tries[min(pairs, len(tries)) - 1][0]
    ratios.sort()
    return {"ratio": statistics.median(ratios), "low": ratios[1], "high": ratios[-2], "pairs": len(ratios), "held_back": round(held, 3)}
