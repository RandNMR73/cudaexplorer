"""Turns a capture into a performance record: where each Tensix core's time went, and why.

The rule for time: math work counts first, since a wait another thread sees while the matrix unit is busy costs nothing. Then the waits
that were timed. What neither covers is unexplained and stays so.
"""
from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

from . import chips, logs, noc

WEAK = ("measured", "recorded", "simulated", "modelled")        # a cause is only as good as its weakest part
CHIP_TO_CHIP = re.compile(r"all_?gather|reduce_?scatter|all_?reduce|all_?broadcast|all_?to_?all|point_?to_?point|line_?all|ccl|mesh_?partition", re.I)
FEW = 0.25                  # tt-metal's visualizer flags an operation that uses less of the grid than this
MOVES, SPANS, STAGES = 1000, 3000, 200      # the most a record carries
BUFFER = re.compile(r"_L\d+_(?:implicit_)?cb_(?:wait|reserve)$")     # tt-lang's zone around a wait for a circular buffer

CAPTURE = "python3 perf/backends/tt/remote.py run HOST PROGRAM.py"


@dataclass
class Part:
    share: float = 0
    source: str = "measured"
    notes: list = field(default_factory=list)


class Book:
    """Shares of the time by (cause, the hardware's own word)."""

    def __init__(self):
        self.parts = defaultdict(Part)

    def add(self, cause, detail, share, source, note=""):
        if share <= 0:
            return
        p = self.parts[cause, detail]
        p.share += share
        p.source = max(p.source, source, key=WEAK.index)
        if note and note not in p.notes:
            p.notes.append(note)

    def merge(self, other, weight):
        for (c, d), p in other.parts.items():
            self.add(c, d, p.share * weight, p.source)
            for n in p.notes:
                if n not in self.parts[c, d].notes:
                    self.parts[c, d].notes.append(n)

    def total(self):
        return sum(p.share for p in self.parts.values())

    def by_cause(self):
        out = defaultdict(list)
        for (c, d), p in self.parts.items():
            out[c].append((d, p))
        return {c: sorted(v, key=lambda x: -x[1].share) for c, v in out.items()}

    def causes(self):
        rows = []
        for c, parts in self.by_cause().items():
            share = sum(p.share for _, p in parts)
            source = max((p.source for _, p in parts), key=WEAK.index)
            notes = [n for _, p in parts[:3] for n in p.notes[:2]]
            rows.append({"id": c, "share": share, "source": source, "detail": parts[0][0], "evidence": " ".join(dict.fromkeys(notes)) or parts[0][0]})
        return sorted(rows, key=lambda r: -r["share"])

    def short(self):
        return [{"id": c, "share": round(min(1.0, sum(p.share for _, p in v)), 6)} for c, v in self.by_cause().items()]


@dataclass
class Told:
    """One program explained."""
    run: logs.Run
    seconds: float
    book: Book
    cores: dict             # xy -> Book, shares of the program's time
    limit: float            # seconds, 0 when nothing says
    why: str
    traffic: noc.Traffic | None = None
    press: dict = field(default_factory=dict)


def _counted(core, *names):
    """The largest of some counters, as cycles. They overlap, so they are never added."""
    return max((core.counters[n][0] for n in names if n in core.counters), default=0)


def _moving(run, xy, cycles, whole, traffic, press, ours, reads):
    """Why data didn't come (reads) or go in time: [(cause, detail, share of `cycles`, source, note)]. `reads` is None on a core that only moves data."""
    core = run.cores[xy]
    flows = {p: f for (at, p), f in traffic.flows.items() if at == xy} if traffic else {}
    side = "input" if reads else "output"
    if CHIP_TO_CHIP.search(run.op) or traffic and traffic.fabric:
        return [("transfer", "chip to chip", 1, ours, f"{run.op} moves data between chips, and the cores of this one waited for {side} data.")]
    timed = {p: core.waits.get((p, "sem"), 0) for p in ("BRISC", "NCRISC")}
    usual = "BRISC" if reads is False else "NCRISC"
    if reads is None:           # of its two cores, the one that waits least on the buffer between them set the pace
        kept = {p: core.waits.get((p, "front"), 0) + core.waits.get((p, "back"), 0) for p in ("NCRISC", "BRISC") if p in core.kernel}
        pick = min(kept, key=kept.get) if any(kept.values()) else max(flows, key=lambda p: flows[p].moving, default=usual)
    else:
        pick = max(flows, key=lambda p: (flows[p].read if reads else flows[p].written, p == usual), default=usual)
    out, left = [], 1.0
    if timed.get(pick):
        part = min(1.0, timed[pick] / max(cycles, 1))
        out.append(("sync", "waiting for another core", part, ours, f"Its {pick} waited on semaphores (SYNC-SEM-WAIT zones)."))
        left -= part
    f = flows.get(pick)
    if f and left > 0:
        waiting = 0 if timed.get(pick) else f.waiting
        # While compute kept up, its data core sat behind a full buffer, which the trace can't tell from work: take that time off first
        full = core.waits.get((pick, "back" if reads else "front"))
        spare = 0 if f.exact or reads is None else full if full is not None else max(0, whole - cycles)
        off = min(spare, waiting + f.working)
        scale = 1 - off / (waiting + f.working) if waiting + f.working else 1
        waiting, working = waiting * scale, f.working * scale
        total = f.moving + waiting + working
        if total > 0:
            source = ours if f.exact else "modelled"
            detail, note = _moving_word(traffic, press)
            out.append(("memory", detail, left * f.moving / total, source, note))
            out.append(("sync", "waiting for another core", left * waiting / total, source,
                        "Its data core is signalled by other cores, and the gaps between its transfers are longer than a transfer takes."))
            out.append(("scalar", "work on a data-movement RISC-V core", left * working / total, source,
                        f"Its {pick} had gaps between transfers longer than a transfer takes ({noc.ROUND_TRIP} cycles is assumed), with no signal to wait for."))
            left = 0
    if left > 1e-9:
        out.append((None, side, left, ours, ""))
    return out


def _moving_word(t, press):
    ch, link, all_ = press["channel"], press["link"], press["dram"]
    reach = chips.CHIPS["wormhole_b0"].dram_reached
    if all_ >= noc.FULL * reach:
        return "DRAM bandwidth", f"The program moved {_bytes(t.dram)} to and from DRAM, {all_:.0%} of the documented peak for its time."
    if ch >= noc.FULL * reach:
        n, b = t.channels.most_common(1)[0]
        return "one DRAM channel", f"DRAM controller {n} carried {_bytes(b)} of {_bytes(t.dram)}, {ch:.0%} of one channel's documented peak; the whole memory was at {all_:.0%}."
    if link >= noc.FULL:
        return "NoC congestion", f"The busiest NoC link would be {link:.0%} full (bytes along the documented routes over a link's documented peak)."
    small = f"{t.count} transfers of {_bytes(t.size)} on average, with DRAM at {all_:.0%} and the busiest NoC link at {link:.0%} of their peaks"
    if t.size < 1024:
        return "small NoC transfers", f"There were {small}: the time went on trips, not on bytes."
    return "waiting for one transfer at a time", f"There were {small}: the cores waited for trips, with little in flight."


def explain_run(run, log, chip, ours) -> Told:
    clock, t0, end = log.clock, run.start, run.end
    span = max(1, end - t0)
    kernels = {xy: (min(s for s, _ in c.kernel.values()), max(e for _, e in c.kernel.values())) for xy, c in run.cores.items()}
    last = max(e for _, e in kernels.values())
    traffic, press = None, {}
    if run.noc and chip:
        windows = {(xy, p): c.kernel[p] for xy, c in (run.traced or run).cores.items() for p in ("BRISC", "NCRISC") if p in c.kernel}
        traffic = noc.traffic(run.noc, chip, windows)
        press = noc.pressure(traffic, chip, span / clock, clock)      # its bytes over the time of the pass that wasn't slowed by tracing
    timed = bool(log.has & {"front", "back"})
    pm = logs.number(run.row.get("PM COMPUTE [ns]"), 0)
    pm = pm * 1e-9 * clock if pm > 1 else 0             # tt-metal writes 1 when it has no model of the operation
    book, cores, math = Book(), {}, 0
    for xy, core in run.cores.items():
        mine = cores[xy] = Book()
        ks, ke = kernels[xy]
        mine.add("launch", "starting and ending the program", ((ks - t0) + (end - last)) / span, ours,
                 "Time between the program's first and last firmware mark in which this core's kernels had not started or all had ended.")
        mine.add("imbalance", "cores that finished early", (last - ke) / span, ours, "Cores ended their kernels before the last core did.")
        threads = [core.kernel[t] for t in ("TRISC_0", "TRISC_1", "TRISC_2") if t in core.kernel]
        whole = ke - ks
        if not threads or max(e - s for s, e in threads) < 0.02 * whole:
            for c, d, part, src, note in _moving(run, xy, whole, whole, traffic, press, ours, None):
                if c:
                    mine.add(c, d, part * whole / span, src, note)
            continue
        a, b = min(s for s, _ in threads), max(e for _, e in threads)
        busy = min(b - a, _counted(core, "MATH_COUNTER") or _counted(core, "FPU_COUNTER", "SFPU_COUNTER"))
        math += busy
        rest = (b - a) - busy
        mine.add("compute", "matrix and vector units", busy / span, ours, "The matrix or vector unit was busy (MATH_COUNTER).")
        front, back = core.waits.get(("TRISC_0", "front"), 0), core.waits.get(("TRISC_2", "back"), 0)
        size = min(1.0, rest / (front + back)) if front + back else 0
        early, late = max(0, a - ks), max(0, ke - b)    # before the compute threads start, and after they end while data still leaves
        # The threads can start within a few cycles of each other; only a real tail is a wait for the writer
        for cycles, reads, word in ((front * size, True, "cb_wait_front on the unpack thread"), (back * size + late, False, "cb_reserve_back on the pack thread, or the writer still going after compute ended"),
                                    (early, True, "compute threads that started later")):
            if cycles <= 0.005 * whole:     # a few cycles between thread starts say nothing, and stay unexplained
                continue
            for c, d, part, src, note in _moving(run, xy, cycles, whole, traffic, press, ours, reads):
                if c:
                    mine.add(c, d, part * cycles / span, src, f"{note} The wait itself was timed: {word}.")
                else:
                    mine.add("dependency", f"waiting on a circular buffer ({d})", part * cycles / span, src, f"Compute waited for its {d} buffer: {word}.")
        rest -= (front + back) * size
        if core.counters and rest > 0:
            # Waits inside the engine. A wait on the unpacker can overlap a buffer wait already counted, so that much comes off
            unpack = min(rest, max(0, _counted(core, "WAITING_FOR_SRCA_VALID", "WAITING_FOR_SRCB_VALID", "WAITING_FOR_UNPACK_IDLE_1") - front * size))
            mine.add("dependency", "unpack-bound", unpack / span, ours, "Math waited for the unpackers to fill its source registers (WAITING_FOR_SRCA_VALID, SRCB_VALID).")
            rest -= unpack
            pack = min(rest, max(0, _counted(core, "WAITING_FOR_NONFULL_SEM_1", "WAITING_FOR_PACK_IDLE_1") - back * size))
            mine.add("dependency", "pack-bound", pack / span, ours, "Math waited for the packer to free the destination registers (WAITING_FOR_NONFULL_SEM_1).")
            rest -= pack
            ready = [v for n, (v, _) in core.counters.items() if n.endswith("INSTRN_AVAILABLE_1")]
            if ready and "THREAD_STALLS_1" in core.counters and timed:
                empty = (b - a) - min(b - a, sum(ready) + core.counters["THREAD_STALLS_1"][0]) - (front + back) * size
                late_ = max(0, min(rest, empty))
                mine.add("frontend", "Tensix instructions not issued in time", late_ / span, ours,
                         "The math thread had no instruction ready and wasn't stalled, outside its buffer waits (INSTRN_AVAILABLE_1, THREAD_STALLS_1).")
        elif not core.counters and pm:
            known = min(rest, pm)
            mine.add("compute", "matrix and vector units", known / span, "modelled", "tt-metal's own model of the operation (PM COMPUTE) needs at least this long.")
    n = len(run.cores)
    for mine in cores.values():
        book.merge(mine, 1 / n)
    grid = int(logs.number(run.row.get("AVAILABLE WORKER CORE COUNT"), 0)) or log.grid or 0
    main = max(book.causes(), key=lambda c: c["share"], default=None)
    if grid and n < FEW * grid and main and main["id"] not in ("launch", "transfer") and max(press.get("dram", 0), press.get("channel", 0)) < noc.FULL * 0.92:
        whole = Book()
        whole.merge(book, n / grid)
        whole.add("occupancy", "cores left unused", 1 - n / grid, ours, f"{run.op} ran on {n} of {grid} cores.")
        book = whole
    limit, why = _limit(run, log, chip, grid or n, math, traffic, span)
    return Told(run, span / clock, book, cores, limit, why, traffic, press)


def _limit(run, log, chip, grid, math, traffic, span):
    """The least time the documented peaks allow for this work, from whichever parts of it the capture shows."""
    sure = [(0.0, "")]
    if math:
        sure.append((math / grid / log.clock, f"{math:.3g} cycles of matrix and vector work spread evenly over {grid} cores"))
    ideal = logs.number(run.row.get("PM IDEAL [ns]"), 0)
    if ideal > 1:
        sure.append((ideal * 1e-9, "tt-metal's model of the operation (PM IDEAL)"))
    if traffic and traffic.dram:
        sure.append((traffic.dram / chip.dram, f"{_bytes(traffic.dram)} at the {chip.dram_note}"))
    best = max(sure)
    return (min(best[0], span / log.clock), best[1])


def _bytes(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.3g} {unit}"
        n /= 1000


def _pick(log, function):
    """The programs a name or a run id means, on the chip where they took longest."""
    runs = log.runs
    if function:
        want = function.strip()
        runs = [r for r in log.runs if want in (str(r.id), r.label)] or [r for r in log.runs if r.op.lower() == want.lower()] or [r for r in log.runs if want.lower() in r.op.lower()]
        if not runs:
            names = sorted({r.op for r in log.runs})
            raise LookupError(f"No operation here is called {want}. There are: {', '.join(names[:20])}{' and more' if len(names) > 20 else ''}.")
    took = defaultdict(int)
    for r in runs:
        took[r.chip] += r.end - r.start
    busiest = max(took, key=took.get)
    return [r for r in runs if r.chip == busiest], runs, len(took)


def record(log, function=None, live=False, subject=None, inputs=None, notes=(), stand_in=False) -> dict:
    """The record for a whole capture, or for one operation in it."""
    ours = "simulated" if stand_in else "measured" if live else "recorded"
    if stand_in:
        notes = ["A STAND-IN produced these logs to test the tool. They say nothing about any chip.", *notes]
    chip = chips.find(log.arch)
    mine, every, nchips = _pick(log, function)
    caveats = [*notes, *log.notes]
    gaps = {}
    if function:
        spans = sorted(mine, key=lambda r: r.end - r.start)
        shown = [spans[(len(spans) - 1) // 2]]
        times = [(r.end - r.start) / log.clock for r in mine]
        value, low, high, samples = times[mine.index(shown[0])], min(times), max(times), len(times)
        if len(mine) > 1:
            caveats.append(f"{shown[0].op} ran {len(mine)} times; the one explained took the middle time.")
    else:
        shown, samples = mine, 1
        gaps, first, said = _gaps(mine, log)
        caveats += said
        value = low = high = sum((r.end - r.start) / log.clock for r in mine) + sum(gaps.values())
        if first:
            caveats.append(f"{first:.3g} s before programs that ran for the first time were left out: they hold compiling, which happens once.")
    told = [explain_run(r, log, chip, ours) for r in shown]
    book = Book()
    for t in told:
        book.merge(t.book, t.seconds / value)
        if id(t.run) in gaps:
            book.add("launch", "gaps between operations", gaps[id(t.run)] / value, ours,
                     "The chip had nothing to run between one program's end and the next one's start: the host was preparing or sending it.")
    limit = sum(t.limit for t in told)
    unknown = sum(t.seconds for t in told if not t.limit)
    causes = book.causes()
    over = sum(c["share"] for c in causes)
    if over > 1:                                        # rounding only: every share is capped where it is made
        for c in causes:
            c["share"] /= over
    for c in causes:
        c["share"] = round(c["share"], 6)
    unexplained = round(max(0.0, 1 - sum(c["share"] for c in causes)), 6)
    if chip is None:
        caveats.append(f"{log.arch} isn't a chip this tool has documented peaks for, so nothing was compared with a limit.")
    elif log.arch.startswith("blackhole") and any(t.traffic for t in told):
        caveats.append("No published table says how much of its DRAM peak Blackhole reaches; Wormhole's 92% stands in when deciding whether memory was full.")
    if "counters" in log.has:
        caveats.append("Each program's end is its last kernel's end: reading the counters adds time after it that an ordinary run doesn't have.")
    caveats += _missing(log, unexplained)
    if any(t.traffic for t in told):
        caveats.append("The NoC trace is of the same program but slows it down, so only its proportions and bytes were used.")
        lost = sum(t.traffic.lost for t in told if t.traffic)
        if lost:
            caveats.append(f"{lost} transfers don't say where they went and count in no link or channel.")
    if limit and unknown > 0.02 * value:
        caveats.append(f"The limit covers only the operations whose work is known; {unknown / value:.0%} of the time is in others.")
    if nchips > 1:
        caveats.append(f"The causes are those of chip {mine[0].chip}, which took longest of {nchips}.")
    units = _units(shown if function else every, told, log, ours, value)
    moves = _moves(told, chip, value, ours, caveats, units, ours)
    rec = {
        "format": 1, "backend": "tt",
        "target": {"name": f"Tenstorrent {chip.name if chip else log.arch}", "detail": f"{log.arch}, {log.clock / 1e6:g} MHz, {log.grid or 'an unknown number of'} compute cores, from {log.path.name}"},
        "subject": subject or {"file": str(log.path), "function": function or "", "digest": hashlib.sha256(log.path.read_bytes()).hexdigest()[:16]},
        "workload": {"inputs": inputs or {}, "generated": False},
        "metric": {"name": "device time" if function else "device time with the gaps between operations", "unit": "s", "value": value, "low": min(low, value), "high": max(high, value), "samples": samples, "source": ours},
        "limit": {"value": limit, "unit": "s", "reason": "; ".join(dict.fromkeys(t.why for t in sorted(told, key=lambda t: -t.limit)[:3] if t.why)), "source": "modelled"} if limit else None,
        "causes": causes, "unexplained": unexplained, "units": units, "lines": _lines(told, gaps, value, log, ours), "moves": moves,
        "stages": _stages(told, value, nchips, ours, caveats), "spans": _spans(told, mine[0].start if not function else shown[0].start, log, ours, caveats),
        "advice": _advice(causes, limit / value if limit else 0, book, told, unexplained), "caveats": caveats, "answer": "",
    }
    rec["answer"] = _answer(rec, told, function)
    return rec


def _gaps(runs, log):
    """Seconds the chip stood idle before each program, by id, the seconds before those that ran for the first time, and what to say of them."""
    gaps, seen, first, notes = {}, set(), 0.0, []
    for a, b in zip([None, *runs], runs):
        gap = max(0, b.start - a.free) / log.clock if a else 0
        if b.row.get("PROGRAM CACHE HIT") == "False" or b.kind not in seen:
            first += gap
        elif gap:
            gaps[id(b)] = gap
        seen.add(b.kind)
    bare = [r for r in runs if r.id == 0]
    if len(bare) > 1:           # nothing names these, so two different programs on the same cores look like one that ran twice
        more = max(0, (log.programs or 0) - len({r.kind for r in bare}))
        for r in sorted((r for r in bare if id(r) in gaps), key=lambda r: -gaps[id(r)])[:more]:
            first += gaps.pop(id(r))
            notes = [f"{log.programs} different programs were built and the log doesn't say before which runs, so the longest gaps were taken to be where."]
        if log.programs is None:
            notes = ["The programs have no names and no Inspector log says how many were built, so a gap between two of them may hold compiling."]
    return gaps, first, notes


def cost(log, function=None) -> float:
    """The headline cost alone, in seconds."""
    mine = _pick(log, function)[0]
    times = [(r.end - r.start) / log.clock for r in mine]
    return median(times) if function else sum(times) + sum(_gaps(mine, log)[0].values())


def _missing(log, unexplained):
    """What to capture next, when something is unexplained."""
    out = []
    if unexplained <= 0.05:
        return out
    if not log.has & {"front", "back"}:
        out.append("The log has no buffer waits: run with TT_METAL_PROFILER_SUM=1 (or, on Blackhole, the streaming profiler) to see compute waiting for data.")
    if "counters" not in log.has:
        out.append("The log has no hardware counters: run with TT_METAL_PROFILE_PERF_COUNTERS=39 to see how busy the matrix unit was.")
    if "noc" not in log.has:
        out.append("There is no NoC trace: run once more with TT_METAL_DEVICE_PROFILER_NOC_EVENTS=1 to see what the data-movement cores waited for.")
    if out:
        out.append(f"`{CAPTURE}` does all of these.")
    return out


def _units(runs, told, log, ours, value):
    """Chips, their cores and each core's five RISC-V cores, over all the programs shown."""
    clock, busy, own, kernel, waits = log.clock, defaultdict(float), defaultdict(Book), defaultdict(float), defaultdict(float)
    cores = defaultdict(set)
    for r in runs:
        for xy, c in r.cores.items():
            cores[r.chip].add(xy)
            for risc, (s, e) in c.kernel.items():
                kernel[r.chip, xy, risc] += (e - s) / clock
                for kind in ("front", "back", "sem"):
                    waits[r.chip, xy, risc, kind] += min(e - s, c.waits.get((risc, kind), 0)) / clock
            s, e = min(s for s, _ in c.kernel.values()), max(e for _, e in c.kernel.values())
            wait = min(e - s, c.waits.get(("TRISC_0", "front"), 0) + c.waits.get(("TRISC_2", "back"), 0))
            busy[r.chip, xy] += (e - s - wait) / clock
    for t in told:
        for xy, b in t.cores.items():
            own[t.run.chip, xy].merge(b, t.seconds / value)
    out, all_ = [], sum(busy.values()) or 1
    for chip in sorted(cores):
        mine = [busy[chip, xy] for xy in cores[chip]]
        out.append({"id": f"chip{chip}", "kind": "chip", "parent": None, "busy": min(1.0, sum((r.end - r.start) / clock for r in runs if r.chip == chip) / value),
                    "share": round(min(1.0, sum(mine) / all_), 6), "causes": [], "source": ours})
        for xy in sorted(cores[chip], key=lambda p: (p[1], p[0])):
            me = f"chip{chip}/{xy[0]}-{xy[1]}"
            out.append({"id": me, "kind": "Tensix core", "parent": f"chip{chip}", "busy": min(1.0, round(busy[chip, xy] / value, 6)),
                        "share": round(busy[chip, xy] / all_, 6), "causes": own[chip, xy].short(), "source": ours})
            for risc in logs.RISCS:
                if (chip, xy, risc) not in kernel:
                    continue
                k = kernel[chip, xy, risc]
                buffers = min(k, waits[chip, xy, risc, "front"] + waits[chip, xy, risc, "back"])
                signals = min(k - buffers, waits[chip, xy, risc, "sem"])
                causes = [{"id": i, "share": round(min(1.0, w / value), 6)} for i, w in (("dependency", buffers), ("sync", signals)) if w > 0]
                out.append({"id": f"{me}/{risc}", "kind": "RISC-V core", "parent": me, "busy": min(1.0, round((k - buffers - signals) / value, 6)),
                            "share": round((k - buffers - signals) / all_ / 5, 6), "causes": causes, "source": ours})
    return out


def _moves(told, chip, value, ours, caveats, units, source):
    total = defaultdict(int)
    ids = {u["id"] for u in units}
    for t in told:
        if t.traffic:
            for (a, b), n in t.traffic.pairs.items():
                total[t.run.chip, a, b] += n
    if not total:
        caveats.append("There is no NoC trace in this capture, so data movement isn't shown.")
        return []

    def name(c, end):
        me = f"chip{c}/dram{end[1]}" if end[0] == "dram" else f"chip{c}/{end[0]}-{end[1]}"
        if me not in ids:
            ids.add(me)
            units.append({"id": me, "kind": "DRAM controller" if end[0] == "dram" else "NoC node", "parent": f"chip{c}", "busy": 0.0, "share": 0.0, "causes": [], "source": ours})
        return me
    each = chip.dram / len(chip.channels)
    link = chip.link * chip.clock
    rows = sorted(total.items(), key=lambda kv: -kv[1])
    out = []
    for (c, a, b), n in rows[:MOVES]:
        top = each if "dram" in (a[0], b[0]) else link
        out.append({"from": name(c, a), "to": name(c, b), "bytes": n, "busy": round(min(1.0, n / value / top), 6), "limit": top, "source": source})
    if len(rows) > MOVES:
        caveats.append(f"Only the {MOVES} largest of {len(rows)} routes are listed.")
    caveats.append("How busy a route was is its recorded bytes over the documented peak, not a reading of the link.")
    loads = defaultdict(int)
    for (c, a, b), n in total.items():
        for end in (a, b):
            if end[0] == "dram":
                loads[f"chip{c}/dram{end[1]}"] += n
    for u in units:
        if u["id"] in loads:
            u["busy"], u["source"] = round(min(1.0, loads[u["id"]] / value / each), 6), "modelled"
    return out


def _spans(told, zero, log, ours, caveats):
    """Each operation on its chip; for a single operation, each RISC-V core's kernel, the program's own zones and the timed waits."""
    at = lambda t: max(0.0, (t - zero) / log.clock)     # noqa: E731
    out = []
    if len(told) > 1:
        return [{"unit": f"chip{t.run.chip}", "name": t.run.op, "start": at(t.run.start), "end": at(t.run.end), "cause": None, "source": ours} for t in told[:SPANS]]
    r = told[0].run
    word = {"front": "dependency", "back": "dependency", "sem": "sync"}
    compute = r.kernels.get("compute", [])      # reports don't say which data-movement core ran which file
    name = lambda risc: f"kernel {_file(compute[0])}" if risc.startswith("TRISC") and len(compute) == 1 else "kernel"     # noqa: E731
    for xy, c in r.cores.items():
        me = f"chip{r.chip}/{xy[0]}-{xy[1]}"
        out += [{"unit": f"{me}/{risc}", "name": name(risc), "start": at(s), "end": at(e), "cause": None, "source": ours} for risc, (s, e) in c.kernel.items()]
    zones = [(z, xy) for xy, c in r.cores.items() for z in c.zones if z.risc in c.kernel]
    zones.sort(key=lambda p: p[0].start - p[0].end)
    if len(out) + len(zones) > SPANS:
        caveats.append(f"Only the longest of {len(zones)} zones are listed.")
    out += [{"unit": f"chip{r.chip}/{xy[0]}-{xy[1]}/{z.risc}", "name": z.name, "start": at(z.start), "end": at(z.end), "cause": word.get(logs.WAITS.get(z.name)), "source": ours}
            for z, xy in zones[:max(0, SPANS - len(out))]]
    return out


def _file(path):
    """A kernel's file for a reader. tt-lang writes a file for each thread of the program, and the thread is what its author knows."""
    m = logs.TTLANG.search(path)
    return f"tt-lang thread {m[1]}" if m else Path(path).name


def _kernels(run, most=4):
    files = list(dict.fromkeys(_file(f) for k in run.kernels.values() for f in k))
    return ", ".join(files[:most]) + (f" and {len(files) - most} more" if len(files) > most else "")


def _stages(told, value, nchips, ours, caveats):
    """One stage for each operation, with the kernels it ran: the name its caller knows, and the code that took the time."""
    by = defaultdict(list)
    for t in told:
        kernels = _kernels(t.run)
        by[f"{t.run.op} (kernels: {kernels})" if kernels else t.run.op].append(t)
    out = []
    for name, ts in by.items():
        took, book = sum(t.seconds for t in ts), Book()
        for t in ts:
            book.merge(t.book, t.seconds / took if took else 0)
        share = min(1.0, took / value)
        known = all(t.limit for t in ts)
        traced = [t.traffic for t in ts if t.traffic]
        out.append({"name": name, "parent": None, "share": round(share, 6), "causes": book.short(), "source": ours,
                    "limit": {"value": sum(t.limit for t in ts), "unit": "s", "reason": next((t.why for t in ts if t.why), "documented peaks"), "source": "modelled"} if known else None,
                    "bytes": sum(sum(t.pairs.values()) for t in traced) if len(traced) == len(ts) else None,
                    # One chip runs one program at a time, so half of one is that much less. With more chips another can still hold the run up
                    "saves": {"low": 0 if nchips > 1 else round(share / 2, 6), "high": round(share / 2, 6), "source": "modelled"}})
    out.sort(key=lambda s: -s["share"])
    if len(out) > STAGES:
        caveats.append(f"Only the {STAGES} longest of {len(out)} operations are listed.")
    return out[:STAGES]


def _lines(told, gaps, value, log, ours):
    """The Python that called each operation, and the zones a kernel's author marked."""
    out = {}
    for t in told:
        for f, n in t.run.calls[:1]:
            share, b = out.setdefault((f, n), [0.0, Book()])
            took = t.seconds + gaps.get(id(t.run), 0)
            out[f, n][0] = share + took / value
            b.merge(t.book, t.seconds)
            b.add("launch", "", gaps.get(id(t.run), 0), ours)
        per = 1 / len(t.run.cores) / log.clock / value
        for c in t.run.cores.values():
            done = {}           # zones on one line can be inside each other: count that time once
            for z in sorted(c.zones, key=lambda z: (z.start, -z.end)):
                if z.line and z.file and z.name not in logs.WAITS:
                    row = out.setdefault((z.file, z.line), [0.0, Book()])
                    key = z.risc, z.file, z.line
                    row[0] += max(0, z.end - max(z.start, done.get(key, 0))) * per
                    done[key] = max(z.end, done.get(key, 0))
                    if BUFFER.search(z.name):
                        row[1].add("dependency", "waiting on a circular buffer", (z.end - z.start) * per * value, ours)
    rows = []
    for (f, n), (share, b) in out.items():
        whole = share * value or 1
        rows.append({"file": f, "line": n, "share": round(min(1.0, share), 6), "source": ours,
                     "causes": [{"id": c["id"], "share": round(min(1.0, c["share"] / whole), 6)} for c in b.short()]})
    return sorted(rows, key=lambda r: -r["share"])[:200]


# What to try, and the part of a cause's time it can take away: least and most. These are rules, to be checked on a card
FIXES = [
    ("memory", "DRAM bandwidth", "Keep tensors that are used again in L1 (a sharded or L1 memory config), or store them as bfloat8_b, which moves about half the bytes.", 0.3, 1.0),
    ("memory", "one DRAM channel", "Spread the data over every DRAM channel: use an interleaved DRAM memory config, or more pages.", 0.5, 1.0),
    ("memory", "NoC congestion", "Move data on both NoCs, place readers near the DRAM channel they read, and multicast what many cores need.", 0.3, 0.9),
    ("memory", "small NoC transfers", "Read whole pages in one transfer instead of small pieces, and issue several before the barrier.", 0.5, 1.0),
    ("memory", "waiting for one transfer", "Issue several transfers before each barrier, with a circular buffer that holds that many pages.", 0.4, 1.0),
    ("dependency", "waiting on a circular buffer", "Give the buffer at least two blocks so both sides can work at once, and capture a NoC trace to see why the data was late.", 0.2, 1.0),
    ("dependency", "unpack-bound", "Unpack less for each result: use a smaller data format (bfloat8_b), or larger blocks so a source stays in its register.", 0.2, 0.8),
    ("dependency", "pack-bound", "Pack less often: use a larger destination block (half sync, 16-bit), or let the packer accumulate in L1.", 0.2, 0.8),
    ("frontend", "", "Keep the loop in the matrix unit: use the block versions of the compute calls, and take reconfiguring out of the inner loop.", 0.2, 0.9),
    ("scalar", "", "Move that work from the data-movement core to a compute kernel, where a tile is worked on at once.", 0.5, 1.0),
    ("sync", "", "Let cores wait less for each other: multicast from one core instead of a chain, and signal once a block instead of once a tile.", 0.3, 1.0),
    ("imbalance", "", "Divide the tiles evenly over the cores (split_work_to_cores), or give the slow cores less.", 0.5, 1.0),
    ("occupancy", "", "Run it on the whole grid: pass a larger core grid, or a memory config whose shards cover it.", 0.6, 1.0),
    ("launch", "gaps between operations", "Join small operations into one, keep the program cache warm, and record the loop as a trace so the host sends it once.", 0.4, 1.0),
    ("launch", "", "Give each program more work, so starting it matters less.", 0.3, 1.0),
    ("transfer", "", "Send less between chips, use more links, or overlap the transfer with compute.", 0.2, 0.8),
    ("compute", "", "Use a lower math fidelity (HiFi2 or LoFi) if the result stays accurate enough; each step down takes one pass fewer.", 0.0, 0.75),
]


def _advice(causes, floor, book, told, unexplained):
    out = []
    for c in causes[:4]:
        if c["share"] < 0.05:
            continue
        fix = next((f for f in FIXES if f[0] == c["id"] and c.get("detail", "").startswith(f[1])), None)
        if not fix or c["id"] == "compute" and all(t.run.row.get("MATH FIDELITY", "") == "LoFi" for t in told):
            continue            # LoFi has no cheaper step
        _, _, words, least, most = fix
        share = sum(p.share for d, p in book.by_cause()[c["id"]] if d.startswith(fix[1])) or c["share"]
        low = max(1 - share * most, floor if c["id"] != "compute" else 0.0, 0.0)
        out.append({"cause": c["id"], "try": words, "predicted": {"low": round(low, 4), "high": round(max(low, 1 - share * least), 4)},
                    "why": f"{share:.0%} of the time is {c['detail']}. The range is a rule from documented behaviour, not yet checked on a card."})
    return out


def _answer(rec, told, function):
    if function or len(told) == 1:
        kernels = _kernels(told[0].run)
        what = told[0].run.op[:1].upper() + told[0].run.op[1:] + (f" (kernels: {kernels})" if kernels else "")
    else:
        what = f"{len(told)} programs"
    took = _time(rec["metric"]["value"])
    top = rec["causes"][0] if rec["causes"] else None
    limit = f" The documented peaks allow {_time(rec['limit']['value'])}." if rec["limit"] else ""
    if len(rec["stages"]) > 1 and rec["stages"][0]["share"] >= 0.2:
        limit += f" {rec['stages'][0]['share']:.0%} of the time was {rec['stages'][0]['name']}."
    if not top or top["share"] <= rec["unexplained"]:
        return f"{what} took {took}, and this capture can't say why: {rec['unexplained']:.0%} of the time is unexplained.{limit}"
    if top["id"] == "compute":
        return f"{what} took {took} and spent {'most' if top['share'] >= 0.5 else 'the largest part'} of it on math ({top['share']:.0%}), which is the useful work.{limit}"
    return f"{what} took {took} and lost most to {top['detail']} ({top['share']:.0%} of the time).{limit}"


def _time(s):
    for unit, k in (("s", 1), ("ms", 1e3), ("us", 1e6)):
        if s * k >= 1:
            return f"{s * k:.3g} {unit}"
    return f"{s * 1e9:.3g} ns"
