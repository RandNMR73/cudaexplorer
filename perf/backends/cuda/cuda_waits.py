"""Where a kernel's time went without hardware counters: from its plain time, each warp's timed waits (ktime) and a few warps' traces.
Arithmetic only: nothing here runs or asks anything.

    kernel time = some SMs had finished          imbalance     each SM's last exit against the last of all
                + schedulers issued              compute       instructions a warp ran x warps / (4 schedulers x cycles), less empty lanes
                + schedulers issued nothing      by wait       split as the warps' own timed waits are

The first two are measured or counted. The split of the idle part is `modelled`: a scheduler is idle only when all its warps wait, and the
part of a warp's life that no timed wait, queue for the scheduler or fixed latency covers goes to `unexplained`. This can't see cache hit
rates or how busy device memory was; it knows a wait's length and how many bytes the sampled warps' own addresses make up.
"""
from __future__ import annotations

import re

import cuda_explain as explain

CARDS = {   # SMs, warps an SM holds, bytes a second of device memory: NVIDIA's data sheets; latency: this repository's pointer chase
    "L4": {"sms": 58, "warps": 48, "bytes_s": 300e9, "latency": 665, "l2_latency": 250, "l2": 48 << 20}}
SCHEDULERS = 4
SECTOR = 32
START = re.compile(r"^(S2R|S2UR|CS2R)")
FIXED = 4       # cycles most arithmetic takes before its result can be used


def number(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def table(text):
    """Rows of a ktime_query reply."""
    lines = [x for x in (text or "").split("\n")]
    head = lines[0].split("\t")
    return [dict(zip(head, x.split("\t"))) for x in lines[1:] if x.count("\t") == len(head) - 1]


def trace(reply):
    """What sampled warps ran: {instructions, lanes, by_row: {row: times}, bytes read and written, atomics, whole}."""
    page, totals = reply["page"], reply["sasstrace"]["traces"]
    seen, dests, lanes, n, by_row = None, set(), 0, 0, {}
    sectors, asked, atomics, atomic_row = {"read": 0, "write": 0}, {"read": 0, "write": 0}, 0, None
    records = page["records"]
    for r in records:
        dest = str(r.get("dest"))
        first = r["row"] != seen or dest in dests       # the same row again with the same register is its next run
        if first:
            seen, dests = r["row"], set()
            n += 1
            lanes += bin(int(r["mask"])).count("1")
            by_row[r["row"]] = by_row.get(r["row"], 0) + 1
        dests.add(dest)
        a = r.get("addr")
        if a and a.get("space") in ("global", "generic"):
            op = explain.opcode(r["sass"])
            size = 16 if ".128" in op else 8 if ".64" in op else 2 if "16" in op.split(".")[-1] else 1 if op.endswith(("8", "8.E")) else 4
            on = [int(x, 16) for x in a["lanes"].values() if x]
            if explain.ATOMIC.match(op):        # done in the L2 cache, over and over on the same bytes
                atomics += len(on)
                atomic_row = r["row"]
                continue
            way = "write" if a.get("access") == "write" else "read"
            sectors[way] += len({(x + d) // SECTOR for x in on for d in range(0, size, 4)})
            asked[way] += size * len(on)
    total = next(t["total"] for t in totals if t["warp"] == page["warp"])
    scale = total / max(1, len(records))
    # what wasn't recorded is more turns of the loops: a row seen once ran once
    turns = sum(v for v in by_row.values() if v > 1)
    more = 1 + (n * scale - n) / turns if turns else 1.0
    by_row = {k: v * more if v > 1 else v for k, v in by_row.items()}
    return {"instructions": n * scale, "lanes": lanes / max(1, 32 * n), "by_row": by_row,
            "read": sectors["read"] * SECTOR * scale, "written": sectors["write"] * SECTOR * scale,
            "asked_read": asked["read"] * scale, "asked_written": asked["write"] * scale, "atomics": atomics * scale, "atomic_row": atomic_row, "whole": len(records) >= total}


def from_memory(read, written, card):
    """Bytes device memory must move for a launch: every byte read, and what is written beyond what the L2 cache can keep."""
    return read + max(0.0, written - CARDS[card]["l2"])


def mean(traces):
    out = {k: sum(t[k] for t in traces) / len(traces) for k in ("instructions", "lanes", "read", "written", "asked_read", "asked_written", "atomics")}
    rows = {r for t in traces for r in t["by_row"]}
    out["by_row"] = {r: sum(t["by_row"].get(r, 0) for t in traces) / len(traces) for r in rows}
    out["atomic_row"] = next((t["atomic_row"] for t in traces if t["atomic_row"] is not None), None)
    out["whole"] = all(t["whole"] for t in traces)
    return out


def kind_of(point):
    """(cause, row it is charged to) of one timed wait."""
    op, row = explain.opcode(point.get("producer")), number(point.get("producer_row"))
    row = int(row) if row is not None else int(point["row"])
    classes = (point.get("classes") or "").split(",")
    if point["kind"] in ("bar", "mbar_wait") or "barsync" in classes or explain.ATOMIC.match(op):
        return "sync", int(point["row"]) if point["kind"] == "bar" else row
    if "global-load" in classes or explain.MEMORY.match(op):
        return "memory", row
    if START.match(op):
        return "launch", row
    if explain.SLOW.match(op):
        return "divide", row
    return "dependency", row


def between(waits, ran, rows, alive):
    """{(cause, row): cycles a warp} for the time between two stamps that no timed wait, turn or fixed latency covers.

    A full unit holds back the next instruction before it starts, which no wait on a result shows. Where the lost time lies says which
    instruction it was: the slow one, atomic or memory access issued there. Each launch ktime made covers a warp's whole life with its own
    stamps, so the launches are averaged.
    """
    shards, out = {}, {}
    for p in waits["points"]:
        if p["id"] in waits["gaps"] and p.get("col") not in ("", None):
            shards.setdefault(p.get("shard"), []).append(p)
    timed = [(int(p["row"]), waits["fires"].get(p["id"]) or 0.0) for p in waits["points"]]
    for chain in shards.values():
        at = 0
        for p in sorted(chain, key=lambda p: number(p["col"])):
            lo, hi = sorted((at, int(p["row"])))
            at = int(p["row"])
            inside = range(lo, max(hi, lo + 1))
            own = sum(ran["by_row"].get(r, 1.0 if r in inside else 0.0) for r in inside)
            held = sum(w * max(1.0, ran["by_row"].get(r, 1.0)) for r, w in timed if lo < r <= hi or r == int(p["row"]))
            lost = waits["gaps"][p["id"]] - held - own * (1 + FIXED + max(0.0, alive / SCHEDULERS - 1))
            if lost <= 0:
                continue
            found = next(((cause, r) for want, cause in ((explain.SLOW, "divide"), (explain.ATOMIC, "sync"), (explain.MEMORY, "memory"))
                          for r in inside if want.match(explain.opcode(rows.get(r)))), None)     # the unit that takes longest to come free
            if found:
                out[found] = out.get(found, 0.0) + lost / len(shards)
    return out


def account(run, waits, ran, card, rows=None):
    """{causes, unexplained, by_row, facts}. `run`: {us, mhz, warps, sms}; `waits`: {points, fires, life, sms, ratio}; `ran`: trace()'s mean."""
    c = CARDS[card]
    cycles = run["us"] * run["mhz"]
    per_sm = run["warps"] / c["sms"]
    causes, by_row, facts = {}, {}, {}

    def add(cause, share, row=None):
        if share > 0:
            causes[cause] = causes.get(cause, 0.0) + share
            if row is not None:
                by_row.setdefault(row, {})[cause] = by_row.get(row, {}).get(cause, 0.0) + share
    life = waits["life"]
    whole = life["warps"] >= run["warps"] * 0.99
    late = 0.0
    if whole and waits["sms"]:
        end = life["t1"]
        late = 1 - sum(s["t_exit"] for s in waits["sms"]) / c["sms"] / end      # an SM that got no block did nothing at all
        add("occupancy" if run["blocks"] < c["sms"] else "imbalance", late)
    active = 1 - late
    issue = min(active, ran["instructions"] * per_sm / (SCHEDULERS * cycles))
    facts.update(late=late, issue=issue, whole=whole)
    for row, n in ran["by_row"].items():
        part = issue * n / sum(ran["by_row"].values())
        add("compute", part * ran["lanes"], row)
        add("divergence", part * (1 - ran["lanes"]), row)
    idle = active - issue

    length = life["cy"] / life["warps"] / max(1.0, waits["ratio"] or 1.0)       # the markers' own cost taken off
    alive = min(c["warps"], per_sm * length / (cycles * active)) if active else 0.0
    weights, waited = {}, 0.0
    for p in waits["points"]:
        w = waits["fires"].get(p["id"])
        if not w:
            continue
        cause, row = kind_of(p)
        times = 1.0 if p.get("loop") in ("", None) else max(1.0, ran["by_row"].get(int(p["row"]), 1.0))
        weights[(cause, row)] = weights.get((cause, row), 0.0) + w * times
        waited += w * times
        if cause == "memory":
            facts["latency"] = max(facts.get("latency", 0.0), w)
            facts["load_row"] = row if facts["latency"] == w else facts.get("load_row", row)
    own = ran["instructions"]
    lost = between(waits, ran, rows or {}, alive)
    for key, v in lost.items():
        weights[key] = weights.get(key, 0.0) + v
        waited += v
    facts["held_back"] = sum(lost.values())
    if waited > length:
        weights = {k: v * length / waited for k, v in weights.items()}
        waited = length
    rest = max(0.0, length - waited - own)
    queue = min(rest, max(0.0, alive / SCHEDULERS - 1) * own)
    fixed = min(rest - queue, FIXED * own)
    unknown = rest - queue - fixed
    total = waited + fixed + unknown
    moved = from_memory(ran["read"] * run["warps"], ran["written"] * run["warps"], card)
    rate = moved / (run["us"] * 1e-6)
    facts.update(alive=alive, length=length, waited=waited, bytes=moved, rate=rate, full=rate / c["bytes_s"], atomics=ran["atomics"] * run["warps"])
    if total > 0:
        add("dependency", idle * fixed / total)
        for (cause, row), w in weights.items():
            part = idle * w / total
            if cause != "memory":
                add(cause, part, row)
                continue
            mean_wait = w / max(1.0, ran["by_row"].get(row, 1.0))
            near = min(1.0, c["latency"] / mean_wait) if mean_wait else 1.0      # as long as an idle card takes; the rest is queueing
            queued = part * (1 - near)
            if facts["atomics"]:        # loads queue behind the atomics too: memory's part is the time its bytes need, the rest is theirs
                add("sync", queued * max(0.0, 1 - facts["full"]), ran.get("atomic_row"))
                queued *= min(1.0, facts["full"])
            add("memory", queued, row)
            spare = max(0.0, 1 - alive / c["warps"]) if facts["full"] < explain.FULL else 0.0
            add("occupancy", part * near * spare)
            add("l1_miss" if mean_wait < (c["latency"] + c["l2_latency"]) / 2 else "memory", part * near * (1 - spare), row)
    facts.update(idle=idle)
    return {"causes": causes, "unexplained": max(0.0, 1 - sum(causes.values())), "by_row": by_row, "facts": facts}
