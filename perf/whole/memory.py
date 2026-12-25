"""What the memory of a watched program was for: replays what memory.h wrote, and compares it with what the kernel counted."""
from __future__ import annotations

import math
import os
from bisect import bisect_left, bisect_right
from collections import defaultdict

import flame as F

from . import others
from . import records as R
from .names import LIBRARY_CODE, SYSTEM

PAGE = 16384
MOMENTS = 40
GO_MEAN = 64 << 10                     # as memory.h sets it
SMALL = 512                             # Python's own blocks; a larger one it gets from malloc (Objects/obmalloc.c)
EVAL = ("_TAIL_CALL_", "_PyEval_EvalFrame", "_PyEval_Vector", "PyEval_EvalCode")
PLUMBING = {"operator new(unsigned long)", "operator new[](unsigned long)", "operator new(unsigned long, std::align_val_t)", "_Znwm", "_Znam", "__rust_alloc", "__rustc::__rust_alloc", "__rustc::__rdl_alloc", "__rdl_alloc", "alloc::alloc::alloc",
            "swift_slowAlloc", "swift::swift_slowAllocTyped(unsigned long, unsigned long, unsigned long long)", "PyMem_Malloc", "PyMem_Realloc", "PyMem_Calloc", "PyObject_Malloc", "PyObject_Realloc", "PyObject_Calloc", "PyMem_RawMalloc", "PyMem_RawCalloc",
            "PyMem_RawRealloc", "_PyMem_RawMalloc", "_PyMem_RawCalloc", "_PyMem_RawRealloc", "malloc", "calloc", "realloc"}
OURS, FREE, ARENAS, STACKS, DATA, GAP = "this profiler", "malloc's own: freed, or not handed out yet", "Python's own: freed, or not handed out yet", "thread stacks", "the program's and its libraries' own data", "unexplained"
GRAPHICS = {57, 58, 88, 100, 101}                                       # IOSurface, IOAccelerator and their like (mach/vm_statistics.h)
TAGS = {30: STACKS, 31: "thread guards", 33: DATA, 34: DATA, 35: DATA, 36: DATA, 60: DATA, 61: DATA, 73: "macOS's own tables", 255: "memory a JavaScript engine named"}


def frames_of(names, stack, plumbing=True) -> list[tuple]:
    """A kept stack as frames for a flame, the outermost first. In a Python program: its Python calls, then the C functions that the innermost one was in."""
    native, python = stack
    out = []
    if python and not names.codes.get(python[0][0], (0,) * 5)[4]:
        native = ()                             # JavaScript: its engine's own calls are left out
    for pc in native:
        path = names.image(pc)[1]
        inner = os.path.basename(path)
        if inner in ("watch.dylib", "dyld") and (out or plumbing) or inner == "watch.dylib" or (plumbing and inner == "libsystem_malloc.dylib"):
            continue
        rows = names.known.get(pc) or [("", "", 0)]
        rows = rows[:1] if pc & 3 else rows     # from Go's sampler (memory.h), which has an entry for each inlined call already
        if python and any(r[0].startswith(EVAL) for r in rows):
            break
        for name, file, line in rows:
            if plumbing and not out and name in PLUMBING:
                continue
            kind = "system" if path.startswith(SYSTEM) else "own" if file and not LIBRARY_CODE.search(file) else "library" if file or path != names.program else "own"
            out.append((name or f"unknown, in {inner or 'code made while it ran'}", file, line, kind))
    from .names import python_line              # late, to keep the two apart
    for code, offset in python:
        c = names.codes.get(code)
        if c:
            out.append((c[1], os.path.abspath(c[0]) if not c[0].startswith(("<", "node:")) else "", python_line(c, offset), "library" if LIBRARY_CODE.search(c[0]) else "own"))
    if len(native) >= R.NATIVE and not python or len(python) >= R.PYTHON:
        out.append(("deeper calls, not kept", "", 0, "part"))
    return out[::-1] or [("unknown", "", 0, "library")]


class Replay:
    """The memory one process held at chosen moments, and what it asked for in all."""

    def __init__(self, p, moments):
        self.p, self.lost = p, 0
        self.bytes, self.count = defaultdict(lambda: [0.0, 0.0]), defaultdict(lambda: [0.0, 0.0])
        self.at, self.levels = {}, []
        heap, big, blocks, maps = defaultdict(lambda: [0.0, 0.0]), defaultdict(lambda: [0.0, 0.0]), defaultdict(list), {}
        total, step = 0.0, 0
        events = sorted(p.events, key=lambda e: e[:2])
        moments = sorted(moments)
        chances = {}

        def keep(until):
            while moments and moments[0] <= until:
                self.at[moments.pop(0)] = ({s: tuple(v) for s, v in heap.items() if v[0] > 0.5}, {s: tuple(v) for s, v in big.items() if v[0] > 0.5}, list(maps.values()))
        every = max(1, len(events) // 400)
        for e in events:
            t, _, kind = e[:3]
            t *= R.TICK
            keep(t - 1e-12)
            if kind == R.ALLOC:
                _, _, _, address, n, mean, flags, stack = e
                key = n, mean
                if key not in chances:
                    chance = -math.expm1(-max(1, n) / mean)
                    chances[key] = 1 / chance
                w = chances[key]
                var = w * w - w
                for table, v in ((self.bytes, n), (self.count, 1)):
                    table[stack][0] += v * w
                    table[stack][1] += v * v * var
                if flags >> 8:
                    small = flags & 1 and n <= SMALL
                    blocks[address].append((small, stack, n * w, n * n * var))
                    side = heap if small else big
                    side[stack][0] += n * w
                    side[stack][1] += n * n * var
                    total += n * w
                else:
                    self.lost += 1
            elif kind == R.FREE:
                had = blocks.get(e[3])
                if had:
                    small, stack, v, var = had.pop(0)
                    side = heap if small else big
                    side[stack][0] -= v
                    side[stack][1] -= var
                    total -= v
            elif kind == R.MAP:
                _, _, _, address, n, flags, stack = e
                cut(maps, address, n)
                maps[address] = (address, n, flags, stack)
                if not flags & 256:
                    self.count[stack][0] += 1
            else:
                cut(maps, e[3], e[4])
            step += 1
            if step % every == 0:
                self.levels.append((t, max(0.0, total)))
        keep(math.inf)


def cut(maps, address, n):
    """Take a range out of what is mapped."""
    end = address + n
    for start in [s for s, m in maps.items() if s < end and s + m[1] > address]:
        s, size, flags, stack = maps.pop(start)
        if s < address:
            maps[s] = (s, address - s, flags, stack)
        if s + size > end:
            maps[end] = (end, s + size - end, flags, stack)


def nearest(p, t):
    """The walk through the process's memory closest to a time: (when, footprint, rows)."""
    if not p.regions:
        return None
    k = min(p.regions, key=lambda k: abs(k * R.TICK - t))
    rows, first = p.regions[k][2], p.regions[min(p.regions)][2]
    return k * R.TICK, p.regions[k][0], rows if rows is first else rows + [r for r in first if r[1] > 8 << 20 and r[2] >> 8 & 1]       # what only the first walk counts


def at(rows, t, column=1):
    i = bisect_right(rows, (t, math.inf)) - 1
    return rows[max(0, i)][column] if rows else 0


def go_rows(p, near):
    """What Go's sampler counted by one look, as (stack, size, up, allocated, held): numbers of objects sampled, each worth `up`."""
    rows = p.goheap[near]
    wide = all(w[4] == w[2] * w[1] and w[5] == w[3] * w[1] for w in rows)               # until Go 1.26 each count is followed by its bytes; now there are only the counts
    step = 4 if wide else 2
    for stack, size, *w in rows:                                                        # a finished cycle of the garbage collector and three that aren't
        made, gone = (sum(w[i] for i in range(k, 4 * step, step)) for k in (0, 1))
        yield stack, size, 1 / -math.expm1(-max(1, size) / GO_MEAN), made, max(0, made - gone)


def copy_near(copies, t, room) -> tuple:
    """The copy of a JavaScript heap that tells most of a moment: (its time, its rows, whether the one on the other side of the moment tells something else).

    Copies are rare, and what a program holds can come or go between two. Of the last before the moment and the first after it, the fuller one is nearer the truth,
    as long as it fits into the memory the engine had then: an early copy of an almost empty heap would call everything made since garbage."""
    copies = sorted(copies, key=lambda c: c[0])
    size = lambda c: sum(v for _, v, _ in c[1])  # noqa: E731
    sides = [c for c in ([c for c in copies if c[0] <= t][-1:] + [c for c in copies if c[0] > t][:1])]
    fit = [c for c in sides if size(c) <= room] or [min(sides, key=size)]
    best = max(fit, key=size)
    return (*best, max(size(c) for c in sides) - min(size(c) for c in sides) > 0.1 * max(size(best), 1e6))


def engine(p, names, t, room) -> tuple | None:
    """What Go or a JavaScript engine held in its own heap near a time, from its own sampler: (whose, [(stack, bytes, variance)]). None when it has none. `room` is the memory its heap had."""
    near = min(p.goheap, key=lambda k: abs(k * R.TICK - t), default=None)
    if near is not None:
        return "Go", [(stack, n * size * up, n * size * size * (up * up - up)) for stack, size, up, _, n in go_rows(p, near) if n]
    if p.jsheap:
        when, rows, unsure = copy_near(p.jsheap, t, room)
        p.jslook[t] = (when, unsure)
        return "the JavaScript engine", [(others.place(p, (), *lines), v, var) for lines, v, var in rows]
    return None


def of_engine(names, stack) -> bool:
    """Whether a mapping is an engine's heap: its own functions asked for it."""
    return names.go or any(f.startswith(("v8::", "node::", "cppgc::")) for f in names.functions(stack))


def account(p, held, walk, names=None) -> tuple[dict, dict]:
    """What the footprint at a moment is made of: ({stack: (bytes, variance)}, {name of a part without a stack: bytes}). The parts add up to the regions' sum."""
    small, big, maps = held
    by, parts = defaultdict(lambda: [0.0, 0.0]), defaultdict(float)
    for table in (small, big):
        for s, (v, var) in table.items():
            by[s][0] += v
            by[s][1] += var
    if not walk:
        return by, parts
    maps = sorted(maps)
    starts, images = [m[0] for m in maps], sorted(i[0] for i in p.images)
    malloc = arenas = mapped = 0.0
    own_heap = names and (p.goheap or p.jsheap)
    for a, size, bits, pages in walk[2]:
        own, tag = (pages & 0xFFFFFFFF) * PAGE, bits & 0xFF
        if not own or p.log <= a < p.log + R.LOG_SIZE or (bits >> 8 & 1 and bits >> 16 & 0xFF in (4, 5)):     # a file shared with others is not in the footprint
            continue
        if 1 <= tag <= 13:
            malloc += own
        elif tag == 240:
            parts[OURS] += own
        else:
            i, over = max(0, bisect_right(starts, a) - 1), []
            while i < len(maps) and maps[i][0] < a + size:
                both = min(a + size, maps[i][0] + maps[i][1]) - max(a, maps[i][0])
                if both > 0:
                    over.append((both, maps[i]))
                i += 1
            whole = sum(o for o, _ in over)
            for both, m in over:                    # neighbours can be one region
                if own_heap and of_engine(names, p.stacks.get(m[3], ((), ()))):
                    mapped += own * both / whole
                    continue
                if m[2] & 512:
                    arenas += own * both / whole
                elif tag in GRAPHICS:
                    parts["graphics memory"] += own * both / whole
                else:
                    by[m[3]][0] += own * both / whole
            if not over:
                i = bisect_right(images, a) - 1
                name = TAGS.get(tag) or ("graphics memory" if tag in GRAPHICS else DATA if 0x180000000 <= a < 0x300000000 or (i >= 0 and a - images[i] < 1 << 30) else f"memory macOS calls number {tag}")
                parts[name] += own
    if own_heap:
        whose, rows = engine(p, names, walk[0], mapped)
        live = sum(v for _, v, _ in rows)
        for s, v, var in rows:
            by[s][0] += v
            by[s][1] += var
        parts[f"{whose}'s own: garbage not collected yet, and free space"] = mapped - live
    parts[FREE] = malloc - sum(v for v, _ in big.values())
    if arenas or small:
        parts[ARENAS] = arenas - sum(v for v, _ in small.values())
    return by, parts


def explain(processes, names, maker, begun) -> dict | None:
    """Adds memory to a flame, and returns the record's `memory`. None when the library wrote none."""
    ps = [p for p in processes if p.held]
    if not ps:
        return None
    final = {p.pid: p for p in sorted(ps, key=lambda p: p.loaded)}             # a program that became another one holds nothing any more
    rows = {p: sorted(h[:3] for h in p.held) for p in ps}
    last = {p: p.ended or p.last for p in ps}

    def foot(t):
        return sum(at(rows[p], t) for p in ps if rows[p][0][0] <= t <= last[p] + 0.005)
    peak = max((h[0] for r in rows.values() for h in r), key=foot)
    near = [k * R.TICK for p in ps for k in p.regions if foot(k * R.TICK) >= 0.95 * foot(peak)]            # the look at its regions says what else is in the footprint
    peak = max(near, key=foot, default=peak)
    start, end = min(p.loaded for p in ps), max(last.values())
    grid = sorted({peak, *(start + (end - start) * (i + 1) / MOMENTS for i in range(MOMENTS))})
    ends = {p: max((k * R.TICK for k, v in p.regions.items() if v[1]), default=None) for p in ps}
    many = len({p.pid for p in ps}) > 1
    replays = {p: Replay(p, [t for t in {*grid, *([ends[p]] if ends[p] else [])} if t <= last[p] + 1]) for p in ps}
    kept = {}

    def number(p, stack):
        k = p, stack
        if k not in kept:
            path = frames_of(names[p], p.stacks.get(stack, ((), ())))
            kept[k] = maker.stack([*root(p), *path])
        return kept[k]

    def root(p):
        return [(f"{os.path.basename(p.program) or 'process'} {p.pid}", "", 0, "part")] if many else []

    def moment(t, of) -> tuple[dict, dict, float]:
        """({stack: (bytes, variance)}, {part: bytes}, footprint) for some processes at a time each."""
        values, parts, whole = defaultdict(lambda: [0.0, 0.0]), defaultdict(float), 0.0
        moment.drawn = 0.0                      # parts that have a box: of two processes, one can have a part above zero and one below
        for p in of:
            when = t if t is not None else ends[p]
            walk = nearest(p, when)
            by, more = account(p, replays[p].at[when], walk, names[p])
            f = walk[1] if walk and abs(walk[0] - when) < 1e-9 else at(rows[p], when)
            for s, (v, var) in by.items():
                got = values[number(p, s)]
                got[0] += v
                got[1] += var
            whole += f
            more[GAP] = f - sum(v for v, _ in by.values()) - sum(more.values())
            for n, v in more.items():
                parts[n] += v
                if v > 0:
                    moment.drawn += v
                    values[maker.stack([*root(p), (n, "", 0, "part")])][0] += v
        return values, parts, whole

    def alive(t):
        return [p for p in ps if p.loaded <= t <= last[p] + 0.005 and t in replays[p].at]
    of_go = [0.0, 0.0]
    for p in ps:
        if p.goheap:
            r = replays[p]
            for stack, size, up, n, _ in go_rows(p, max(p.goheap)):
                for i, (table, v) in enumerate(((r.bytes, size), (r.count, 1))):
                    table[stack][0] += n * v * up
                    table[stack][1] += n * v * v * (up * up - up)
                    of_go[i] += n * v * up
    memory = {"unit": "B", "source": "sampled", "physical": physical()}
    for name, title, t, of in (("peak", "Held at the peak", peak, alive(peak)), ("end", "Still held at exit", None, [p for p in final.values() if ends[p]])):
        if not of:
            continue
        values, parts, whole = moment(t, of)
        given = sum(v for v, _ in values.values()) - moment.drawn
        untouched = -sum(v for n, v in parts.items() if v < 0 and n != GAP)
        ours = parts.get(OURS, 0.0)
        said = (f"{seconds(peak - begun)[0].upper()}{seconds(peak - begun)[1:]} after the start" if name == "peak" else "When the program ended. That isn't always a leak: memory in use to the end is here too") + f". Without this profiler's own it is {F.amount(whole - ours, 'B')} in memory."
        if untouched > 0.02 * whole:
            said += f" {F.amount(untouched, 'B')} of what it asked for was never touched, so it takes no memory: the boxes show what was asked for."
        maker.width(name, title, "B", "sampled", values, said, total=round(sum(v for v, _ in values.values())))
        order = [("asked for by calls that are known", given), *sorted(((n, v) for n, v in parts.items() if n != GAP and abs(v) >= 1), key=lambda x: -abs(x[1])), (GAP, parts.get(GAP, 0.0))]
        memory[name] = {"footprint": round(whole), "program": round(whole - ours), "at": round(peak - begun, 6) if name == "peak" else None, "error": round(1.96 * math.sqrt(sum(max(0.0, var) for _, var in values.values()))),
                        "parts": [{"name": n if v >= 0 or n == GAP else "asked for and never touched", "bytes": round(v), "source": "sampled" if n in (FREE, ARENAS) or "'s own:" in n or not i else "measured"} for i, (n, v) in enumerate(order)]}
    for ident, title, unit, table in (("bytes", "Allocated over the run", "B", "bytes"), ("count", "Number of allocations", "allocations", "count")):
        values = defaultdict(lambda: [0.0, 0.0])
        for p in ps:
            for s, (v, var) in getattr(replays[p], table).items():
                got = values[number(p, s)]
                got[0] += v
                got[1] += var
        k = 0 if ident == "count" else 1
        exact = sum(p.heap[k] + p.heap[k + 2] for p in ps)
        go = of_go[ident == "count"]
        memory["allocations" if ident == "count" else "allocated"] = round(exact + go)
        said = f"{F.amount(exact, unit)} were counted{f', and Go made about {F.amount(go, unit)} in its own heap' if go else ''}. The paths are from a sample of them, and add up to {F.amount(sum(v for v, _ in values.values()), unit)}."
        maker.width(ident, title, unit, "sampled", values, said)
    for t in grid:
        of = alive(t)
        if of:
            values, parts, whole = moment(t, of)
            maker.moments.append({"t": round(t - begun, 6), "peak": t == peak, "total": round(whole), "values": values})
    times = thin(sorted({h[0] for r in rows.values() for h in r}))
    maker.series += [{"id": "footprint", "name": "In memory (footprint)", "unit": "B", "source": "measured", "points": [[round(t - begun, 6), foot(t)] for t in times]},
                     {"id": "resident", "name": "Resident, files included", "unit": "B", "source": "measured", "points": [[round(t - begun, 6), sum(at(rows[p], t, 2) for p in ps if rows[p][0][0] <= t <= last[p] + 0.005)] for t in times]},
                     {"id": "allocated", "name": "Asked for and not freed", "unit": "B", "source": "sampled", "points": levels(replays, last, begun)}]
    top = max(p.held[-1][6] for p in ps) if not many else None          # with several processes their peaks are at different times
    memory["kernel_peak"] = top
    memory["notes"] = notes(memory, ps, replays, names, top, begun)
    return memory


def levels(replays, last, begun) -> list:
    """The estimate of what was asked for and not freed, over all processes."""
    out, now, rows = [], {}, sorted((t, i, v) for i, (p, r) in enumerate(replays.items()) for t, v in [*r.levels, (last[p] + 1e-6, 0.0)])
    for t, i, v in rows:
        now[i] = v
        out.append([round(t - begun, 6), round(sum(now.values()))])
    return thin(out[:-1])


def thin(rows, most=600):
    step = max(1, len(rows) // most)
    return rows[::step] + ([rows[-1]] if rows and (len(rows) - 1) % step else [])


def notes(memory, ps, replays, names, top, begun=0.0) -> list[str]:
    out = []
    peak = memory.get("peak")
    if peak and top and top > 1.05 * peak["footprint"]:
        out.append(f"The kernel saw a higher peak, {F.amount(top, 'B')}, for a moment too short to look at. The paths are for {F.amount(peak['footprint'], 'B')}.")
    if peak and abs(peak["parts"][-1]["bytes"]) > 0.1 * max(1, peak["program"]):
        out.append(f"{F.amount(abs(peak['parts'][-1]['bytes']), 'B')} of the peak is unexplained: the look at the regions was not at the same moment, or the memory isn't in one of them.")
    if sum(r.lost for r in replays.values()):
        out.append("Some sampled allocations had no room in the table: what is held is a little more than shown.")
    if any(os.path.basename(p.program) == "node" for p in ps):
        out.append("JavaScript objects are from V8's own sampler, " + ("in the main thread only: what is held, not what was allocated and dropped, so they are missing from the two widths that count allocations. A line is where its function begins. "
                   "A Buffer's bytes are counted, without the JavaScript line that asked." if any(p.jsheap for p in ps) else "which wrote nothing here: the program was stopped, or left without its exit event. They show as memory the engine mapped."))
    for when, t in ((p.jslook[t][0], t) for p in ps for t in sorted(p.jslook) if p.jslook[t][1] and peak and abs(t - begun - peak["at"]) < 0.05):
        out.append(f"The JavaScript objects at the peak are from a copy {seconds(abs(when - t))} {'after' if when > t else 'before'} it, and the copy on the other side of the peak held something else. Some of them may not have been there at the peak itself.")
        break
    if any(p.goheap for p in ps):
        out.append("Go's objects are from Go's own heap sampler, which was switched on for this run. What is held includes garbage not collected yet.")
    elif any(names[p].go for p in ps):
        out.append("Go's objects can't be seen in this program: it is stripped, or sets its own profile rate. They show as memory the runtime mapped.")
    if any(os.path.basename(p.program) == "java" for p in ps):
        out.append("Java objects are in the virtual machine's own heap: it shows here as memory the machine mapped, without the lines that made them.")
    if any(p.how == 2 for p in ps):
        out.append("What a forked process shares with its parent counts for the parent, until one of them writes to it.")
    return out


def seconds(t) -> str:
    return f"{t:.2f} s" if t >= 1 else f"{t * 1e3:.3g} ms"


def physical() -> int:
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
