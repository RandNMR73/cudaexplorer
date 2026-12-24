"""A kernel's accesses through the chip's caches: hits and misses at each level, line and buffer, and why each miss happened.

The addresses are the emulator's (amdtrace). The caches are the "memory" list of chips/<id>.json, and the simulator is cache/model.py, which every
chip shares. What only this file knows is AMD's: lanes merge into one request for each cache line, scalar loads go through their own cache, atomics
are done in the level-2 cache, and work-groups are dealt out to compute units.

All of it is modelled. Nobody knows the order in which waves really reach the caches, so the kernel goes through in several orders that a card could
have, and the answer comes with how far they differ.
"""
from __future__ import annotations

import importlib.util
import json
import random
import sys
from pathlib import Path

import amdcore
import amdemu
import amdtrace

ROOT = Path(__file__).resolve().parents[1]
Refused = amdcore.Refused
MOST = 400_000                                   # requests in one pass, or a page would wait for minutes
ORDERS = {
    "turns": ("Taking turns", "Work-groups go round the dies and compute units, and the waves of each take turns, one memory instruction at a time."),
    "through": ("One wave at a time", "Spread the same, but a wave goes on until a barrier or its end before the next one moves."),
    "mixed": ("Mixed at random", "Spread the same, but which wave goes next is drawn at random."),
    "packed": ("Packed together", "Taking turns, with as many work-groups on each compute unit as its registers and wave slots hold."),
}
USUAL = "turns"
# where each kind of access starts, by the level's id in the chip's file
STARTS = {"vector": ("vl1", "vl0"), "scalar": ("sl1", "sl0"), "atomic": ("l2",), "code": ("icache",), "local": ("lds",)}


def model():
    """cache/model.py, by its path, because `cache` is too common a name to import."""
    if "kx_cache_model" not in sys.modules:
        path = ROOT / "cache/model.py"
        if not path.is_file():
            raise Refused("cache/model.py, the cache simulator, isn't here.")
        spec = importlib.util.spec_from_file_location("kx_cache_model", path)
        sys.modules["kx_cache_model"] = got = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(got)
    return sys.modules["kx_cache_model"]


def chip(id_):
    path = ROOT / f"chips/{id_}.json"
    doc = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if not doc.get("memory"):
        raise Refused(f"chips/{id_}.json has no description of the caches.")
    return doc


def number(level, key):
    v = model().value(level, key)
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def fact(doc, *names):
    return next((x["value"] for x in doc["facts"] if x["name"] in names and isinstance(x["value"], (int, float))), None)


def ways_in(doc):
    """Where each kind of access starts: {"vector", "scalar", "atomic", "code", "local"} -> a level's id."""
    there = {x["id"] for x in doc["memory"]}
    out = {k: i for k, ids in STARTS.items() for i in ids if i in there}
    if not {"vector", "scalar", "atomic"} <= set(out):
        raise Refused("The chip's file doesn't say which cache vector loads, scalar loads and atomics start at.")
    return out


# ---------------------------------------------------------------- what the caches are asked for

def requests(tr, line):
    """Each wave's requests, cut at its barriers: [[ (unit's kind, address, bytes, how, row), ... ] for each part between barriers], how many there are, whether some were left
    out, and how often each instruction used local memory.
    The lanes of one instruction that touch the same line are one request, from the first byte they touch to the last."""
    out, count, cut, local = [], 0, False, {}
    for w, steps in enumerate(tr.steps):
        parts, here, moves = [], [], tr.moves[w]
        for n, row in enumerate(steps):
            if n in moves and not cut:
                for space, how, each, _, to in moves[n]:
                    if space == "l":                     # local memory has no cache: it always answers
                        local[row] = local.get(row, 0) + 1
                        continue
                    kind = "scalar" if space == "s" else "atomic" if how == "a" else "vector"
                    lines = {}
                    for a in to:
                        for at in range(a // line, (a + max(each, 1) - 1) // line + 1):
                            lo, hi = max(a, at * line), min(a + max(each, 1), (at + 1) * line)
                            was = lines.get(at)
                            lines[at] = (min(was[0], lo), max(was[1], hi)) if was else (lo, hi)
                    here += [(kind, lo, hi - lo, how, row) for lo, hi in lines.values()]
                    count += len(lines)
                cut = count >= MOST
            if row >= 0 and tr.rows[row]["kind"] == "sync" and tr.rows[row]["op"] in ("s_barrier", "s_barrier_wait"):
                parts.append(here)
                here = []
        parts.append(here)
        out.append(parts)
    return out, count, cut, local


def turns(parts):
    """The requests of one instruction stay together: [(first, after the last)] of a part."""
    out, start = [], 0
    for i in range(1, len(parts) + 1):
        if i == len(parts) or parts[i][4] != parts[start][4] or parts[i][0] != parts[start][0]:
            out.append((start, i))
            start = i
    return out


def dies(doc):
    """(compute units one kernel runs on, how many dies they are on). A card of two dies is two devices to a program on MI200, and one on the later ones."""
    all_, one = int(fact(doc, "Compute units") or 1), int(fact(doc, "Compute units per die") or 0)
    return (all_, 1) if not one else (one, 1) if doc["id"] == "gfx90a" else (all_, all_ // one)


def flow(tr, asked, order, units, fits, apart=1):
    """(time, unit, address, bytes, how, row) in one of ORDERS. `units` compute units on `apart` dies; `fits` work-groups on each unit at a time.
    AMD's documents say that work-groups go round the dies in turn. Which compute unit of a die gets one isn't said, so there they are dealt out in order."""
    groups, rnd = {}, random.Random(7)
    for w in tr.waves:
        groups.setdefault(w["group"], []).append(w["id"])
    waiting = {}
    for n, g in enumerate(sorted(groups)):
        die, nth, each = n % apart, n // apart, units // apart
        cu = die * each + (nth // fits if order == "packed" else nth) % each
        waiting.setdefault(cu, []).append(g)
    on = []                                              # [compute unit, waves' places: [wave, part, turn], ...] of each work-group that is running
    cuts = {}

    def start(cu):
        if waiting.get(cu):
            on.append([cu, [[w, 0, 0] for w in groups[waiting[cu].pop(0)]]])

    def cut(w, part):
        if (w, part) not in cuts:
            cuts[w, part] = turns(asked[w][part])
        return cuts[w, part]
    for cu in sorted(waiting):
        for _ in range(fits):
            start(cu)
    clock = 0
    while on:
        for g in list(on):
            cu, waves = g
            able = [x for x in waves if x[1] < len(asked[x[0]]) and x[2] < len(cut(x[0], x[1]))]
            if not able:
                if all(x[1] + 1 >= len(asked[x[0]]) for x in waves):
                    on.remove(g)
                    start(cu)
                else:                                    # everyone is at the barrier: on to the next part
                    for x in waves:
                        x[1], x[2] = x[1] + 1, 0
                continue
            for x in able[:1] if order == "through" else [rnd.choice(able)] if order == "mixed" else able:
                part = asked[x[0]][x[1]]
                a, b = cut(x[0], x[1])[x[2]]
                x[2] += 1
                for kind, at, size, how, row in part[a:b]:
                    yield clock, (kind, cu), at, size, how, row
                    clock += 1


class _Ways(dict):
    """{(kind, compute unit): (level it starts at, compute unit)} for model.run, filled in as it asks."""

    def __init__(self, start):
        super().__init__()
        self.start = start

    def get(self, unit, default=None):
        return self.start[unit[0]], unit[1]


# ---------------------------------------------------------------- the document

def document(tr, order=USUAL):
    """Everything the page and --json show, with the details of one order and the hit rates of all. The passes are kept with the trace."""
    if order not in ORDERS:
        raise Refused(f"There is no order called {order}. There is {', '.join(ORDERS)}.")
    if tr.moves is None:
        raise Refused("A thread trace has no addresses, so nothing can be said of the caches. Run the kernel in the emulator.")
    doc, sim = chip(tr.chip), model()
    memory, start = doc["memory"], ways_in(doc)
    levels = {x["id"]: x for x in memory}
    line = number(levels[start["vector"]], "line") or amdtrace.LINE
    units, apart = dies(doc)
    in_group = max(1, max((w["in_group"] for w in tr.waves), default=0) + 1)
    simds, most = fact(doc, "SIMD units per CU", "SIMDs per CU") or 1, tr.fits or fact(doc, "Most waves per SIMD", "Wave slots per SIMD") or 1
    fits = max(1, int(simds * most // in_group))
    regions = [(a["name"], a["at"], a["at"] + a["bytes"]) for a in tr.args if a["kind"] == "buffer"] + [("the arguments", amdemu.KERNARG, amdemu.KERNARG + 4096)]
    if tr.caches is None:
        asked, count, cut, local = requests(tr, int(line))
        if not count:
            raise Refused("This run touched no memory that goes through a cache.")
        try:
            got = {o: sim.run(memory, flow(tr, asked, o, units, fits if o == "packed" else 1, apart), enter=_Ways(start), regions=regions, coherent=False) for o in ORDERS}
            instructions = code(tr, memory, start, sim)
            for p in got.values():
                for i, x in enumerate(p["levels"]):
                    if instructions and x["id"] == instructions["id"]:
                        p["levels"][i] = instructions
                    elif x["kind"] == "scratchpad" and x["id"] == start.get("local"):
                        x.update(accesses=sum(local.values()), hits=sum(local.values()), sites={r: {"accesses": n, "hits": n, "misses": 0, "reasons": dict.fromkeys(sim.REASONS, 0), "passed": 0} for r, n in local.items()})
            tr.caches = got, count, cut
        except sim.Refused as err:
            raise Refused(f"chips/{tr.chip}.json: {err}") from err
    passes, count, cut = tr.caches
    first = passes[order]
    out = {**amdtrace.head(tr), "source": "modelled", "addresses": "simulated", "requests": count, "line": int(line), "units": units, "dies": apart, "groups_at_once": fits,
           "levels": [shown(levels[x["id"]], x, tr, passes, order) for x in first["levels"]],
           "orders": [{"id": k, "name": n, "about": about, "shown": k == order} for k, (n, about) in ORDERS.items()], "enter": start,
           "left_out": left_out(tr, first, cut, memory)}
    return out


def shown(spec, got, tr, passes, order):
    """One level: what it is, what happened there in one order, and how that differs in the others."""
    every = {o: next(x for x in p["levels"] if x["id"] == spec["id"]) for o, p in passes.items()}
    rate = {o: x["hits"] / x["accesses"] if x["accesses"] else None for o, x in every.items()}
    known = [r for r in rate.values() if r is not None]
    keep = ("accesses", "hits", "misses", "reasons", "passed")
    lines, places = {}, {}
    for row, t in got["sites"].items():
        r = tr.rows[row]
        add(lines.setdefault((r.get("file"), r["line"]), {"line": r["line"], "file": Path(r["file"]).name if r.get("file") else None, "row": row}), t, keep)
        places[row] = {"row": row, "text": r["text"], "op": r["op"], "line": r["line"], **{k: t[k] for k in keep}}
    worst = lambda x: (-x["misses"], -x["accesses"])  # noqa: E731
    alone = rate[order]
    if got.get("code_bytes"):                            # the instruction cache went through in one order only
        rate, known = {o: alone if o == USUAL else None for o in rate}, []
    out = {"id": spec["id"], "name": spec["name"], "code_bytes": got.get("code_bytes"), "kind": spec["kind"], "about": spec.get("about", ""), "next": spec.get("next"), "simulated": got["simulated"], **{k: got[k] for k in keep}, "hit_rate": alone,
           "least": min(known, default=None), "most": max(known, default=None), "by_order": {o: {"hit_rate": rate[o], **{k: x[k] for k in keep}, "instances": x.get("instances")} for o, x in every.items()},
           "lines": sorted(lines.values(), key=worst), "instructions": sorted(places.values(), key=worst),
           "buffers": sorted(({"name": n, **{k: t[k] for k in keep}} for n, t in got["regions"].items()), key=worst), "bytes_in": got.get("bytes_in"), "bytes_out": got.get("bytes_out"),
           "shape": {k: v for k, v in spec.items() if k not in ("id", "name", "kind", "about", "next", "holds", "for")}}
    if got.get("sets"):
        out.update(instances=got["instances"], room=got["ways"] * got["sets"]["count"] * got["instances"], evictions=got["evictions"], conflicts_known=got["conflicts_known"], sets=got["sets"], over_time=got["over_time"], names=["code"] if got.get("code_bytes") else passes[order]["names"])
    return out


def add(to, t, keep):
    for k in keep:
        if k == "reasons":
            to[k] = {r: to.get(k, {}).get(r, 0) + n for r, n in t[k].items()}
        else:
            to[k] = to.get(k, 0) + t[k]


def code(tr, memory, start, sim):
    """The instruction cache on its own: each wave asks for a line of code when it comes to one it wasn't in. The waves take turns by step."""
    spec = next((x for x in memory if x["id"] == start.get("code")), None)
    first = next((r["address"] for r in tr.rows if r.get("text") and "address" in r), None)
    if spec is None or first is None or number(spec, "line") is None or number(spec, "size") is None:
        return None
    line, share, (units, apart) = int(number(spec, "line")), number(spec, "shared_by") or 1, dies(chip(tr.chip))

    def fetches():
        groups = {g: n % apart * (units // apart) + n // apart % (units // apart) for n, g in enumerate(sorted({w["group"] for w in tr.waves}))}
        at, clock = [None] * len(tr.steps), 0
        for n in range(max(map(len, tr.steps))):
            for w, steps in enumerate(tr.steps):
                if n < len(steps) and steps[n] >= 0:
                    here = tr.rows[steps[n]]["address"] // line
                    if here != at[w]:
                        at[w] = here
                        yield clock, int(groups[tr.waves[w]["group"]] // share), here * line, line, "r", steps[n]
                        clock += 1
    alone = {**{k: v for k, v in spec.items() if k not in ("holds", "shared_by")}, "next": None}
    try:
        got = sim.run([alone], (x for _, x in zip(range(MOST), fetches())), regions=[("code", 0, 1 << 62)])["levels"][0]
    except sim.Refused:
        return None
    rows = [r["address"] for r in tr.rows if r.get("text") and "address" in r]
    return {**got, "code_bytes": max(rows) - min(rows) + 4}


def left_out(tr, first, cut, memory):
    out = ["The order in which waves reach the caches: a card's isn't known. Four orders it could have are compared here."]
    out.append("Where a card would put the buffers. The addresses are the emulator's, and which set a line falls in depends on them.")
    empties = sum(1 for s in tr.steps for r in s if r >= 0 and amdcore.base(tr.rows[r]["op"]) in ("buffer_invl1_vol", "buffer_invl2", "global_inv", "buffer_gl0_inv", "buffer_gl1_inv", "s_dcache_inv"))
    if empties:
        out.append(f"{empties:,} instructions that empty a cache. After one, a real chip fetches again what is counted as a hit here.")
    if cut:
        out.append(f"Everything after the first {MOST:,} requests. Give the kernel a smaller grid.")
    if not tr.whole:
        out.append("What the emulator's trace is missing.")
    real = {x["id"] for x in first["levels"] if x["simulated"]}
    for x in memory:
        for key, what in (("line", "line"), ("ways", "ways"), ("size", "size"), ("write", "way of writing")):
            v = x.get(key) or {}
            if x["id"] in real and v.get("value") is not None and (v["kind"] == "modelled" or "Another source" in v.get("note", "")):
                out.append(f"Doubt about the {what} of {x['name']}: {v['value']} is used. {v.get('note', '')}")
    return out + ["Other kernels and the host, which use the shared levels too."] + together(first["left_out"], {x["id"]: x["name"] for x in memory})


def together(notes, names):
    """The simulator's notes, with a level's name in place of its id, and the levels of which it says the same in one line."""
    out = {}
    for t in notes:
        who, _, rest = t.partition(": ")
        out.setdefault(rest if who in names else t, []).extend([names[who]] if who in names else [])
    return [f"{', '.join(who)}: {t}" if who else t for t, who in out.items()]
