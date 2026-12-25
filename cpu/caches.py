"""One call of a program through a chip's caches: its real addresses (memory.py, measured) into the simulator (cache/model.py, modelled).

The chip can be this Mac's or any other whose levels are filled in; the addresses always come from the ARM build that ran here.
"""
from __future__ import annotations

import importlib.util
import struct
import sys
from pathlib import Path

import core
import memory

ROOT = Path(__file__).resolve().parents[1]
MOST = 1_000_000                    # accesses simulated: a second or two. A longer call is cut there, and the view says so
SETS = 512                          # sets drawn one by one; more are put together in equal groups
RAW = struct.Struct("<QQIIII")      # Raw in memtrace.h


def _module(name):
    """cache/NAME.py, under a name of its own: `model` and `chips` are common words here."""
    full = f"cache_{name}"
    if full not in sys.modules:
        spec = importlib.util.spec_from_file_location(full, ROOT / "cache" / f"{name}.py")
        sys.modules[full] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules[full])
    return sys.modules[full]


def chips():
    return _module("chips").every()


def chip(name=None):
    """A chip's levels on their own, and the curves measured on it."""
    c, m = _module("chips"), _module("model")
    name = name or c.here(core.machine()["cpu"])
    if not name:
        have = ", ".join(x["id"] for x in c.every()) or "none"
        raise core.Refused(f"Nobody has filled in the memory levels of {core.machine()['cpu']}. Choose another chip: {have}.")
    try:
        got = c.load(name)
        for x in got["memory"]:                             # what follows from the rest, so that the drawing needn't work it out
            s = m.shape(x) if x.get("kind") in m.STORES else None
            x["shape"] = s and {k: v for k, v in s.items() if k != "guessed"} if s and not s["guessed"] else None
    except (c.Unknown, m.Refused) as e:
        raise core.Refused(str(e))
    got["starts"] = starts(got)
    return got


def starts(chip_):
    """{what to call it: level id}: the ways into this memory."""
    if chip_.get("start"):
        return chip_["start"]
    data = [x for x in chip_["memory"] if x["kind"] != "tlb" and x.get("holds") != "instructions"]
    below = {x.get("next") for x in data}
    return {x.get("name", x["id"]): x["id"] for x in data if x["id"] not in below}


def changed(chip_, changes):
    """{"l1d.size": "256K"}: the same chip with other values, to ask what if."""
    for k, v in (changes or {}).items():
        at, _, field = k.partition(".")
        level = next((x for x in chip_["memory"] if x["id"] == at), None)
        if not level or field not in ("size", "line", "sector", "ways", "sets", "replacement", "write", "allocate", "inclusive"):
            raise core.Refused(f"{k}: write LEVEL.FIELD=VALUE, with one of {', '.join(x['id'] for x in chip_['memory'])} and size, line, sector, ways, sets, replacement, write, allocate or inclusive.")
        if isinstance(v, str) and v[:1].isdigit():
            try:
                v = int(v.rstrip("KMGkmgBb")) << {"K": 10, "M": 20, "G": 30}.get(v.upper().rstrip("B")[-1:], 0)
            except ValueError:
                raise core.Refused(f"{k}: {v} isn't a size.")
        elif isinstance(v, str) and v in ("true", "false"):
            v = v == "true"
        level[field] = {"value": v, "unit": "bytes" if field in ("size", "line", "sector") else "", "kind": "modelled", "source": "what you asked for"}
        if field in ("size", "ways", "sets"):               # two of the three are enough, and the third would now be wrong
            level.pop("sets" if field != "sets" else "ways", None)
    return chip_


def ordered(raw, cores):
    """The accesses in one order: [(time, core, address, bytes, how, site)] and how many of them come from the call that only fills the caches.
    Stretches where one thread is alone come in their order. Where several run, each does one access in turn."""
    first, rows = {}, []
    for at, addr, size, site, group, how in RAW.iter_unpack(raw):
        thread = how >> 8
        base = first.setdefault((how & 4, group, thread), at)
        rows.append((0 if how & 4 else 1, group, at - base, thread, addr, size, site, "?rwa"[how & 3]))
    rows.sort()
    fill = sum(r[0] == 0 for r in rows)
    return [(t, r[3] % cores, r[4], r[5], r[7], r[6]) for t, r in enumerate(rows)], fill


def _group(values, by):
    return [sum(values[i:i + by]) for i in range(0, len(values), by)]


def _ends(field, where=None):
    """The lowest and highest a latency gets: `value` to `to`, or those of one of its `cases`. None if it isn't known."""
    if not isinstance(field, dict):
        return (field, field) if isinstance(field, (int, float)) else None
    f = next((c for c in field.get("cases") or () if c["on"] == where), field)
    return (f["value"], f.get("to", f["value"])) if isinstance(f.get("value"), (int, float)) else None


def _wait(levels, specs, where=None):
    """Cycles the accesses would take one after another, as (lowest, highest, parts): each answered by the first level that has it, at that level's measured latency. None if one
    isn't known. Where the chip's file gives what a miss of the first TLB costs, that is added for accesses a cache answered: memory's latency was measured with it already in."""
    lo = hi = 0
    parts = []
    for x in levels:
        ends, pages = _ends(specs[x["id"]].get("latency"), where), x["kind"] == "tlb"
        n = x.get("near") if pages else x["hits"]
        if pages and not (ends and "miss" in str((specs[x["id"]]["latency"]).get("unit"))) or not n:
            continue
        if not ends:
            return None
        parts.append({"id": x["id"], "answers": n, "latency": ends[0], "to": ends[1], "cycles": round(n * ends[0], 1), **({"pages": True} if pages else {})})
        lo, hi = lo + n * ends[0], hi + n * ends[1]
    return round(lo, 1), round(hi, 1), parts


def _waits(levels, other, specs):
    """The same under both rules for the line to drop, from the lowest to the highest, and for each case the file tells apart, such as two kinds of place on the chip."""
    first = _wait(levels, specs)
    if not first:
        return None
    ends = lambda where=None: [min(w[0] for w in (_wait(x, specs, where) for x in (levels, other) if x)), max(w[1] for w in (_wait(x, specs, where) for x in (levels, other) if x))]  # noqa: E731
    names = []
    for x in levels:
        f = specs[x["id"]].get("latency")
        names += [c["on"] for c in (f.get("cases") or () if isinstance(f, dict) else ()) if c["on"] not in names and x["hits"]]
    return {"kind": "modelled", "cycles": first[0], "random": _wait(other, specs)[0] if other else None, "range": ends(), "cases": [{"on": k, "range": ends(k)} for k in names], "parts": first[2], "says": WAIT}


WAIT = ("This is not a run time. Lines read in order are fetched ahead, and loads that don't wait for each other overlap: 32 MB read in order took an Apple M3 1.6 cycles an access "
        "where this sum says 30 to 100. For loads that each need the one before it comes closer, but don't lean on it: of seven loops predicted before they first ran on an M3, four fell inside their range "
        "and three took longer, 7 to 35% with more than half of L2 in use and 52 to 57% where the size of the first cache's line was wrong, which has been corrected since. What a line taken by another core costs isn't in it.")
SHARING = ("This shows where threads can take a line from each other, not what it costs. The model hands the line over at every access. A core may get many turns first: on an Apple M3 "
           "two threads adding to one line took no longer than on two lines.")


def _beside(strict, other):
    """Puts the counts of the random rule beside those of the strict one, in every tally."""
    names = {x["id"]: x for x in other}
    for x in strict:
        y = names.get(x["id"], x)
        x["random"] = _counts(y)
        for part, by in (("rows", "row"), ("lines", "line"), ("arrays", "name")):
            there = {r[by]: r for r in y[part]}
            for r in x[part]:
                r["random"] = _counts(there.get(r[by], r))


def _counts(x):
    return dict({k: x[k] for k in ("accesses", "hits", "misses", "false_sharing")}, reasons=dict(x["reasons"]))


def _shaped(levels, row, rows_of, reasons):
    """The simulator's levels, with what each instruction, line of code, array and group of sets did."""
    out = []
    for x in levels:
        if not x["accesses"]:
            continue
        sites, lines = {}, {}
        for s, t in x.pop("sites").items():
            r = row.get(rows_of[s], {"line": None, "text": "", "array": ""})
            sites[rows_of[s]] = {"row": rows_of[s], "line": r["line"], "text": r["text"], "array": r["array"], **t}
            sum_ = lines.setdefault(r["line"], {"line": r["line"], "accesses": 0, "hits": 0, "misses": 0, "false_sharing": 0, "reasons": dict.fromkeys(reasons, 0)})
            for k in ("accesses", "hits", "misses", "false_sharing"):
                sum_[k] += t[k]
            for k, v in t["reasons"].items():
                sum_["reasons"][k] += v
        x["rows"] = sorted(sites.values(), key=lambda r: (-r["misses"], -r["accesses"]))
        x["lines"] = sorted(lines.values(), key=lambda r: (-r["misses"], -r["accesses"]))
        x["arrays"] = [{"name": k if k != "other" else "everything else", **v} for k, v in sorted(x.pop("regions").items(), key=lambda kv: -kv[1]["misses"])]
        if "sets" in x:
            by = -(-x["sets"]["count"] // SETS)
            x["sets"] = {"count": x["sets"]["count"], "each": by, **{k: _group(x["sets"][k], by) for k in ("accesses", "misses", "conflict")}}
        out.append(x)
    return out


def look(chip_name=None, start=None, changes=None, most=MOST, **program):
    """The program's call on a chip: the levels, what each had to do, and why it missed, by line of code, instruction, array and set."""
    m = _module("model")
    c = changed(chip(chip_name), changes)
    ways_in = c["starts"]
    start = start or next(iter(ways_in.values()))
    if start not in ways_in.values():
        raise core.Refused(f"{c['name']} has no way in at {start}. Choose from {', '.join(ways_in.values())}.")
    shaped, raw, rows_of = memory.trace(**program, count=1, raw=most)
    specs = {x["id"]: x for x in c["memory"]}
    share = m.value(specs[start], "count") or 1
    cores = max(1, int(share if isinstance(share, (int, float)) else 1) * int(m.value(specs[start], "shared_by", 1) or 1))
    accesses, fill = ordered(raw, cores)
    if not accesses or fill == len(accesses):
        raise core.Refused("This call makes no loads or stores of its own, so there is nothing to put through the caches." if not fill else "The first call alone has more accesses than can be simulated. Choose a smaller n.")
    regions = [(a["name"], a["at"], a["at"] + a["bytes"]) for a in shaped["arrays"] if a["at"]]
    try:
        got = m.run(c["memory"], accesses, {u: (start, u) for u in range(cores)}, regions, skip=fill)
    except m.Refused as e:
        raise core.Refused(str(e))
    row = {r["row"]: r for r in shaped["rows"]}
    path, at = [], start
    while at:
        path.append(at)
        at = specs[at].get("next")
    levels = _shaped(got["levels"], row, rows_of, m.REASONS)
    onpath = lambda list_: sorted((x for x in list_ if x["id"] in path), key=lambda x: path.index(x["id"])) + [x for x in list_ if x["id"] not in path]  # noqa: E731
    levels = onpath(levels)
    other, rules, left_out = None, None, got["left_out"]
    # where nobody knows which line a level drops, the call runs a second time with a line drawn at random. Nothing dropped, nothing to tell apart
    loose = [x["id"] for x in levels if "sets" in x and not x["rule_known"]]
    if any(x["ever_dropped"] for x in levels if x["id"] in loose):
        drawn = [dict(x, replacement={"value": "random", "unit": "", "kind": "modelled", "source": "to see how much the rule matters"}) if x["id"] in loose else x for x in c["memory"]]
        other = onpath(_shaped(m.run(drawn, accesses, {u: (start, u) for u in range(cores)}, regions, skip=fill)["levels"], row, rows_of, m.REASONS))
        _beside(levels, other)
        who = [x["id"] for x in levels if x["id"] in loose and x["ever_dropped"]]
        names = " and ".join(specs[k]["name"] for k in who)
        rules = {"levels": who, "why": f"Which line {names} {'drop' if len(who) > 1 else 'drops'} when there is no room isn't known. So the call ran under two rules: the line unused longest goes, or one drawn at random. "
                 "Where they differ by more than 1% you see both ends. They are two guesses, not limits: the chip may do something else. The pictures show the first rule."}
        left_out = [t for t in left_out if not t.endswith("The one unused longest is dropped here.")]
    notes = list(shaped["notes"])
    if shaped["accesses"] > got["accesses"]:
        notes.insert(0, f"Only the first {got['accesses']:,} of {shaped['accesses']:,} accesses went through the caches.")
    if len(shaped["threads"]) > 1:
        notes.append(f"Threads that run at the same time take turns here, one access each, {'each on a core of its own' if len(shaped['threads']) <= cores else f'on {cores} cores'}. On the chip they drift.")
    if c["kind"] and core.machine()["cpu"].lower().replace(" ", "_") != c["id"]:
        notes.append(f"The addresses are those of the ARM build that ran on this Mac, not of a build for {c['name']}.")
    return {"kind": "modelled", "chip": {k: c[k] for k in ("id", "name", "kind", "about", "memory", "starts", "notes")}, "curves": c["curves"], "start": start, "path": path, "changes": changes or {},
            "n": shaped["n"], "function": shaped["function"], "says": shaped.get("says", ""), "warm": shaped["warm"], "command": shaped["command"], "accesses": got["accesses"], "of": shaped["accesses"], "bytes": got["bytes"], "names": got["names"],
            "levels": levels, "wait": _waits(levels, other, specs), "rules": rules, "sharing": SHARING if any(x["false_sharing"] for x in levels) else None, "left_out": left_out, "notes": notes,
            "sources": {"addresses": {"kind": "measured", "source": "one call added before each load and store of the build's own assembly (cpu/memtrace.h)"},
                        "caches": {"kind": "modelled", "source": f"cache/model.py, with the levels of {c['name']} as its file gives them"}}}
