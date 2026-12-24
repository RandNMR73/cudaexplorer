"""What a program's NoC transactions say: bytes by link and DRAM channel, and what each data-movement core spent its time on.

Bytes are what the trace recorded. Loads on links are `modelled`: bytes along the documented route over the documented peak. tt-metal's
normal trace has no barriers, so the time of a round trip is not in it, and ROUND_TRIP is an assumption (docs/PERF_TT.md says how to check it).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

ROUND_TRIP = 2000       # cycles a transfer may take under load before the wait must be something else. Assumed, not documented
FULL = 0.70             # part of what a resource can reach from which it is called full
READS = ("READ", "READ_WITH_STATE", "READ_WITH_STATE_AND_TRID", "READ_DRAM_SHARDED_WITH_STATE")


@dataclass
class Flow:
    """One data-movement core in one program."""
    read: int = 0
    written: int = 0
    transfers: int = 0
    moving: float = 0       # cycles waiting for or issuing transfers
    waiting: float = 0      # cycles waiting for another core's signal
    working: float = 0      # cycles in which no transfer or signal explains the gap
    exact: bool = False     # True when the trace has barriers and semaphore waits, so the split was recorded and not assumed


@dataclass
class Traffic:
    flows: dict = field(default_factory=dict)       # (xy, proc) -> Flow
    pairs: Counter = field(default_factory=Counter)     # (from, to) -> bytes; a DRAM channel is ("dram", n)
    channels: Counter = field(default_factory=Counter)
    links: Counter = field(default_factory=Counter)
    count: int = 0
    size: float = 0         # mean bytes a transfer
    fabric: bool = False
    lost: int = 0           # transfers whose other end the trace doesn't give

    @property
    def dram(self):
        return sum(self.channels.values())


def traffic(events, chip, windows) -> Traffic:
    """`windows` is (xy, proc) -> (start, end) of its kernel; only the lengths are used, since a trace can come from another run."""
    out, by, told = Traffic(), defaultdict(list), set()
    for e in events:
        by[e["src"], e["proc"]].append(e)
        if e["type"].startswith("SEMAPHORE") or e["type"] == "WRITE_MULTICAST":
            if e["area"]:
                x0, y0, x1, y1 = e["area"]
                told.update((x, y) for x in range(min(x0, x1), max(x0, x1) + 1) for y in range(min(y0, y1), max(y0, y1) + 1))
            elif e["dst"] and e["dst"] != e["src"]:
                told.add(e["dst"])
    total = 0
    for (xy, proc), es in by.items():
        es.sort(key=lambda e: e["t"])
        flow, state = Flow(), {}
        flow.exact = any(e["type"] in ("READ_BARRIER_START", "WRITE_BARRIER_START", "SEMAPHORE_WAIT") for e in es)
        out.flows[xy, proc] = flow
        for i, e in enumerate(es):
            kind, dst = e["type"], e["dst"]
            if kind.endswith("SET_STATE"):
                state[e["noc"]] = dst
                dst = None
            out.fabric |= e["fabric"] or kind.startswith("FABRIC")
            moved = e["bytes"] if not kind.startswith(("SEMAPHORE", "FABRIC")) and "BARRIER" not in kind and not kind.endswith("SET_STATE") else 0
            if moved:
                flow.transfers += 1
                total += moved
                read = kind in READS
                flow.read += moved * read
                flow.written += moved * (not read)
                dst = dst or (None if e["area"] else state.get(e["noc"]))
                if e["area"]:
                    dst = e["area"][:2]
                if dst is None:
                    out.lost += 1
                else:
                    a, b = (dst, xy) if read else (xy, dst)
                    ends = []
                    for p in (a, b):
                        ch = chip.dram_channel(p)
                        ends.append(p if ch is None else ("dram", ch))
                        if ch is not None:
                            out.channels[ch] += moved
                    out.pairs[tuple(ends)] += moved
                    out.links["out", a, e["noc"]] += moved
                    out.links["in", b, e["noc"]] += moved
                    for l in chip.path(a, b, e["noc"]):
                        out.links[l] += moved
            gap = es[i + 1]["t"] - e["t"] if i + 1 < len(es) else 0
            if flow.exact:
                if kind.endswith("BARRIER_START") or moved or kind == "WRITE_FLUSH":
                    flow.moving += gap
                elif kind == "SEMAPHORE_WAIT":
                    flow.waiting += gap
                else:
                    flow.working += gap
            else:
                fair = ROUND_TRIP + moved / chip.link if moved else 200     # an event that moves nothing still takes some instructions
                flow.moving += min(gap, fair)
                flow.working += max(0, gap - fair)
        if (xy, proc) in windows:
            edge = max(0, windows[xy, proc][1] - windows[xy, proc][0] - (es[-1]["t"] - es[0]["t"]))
            fair = 0 if flow.exact else min(edge, ROUND_TRIP)       # after the last event only the last transfer's trip is left
            flow.moving += fair
            flow.working += edge - fair
        if not flow.exact and xy in told:       # it gets signals or data from other cores, so a long gap is a wait for them
            flow.waiting, flow.working = flow.working, 0
        out.count += flow.transfers
    out.size = total / out.count if out.count else 0
    return out


def pressure(t: Traffic, chip, seconds, clock) -> dict:
    """The part of each documented peak the program used, over the time it ran."""
    each, top = chip.dram / len(chip.channels), max(t.channels.values(), default=0)
    if top > 2.5 * t.dram / len(chip.channels):         # one controller far ahead of the rest is one page bank, so one of its channels
        each /= chip.pair
    return {"dram": t.dram / seconds / chip.dram if seconds else 0,
            "channel": top / seconds / each if seconds else 0,
            "link": max(t.links.values(), default=0) / (seconds * clock * chip.link) if seconds else 0}
