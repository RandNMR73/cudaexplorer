"""PyTorch's memory snapshot: what held the GPU's memory at its peak and at the end, who asked for it, how much lies free in pieces, and why memory ran out.

From torch.cuda.memory._dump_snapshot(), after torch.cuda.memory._record_memory_history(). Written from torch/cuda/memory.py (the documented shape), torch/csrc/cuda/memory_snapshot.cpp and
c10/cuda/CUDACachingAllocator.cpp on PyTorch's main branch in December 2026. The file is a pickle and is read by plain_pickle.py, which can't run code.

The history is a ring: its start may be missing. What was held before it is worked out from the blocks that are there at the end and from what is freed without having been asked for.
"""
from __future__ import annotations

import hashlib
import re
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path

import ml_account
import plain_pickle
import flame  # perf/flame.py
import record

SOURCE = "recorded"
MOST = 5_000_000                    # entries and blocks walked: a crafted file can name one list many times
MOMENTS, POINTS = 60, 400
CYCLES = 5                          # rises and falls before something is said to grow
OP = re.compile(r"at::_ops::(\w+?)(_?)::")
FORWARD = re.compile(r'File "([^"]+)", line (\d+), in (\S+)')
FIX = "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True"


class NotASnapshot(ValueError):
    pass


def size(v):
    return flame.amount(v, "B")


def whole(v):
    return v if type(v) is int and 0 <= v < 1 << 62 else 0


def rows(v):
    """The dictionaries in a list."""
    return [x for x in v if type(x) is dict] if type(v) in (list, tuple) else []


class Held:
    """One allocation: which entries of the history it lives between (-1: before it, None: still there), and who asked."""
    __slots__ = ("at", "start", "end", "bytes", "who")

    def __init__(self, at, start, size_, who):
        self.at, self.start, self.end, self.bytes, self.who = at, start, None, size_, who


class Paths:
    """The calls that asked, as flame paths: (name, file, line, kind), the outermost first."""

    def __init__(self):
        self.known = {}

    def of(self, entry) -> tuple:
        frames = entry.get("frames")
        ahead = entry.get("forward_frames")
        key = id(frames), id(ahead), entry.get("user_metadata") or ""       # one stack is one list in the file, named again and again
        if key not in self.known:
            self.known[key] = self._of(rows(frames), ahead, entry.get("user_metadata"))
        return self.known[key]

    def _of(self, frames, ahead, label):
        out, op = [], ""
        for f in frames[:400]:                      # the innermost first
            name, file, line = str(f.get("name") or "?"), str(f.get("filename") or ""), whole(f.get("line"))
            if file.endswith(".py") or file.startswith("<"):
                own = not ml_account.LIBRARY.search(file)
                out.append((name[:200], ml_account.base(file), line, "own" if own else "library"))
            else:
                got = OP.search(name)
                if got and not out:
                    op = got[1] + got[2]            # the outermost operator below Python
        out.reverse()
        if not any(f[3] == "own" for f in out) and type(ahead) in (list, tuple):          # the backward pass: the forward call that it belongs to
            fore = [m for x in ahead[:400] if type(x) is str for m in FORWARD.findall(x)]
            if fore:
                out = [("backward of", "", 0, "part")] + [(n[:200], ml_account.base(f), int(l[:9]), "library" if ml_account.LIBRARY.search(f) else "own") for f, l, n in fore] + out
        if op:
            out.append((op, "", 0, "library"))
        if type(label) is str and label:
            out.insert(0, (label[:80], "", 0, "part"))
        return tuple(out) or (("no stack recorded", "", 0, "part"),)


def own(path):
    """The person's own innermost line of a path, else its last frame."""
    return next((f for f in reversed(path) if f[3] == "own" and f[2]), path[-1])


def line(f) -> str:
    return f"{f[1]}:{f[2]}" if f[1] else f[0]


class Card:
    """One GPU's memory over the history."""

    def __init__(self, number, segments, trace):
        self.number, self.trace, paths = number, trace, Paths()
        self.blocks = [(whole(b.get("address")), whole(b.get("size")), b) for s in segments for b in rows(s.get("blocks"))]
        self.segments = {whole(s.get("address")): whole(s.get("total_size")) for s in segments}
        self.timed = all(type(e.get("time_us")) is int for e in trace)
        self.held, live, pending, reserved = [], {}, {}, []
        self.active = []                            # like held, but until the free is completed, which is when the space can be used again
        kept = {at: b for at, _, b in self.blocks if b.get("state") == "active_allocated"}
        waiting = {at: b for at, _, b in self.blocks if str(b.get("state")).startswith("active_") and at not in kept}
        for i, e in enumerate(trace):
            what, at, n = e.get("action"), whole(e.get("addr")), whole(e.get("size"))
            if what == "alloc":
                h = Held(at, i, n, paths.of(e))
                if at in live:                      # its free is missing from the file
                    live[at].end = i
                live[at] = h
                self.held.append(h)
                self.active.append(Held(at, i, n, h.who))
                pending[at] = self.active[-1]
            elif what in ("free_requested", "free_completed"):
                h = live.pop(at, None)
                if h is None and at not in pending:             # asked for before the history begins. The entry's own stack may be the one that freed it
                    h = Held(at, -1, n, (("asked for before the history begins", "", 0, "part"),))
                    self.held.append(h)
                    pending[at] = Held(at, -1, n, h.who)
                    self.active.append(pending[at])
                if h is not None:
                    h.end = i
                if what == "free_completed" and at in pending:
                    pending.pop(at).end = i
            elif what in ("segment_alloc", "segment_map"):
                reserved.append((i, n))
            elif what in ("segment_free", "segment_unmap"):
                reserved.append((i, -n))
        self.lost = 0
        for at, b in kept.items():
            if at not in live:
                h = Held(at, -1, whole(b.get("requested_size")) or whole(b.get("size")), paths.of(b))
                self.held.append(h)
                self.active.append(Held(at, -1, h.bytes, h.who))
        for at, b in waiting.items():
            if at not in pending:
                self.active.append(Held(at, -1, whole(b.get("requested_size")) or whole(b.get("size")), paths.of(b)))
        if self.segments:                           # what the history says is there and the blocks don't
            for at, h in live.items():
                if at not in kept:
                    self.lost += 1
        self.count = len(trace)
        self.total = self.over(self.held)
        self.reserved_end = sum(self.segments.values())
        self.reserved = [self.reserved_end - sum(n for _, n in reserved)]
        change = defaultdict(int)
        for i, n in reserved:
            change[i] += n
        for i in range(self.count):
            self.reserved.append(self.reserved[-1] + change.get(i, 0))
        self.whole = min(self.reserved) >= 0 and self.lost == 0
        self.top = max(range(len(self.total)), key=lambda i: self.total[i])         # after the entry top - 1
        self.oom = next((i for i in range(self.count - 1, -1, -1) if trace[i].get("action") == "oom"), None)

    def over(self, held) -> list:
        """The bytes held before the history (at 0) and after each of its entries."""
        change = [0] * (self.count + 1)
        for h in held:
            change[h.start + 1] += h.bytes
            if h.end is not None:
                change[h.end + 1] -= h.bytes
        out, n = [], 0
        for c in change:
            n += c
            out.append(n)
        return out

    def at(self, i, held=None) -> dict:
        """path -> bytes held after the entry i - 1."""
        out = defaultdict(int)
        for h in self.held if held is None else held:
            if h.start < i and (h.end is None or h.end >= i):
                out[h.who] += h.bytes
        return out

    def moments(self, wanted):
        """at() for many moments, the earliest first, in one pass."""
        change = sorted([(h.start + 1, h.bytes, h.who) for h in self.held] + [(h.end + 1, -h.bytes, h.who) for h in self.held if h.end is not None], key=lambda x: x[0])
        now, k = defaultdict(int), 0
        for i in wanted:
            while k < len(change) and change[k][0] <= i:
                now[change[k][2]] += change[k][1]
                k += 1
            yield i, {p: v for p, v in now.items() if v}

    def seconds(self, i) -> float:
        """When the entry i - 1 was written, after the first."""
        return (self.trace[max(0, i - 1)]["time_us"] - self.trace[0]["time_us"]) * 1e-6 if self.trace and self.timed else float(max(0, i - 1))

    def free(self, i) -> tuple:
        """(bytes PyTorch keeps free, the largest piece, whether that is exact) after the entry i - 1."""
        later = [e.get("action") for e in self.trace[i:]]
        if self.segments and not any(x not in ("snapshot", "oom", "annotate") for x in later):
            got = [n for _, n, b in self.blocks if b.get("state") == "inactive"]
            return sum(got), max(got, default=0), True
        if not self.segments or any(x in ("segment_map", "segment_unmap") for x in later):
            return None, None, False
        there = dict(self.segments)                 # back from the end
        for e in reversed(self.trace[i:]):
            at, n = whole(e.get("addr")), whole(e.get("size"))
            if e.get("action") == "segment_alloc":
                there.pop(at, None)
            elif e.get("action") == "segment_free":
                there[at] = n
        used = sorted((h.at, h.bytes + -h.bytes % 512) for h in self.active if h.start < i and (h.end is None or h.end >= i))
        starts, free, most = [u[0] for u in used], 0, 0
        for at, n in there.items():
            here = at
            for a, b in used[bisect_left(starts, at):bisect_left(starts, at + n)] + [(at + n, 0)]:
                gap = max(0, a - here)
                free, most, here = free + gap, max(most, gap), max(here, a + b)
        return free, most, False

    def grows(self) -> list:
        """[(line, bytes at the start, bytes at the end, turns)] for the lines whose memory is added to in every turn of a loop and never given back. A turn is a rise and fall of the whole.
        A single forward pass also adds memory step by step, so the falls must be at least 4 times what is left behind."""
        if self.count < 10:
            return []
        most = peak = fall = 0
        for v in self.total:
            peak = max(peak, v)
            fall = max(fall, peak - v)
        if not fall:
            return []
        turns, high, low, down = [], self.total[0], self.total[0], False
        for i, v in enumerate(self.total):
            if down:
                if v <= low:
                    low, last = v, i
                elif v - low >= fall / 2:
                    turns.append(last)
                    down, high = False, v
            else:
                high = max(high, v)
                if high - v >= fall / 2:
                    down, low, last = True, v, i
        if down:
            turns.append(last)
        if len(turns) < CYCLES:
            return []
        left = defaultdict(list)
        for h in self.held:
            if h.end is None:
                left[own(h.who)].append(h)
        out = []
        for f, got in left.items():
            new = [h for h in got if h.start >= 0]
            hit = {bisect_left(turns, h.start) for h in new}
            most = sum(h.bytes for h in new)
            if f[3] == "own" and len(hit) >= max(CYCLES, 0.8 * (len(turns) - 1)) and most / len(turns) * 4 <= fall and most >= 0.01 * max(self.total):
                out.append((f, sum(h.bytes for h in got) - most, sum(h.bytes for h in got), len(turns)))
        return sorted(out, key=lambda x: x[1] - x[2])


def read(data) -> list:
    """The GPUs in a snapshot that hold or held anything."""
    try:
        doc = plain_pickle.loads(data)
    except plain_pickle.NotPlain as err:
        raise NotASnapshot(f"This isn't a memory snapshot of PyTorch: {err}.") from None
    if type(doc) is not dict or "segments" not in doc or "device_traces" not in doc:
        raise NotASnapshot("This pickle is not a memory snapshot of PyTorch. torch.cuda.memory._dump_snapshot(FILE) writes one.")
    segments, traces = rows(doc["segments"]), doc["device_traces"] if type(doc["device_traces"]) in (list, tuple) else []
    if sum(len(s["blocks"]) for s in segments if type(s.get("blocks")) is list) + sum(len(t) for t in traces if type(t) is list) > MOST:
        raise NotASnapshot(f"The snapshot holds over {MOST:,} entries. Record fewer: _record_memory_history(max_entries=100000).")
    out = []
    for n in sorted({whole(s.get("device")) for s in segments} | {i for i, t in enumerate(traces[:1024]) if t}):
        out.append(Card(n, [s for s in segments if whole(s.get("device")) == n], rows(traces[n]) if n < len(traces) else []))
    out = [c for c in out if c.held or c.segments]
    if not out:
        raise NotASnapshot("The snapshot holds no memory and no history. Call torch.cuda.memory._record_memory_history() before the program allocates, and take the snapshot in the same process.")
    return out


def account(c) -> dict:
    """What a card's history comes to."""
    i = c.count if c.oom is None else c.oom + 1
    free, piece, exact = c.free(i)
    got = {"peak": c.total[c.top], "end": c.total[-1], "at_oom": None, "reserved": max(c.reserved) if c.segments and c.whole else None, "in_pieces": free, "largest_piece": piece, "exact": exact, "asked": None, "card_free": None,
           "verdict": None, "grows": c.grows(), "peak_by": defaultdict(int)}
    for path, v in c.at(c.top).items():
        got["peak_by"][own(path)] += v
    if c.oom is not None:
        e = c.trace[c.oom]
        ask, card = whole(e.get("size")), whole(e.get("device_free"))
        got.update(asked=ask, card_free=card, at_oom=c.total[i], who=own(Paths().of(e)))
        got["verdict"] = "unknown" if free is None else "elsewhere" if piece >= ask else "pieces" if free + card >= ask else "full"
    return got


def drawn(c) -> dict:
    """The flame of one card."""
    m = flame.Maker()

    def put(by):
        return {m.stack(p): (v, 0.0) for p, v in by.items() if v}
    m.width("peak", "Held by tensors at the peak", "B", SOURCE, put(c.at(c.top)), "The GPU's memory that tensors held at the moment they held the most.")
    m.width("end", "Held by tensors when the snapshot was taken", "B", SOURCE, put(c.at(c.count)), "What had not been freed.")
    if c.trace:
        total, count = defaultdict(int), defaultdict(int)
        for h in c.held:
            if h.start >= 0:
                total[h.who] += h.bytes
                count[h.who] += 1
        m.width("bytes", "Asked for over the history", "B", SOURCE, put(total), "All that was allocated while the history was kept, freed or not.")
        m.width("count", "Allocations over the history", "allocations", SOURCE, put(count), "How often memory was asked for.")
    if c.timed and c.trace:
        for i, by in c.moments(sorted({round(k * c.count / MOMENTS) for k in range(1, MOMENTS + 1)} | {c.top})):
            m.moments.append({"t": round(c.seconds(i), 6), "total": c.total[i], "values": put(by)})
    return m.done()


def points(c, values) -> list:
    from ml_explain import thinned
    return [[t, v] for t, v in thinned([(c.seconds(i), v) for i, v in enumerate(values)], POINTS)]


def explain(data, path) -> dict:
    path, cards = Path(path), read(data)
    c = max(cards, key=lambda c: (c.oom is not None, max(c.total)))
    a = account(c)
    peak, name = a["peak"], f"GPU {c.number}"
    top = sorted(a["peak_by"].items(), key=lambda x: -x[1])
    words = f"PyTorch's tensors held {size(peak)} on {name} at the peak" + (f", {top[0][1] / peak:.0%} of it from {line(top[0][0])}" + (f" ({top[0][0][0]})" if top[0][0][1] else "") if top and peak else "") + "."
    tips, caveats = [], [record.untried("PyTorch's own viewer (pytorch.org/memory_viz)"), "This was recorded earlier (PyTorch's memory snapshot). Nothing was run.", "A snapshot says who held memory, and nothing about where time went: all of the time is unexplained here.",
                         "Only memory that PyTorch's allocator handed out is in it. CUDA's own memory, NCCL's and other libraries' isn't."]

    def tip(try_, why):
        tips.append({"cause": "memory", "try": try_, "predicted": None, "at_most": None, "why": why})
    hold = [f"{line(f)} {size(v)}" for f, v in top[:3]]
    if a["asked"] is not None:
        free = a["in_pieces"]
        about = "" if a["exact"] else "about "
        words += f" Memory ran out when {line(a['who'])} asked for {size(a['asked'])}: tensors held {size(a['at_oom'])}, the card had {size(a['card_free'])} free"
        words += f", and PyTorch kept {about}{size(free)} free, in pieces of at most {size(a['largest_piece'])}." if free else ", and PyTorch kept none free." if free is not None else "."
        short = a["asked"] - a["card_free"]
        if a["verdict"] == "pieces":
            words += " There was enough free memory, but not in one piece."
            tip(f"Let segments grow so that free memory joins up: {FIX}, set before the program starts", f"{about.capitalize()}{size(free)} was free in pieces too small for {size(a['asked'])}. Newer PyTorch also reads PYTORCH_ALLOC_CONF.")
            tip("Allocate what lives long first, and keep the sizes of batches the same", "Short-lived blocks between long-lived ones leave gaps that nothing larger fits.")
        elif a["verdict"] == "full":
            words += " It was full: joining the free pieces would not have been enough."
            tip(f"Hold less at the moment it ran out: {'; '.join(hold)}. A smaller batch, activation checkpointing or a lower precision each do that", f"At least {size(max(0, short - (free or 0)))} more was needed, with every free piece used.")
        elif a["verdict"] == "elsewhere":
            words += " One free piece was large enough, so it belongs to another stream or pool, or to small allocations."
            tip("See which stream or memory pool the free memory belongs to, and allocate on one stream", "PyTorch reuses a block only for the stream and the pool it came from.")
        if a["card_free"] and a["reserved"] is not None:
            caveats.append("Whether other processes used the same card isn't in the file.")
    for f, was, now, turns in a["grows"][:3]:
        words += f" Memory from {line(f)} grows: {size(was)} to {size(now)} over {turns} rises and falls of the whole, and none of it was freed."
        tips.insert(0, {"cause": "memory", "predicted": None, "at_most": None, "try": f"Let go of what {line(f)} ({f[0]}) keeps: a loss added up without .item() or .detach(), a list of outputs, or a cache without a limit",
                        "why": f"It held {size(was)} before the history and {size(now)} at its end. Each turn left some behind."})
    if not tips and peak:
        tip(f"To hold less, begin with {hold[0]}", f"Nothing ran out and nothing kept growing. The largest holders at the peak: {'; '.join(hold)}.")
    if not c.trace:
        caveats.append("The file holds no history, only the moment it was taken: the peak is that moment. Call torch.cuda.memory._record_memory_history() at the start of the program.")
    elif any(h.start < 0 for h in c.held):
        before = sum(h.bytes for h in c.held if h.start < 0)
        caveats.append(f"{size(before)} was asked for before the history begins (it keeps the last max_entries). A higher peak before that would not be in the file.")
    if not c.whole:
        caveats.append("The history and the blocks don't fit together: some of it is missing or was recorded in parts. Totals can be off, and how much PyTorch reserved is left out.")
    if c.trace and not c.timed:
        caveats.append("The entries have no times (an older PyTorch), so moments are counted in entries, not seconds.")
    if a["in_pieces"] is not None and not a["exact"]:
        caveats.append("The free pieces when memory ran out were worked out back from the end. The file rounds sizes there, so they can be up to 1 MB too large each.")
    others = [f"GPU {x.number} {size(max(x.total))}" + (" (ran out)" if x.oom is not None else "") for x in cards if x is not c]
    if others:
        caveats.append(f"The other GPUs' peaks: {', '.join(others[:16])}. This is about {name}.")
    when = "when memory ran out" if a["asked"] is not None else "when the snapshot was taken"
    counters = [(n, v, s) for n, v, s in (("held by tensors at the peak", peak, "alloc and free_requested entries, and the blocks at the end"), ("held by tensors when the snapshot was taken", a["end"], "alloc and free_requested entries, and the blocks at the end"),
                                          ("reserved from the card at most", a["reserved"], "total_size of the segments, and segment_alloc, segment_free, segment_map and segment_unmap entries"),
                                          (f"free inside PyTorch {when}", a["in_pieces"], "blocks that are `inactive`" if a["exact"] else "the space between the blocks in use"),
                                          (f"the largest free piece {when}", a["largest_piece"], "blocks that are `inactive`" if a["exact"] else "the space between the blocks in use"), ("asked for when memory ran out", a["asked"], "`size` of the oom entry"),
                                          ("free on the card when memory ran out", a["card_free"], "`device_free` of the oom entry")) if v is not None]
    counters[1:1] = [(f"at the peak by {line(f)}" + (f" ({f[0]})" if f[1] else ""), v, "alloc entries and blocks, by the program's own line in `frames`") for f, v in top[:8]]
    series = []
    for x in cards[:16]:
        if x.trace and x.timed:
            for n, values, s in ((f"GPU {x.number} memory in tensors", x.total, "alloc and free_requested entries"), (f"GPU {x.number} memory PyTorch keeps", x.reserved if x.whole and x.segments else None, "segment entries")):
                if values:
                    series.append({"name": n, "unit": "B", "source": SOURCE, "said": f"the snapshot's {s}", "least": min(values), "most": max(values), "mean": sum(values) / len(values), "count": len(values), "points": points(x, values)})
    metric = {"name": "memory held by tensors at the peak", "unit": "B", "value": peak, "low": peak, "high": peak, "samples": 1, "source": SOURCE}
    rec = {"format": 1, "backend": "trace", "target": {"name": name, "detail": "PyTorch's memory snapshot" + (f", {len(cards)} GPUs" if len(cards) > 1 else "")},
           "subject": {"file": path.name, "function": "", "digest": hashlib.sha256(data).hexdigest()}, "workload": {"inputs": "whatever the recorded run used", "generated": False}, "metric": metric, "limit": None,
           "causes": [], "unexplained": 1.0, "units": [], "lines": [], "advice": tips, "moves": [], "spans": [], "caveats": caveats, "answer": words,
           "counters": [{"name": n, "of": name, "value": v, "unit": "B", "said": s, "source": SOURCE} for n, v, s in counters], "flame": drawn(c)}
    if series:
        rec["series"] = series
    return rec
