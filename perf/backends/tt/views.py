"""Closer views of one program in a saved report: the core grid, one Tensix over time, and the load on the NoC's links.

    python3 explorer.py tt grid [REPORT]                each core and what limits it
    python3 explorer.py tt core [REPORT] --core 1,2     its five RISC-V cores, its units and its circular buffers over time
    python3 explorer.py tt noc [REPORT or TRACE]        bytes on each link of both networks

REPORT is a tt-metal profiler folder, any of its files, or the name of a recorded example (--list). --json gives the numbers.
Everything here is read from files. What a file lacks is said, with what to set to record it, and is never filled in.
"""
from __future__ import annotations

import argparse
import functools
import json
from collections import defaultdict
from pathlib import Path

from . import chips, explain, logs
from . import noc as noc_

SAVED = Path(__file__).resolve().parent / "tests/saved"
EXAMPLES = {
    "blackhole-matmul": ("blackhole_matmul", "Two operations on a Blackhole, 33 of its cores"),
    "wormhole-n300": ("wormhole_n300", "Three operations on the two Wormhole chips of an n300"),
    "noc-allgather": ("noc_allgather.json", "Every NoC transfer of one core in an all-gather"),
}
JOBS = {"BRISC": ("B", "moves data"), "NCRISC": ("NC", "moves data"), "TRISC_0": ("T0", "unpack"), "TRISC_1": ("T1", "math"), "TRISC_2": ("T2", "pack")}
UNITS = (("matrix", "Matrix unit", "FPU_COUNTER"), ("vector", "Vector unit", "SFPU_COUNTER"), ("either", "Matrix or vector unit", "MATH_COUNTER"),
         ("unpack0", "Unpacker 0", "UNPACK0_BUSY_THREAD0"), ("unpack1", "Unpacker 1", "UNPACK1_BUSY_THREAD0"), ("pack", "Packer", "PACKER_BUSY"))
WORDS = {"compute": "computing", "dependency": "waiting for data", "transfer": "moving data between chips", "launch": "starting and ending", "imbalance": "finished early",
         "memory": "DRAM and NoC", "sync": "waiting for another core", "scalar": "RISC-V work", "frontend": "issuing instructions", "unexplained": "not explained by the log"}
LETTER = {"compute": "C", "dependency": "D", "transfer": "T", "launch": "L", "imbalance": "E", "memory": "M", "sync": "S", "scalar": "R", "frontend": "F", "unexplained": "?"}
HOW = {
    "waits": ("How long compute waited for its buffers", "TT_METAL_DEVICE_PROFILER=1 TT_METAL_PROFILER_SUM=1", "Gives one total a program for each core."),
    "buffers": ("When each circular buffer filled and emptied", "TT_METAL_STREAMING_PROFILER=1 TT_METAL_STREAMING_PROFILER_SYNC_EVENTS=1 TT_METAL_STREAMING_PROFILER_ZONE_CSV=profile_log_device.csv",
                "Blackhole only, and not together with TT_METAL_DEVICE_PROFILER. It gives each push, pop and wait with the buffer's number, not how many tiles."),
    "counters": ("How long the matrix unit, vector unit, unpackers and packer were busy", "TT_METAL_DEVICE_PROFILER=1 TT_METAL_PROFILE_PERF_COUNTERS=39", "Gives one total a program for each core."),
    "units": ("When those units were busy", "", "tt-metal v0.84.0 records no unit over time. Put DeviceZoneScopedN(\"name\") around parts of the compute kernel: its zones then show on T0, T1 and T2 here."),
    "noc": ("The program's transfers", "TT_METAL_DEVICE_PROFILER=1 TT_METAL_DEVICE_PROFILER_NOC_EVENTS=1", "It slows the program down, so take times from a run without it."),
}


@functools.lru_cache(maxsize=4)
def _load(path, _stamp):
    return logs.load(path)


def report(what=None):
    """The log a name or a path stands for."""
    path = SAVED / EXAMPLES[what][0] if what in EXAMPLES else Path(what).expanduser()
    if path.suffix == ".json":
        raise logs.BadLog(f"{path.name} is a NoC trace alone. It shows in the network view; the others need a device log.")
    if not path.exists():
        raise logs.BadLog(f"There is no {path}. Recorded examples: {', '.join(EXAMPLES)}.")
    newest = max((f.stat().st_mtime_ns for f in (path.iterdir() if path.is_dir() else [path])), default=0)
    return _load(str(path), newest)


def runs(log) -> list[dict]:
    return [{"at": i, "id": r.label, "op": r.op, "chip": r.chip, "cores": len(r.cores), "cycles": r.end - r.start, "noc": bool(r.noc)} for i, r in enumerate(log.runs)]


def pick(log, which=None):
    """A program by its id, by its place (@2), or the longest one."""
    found = list(log.runs)
    if which not in (None, ""):
        which = str(which)
        found = [r for i, r in enumerate(log.runs) if which == (f"@{i}" if which.startswith("@") else r.label)]
        if not found:
            raise logs.BadLog(f"No program {which}. This report has: " + ", ".join(f"{r.label} ({r.op}, chip {r.chip})" for r in log.runs[:20]) + ".")
    return max(found, key=lambda r: r.end - r.start)


def _head(what, log, run):
    chip = chips.find(log.arch)
    if not chip:
        raise logs.BadLog(f"The log is from {log.arch}, whose layout isn't known here.")
    return chip, {"source": "recorded", "report": what if what in EXAMPLES else str(log.path), "example": EXAMPLES[what][1] if what in EXAMPLES else "", "arch": log.arch, "name": chip.name,
                  "clock": log.clock, "run": {"at": log.runs.index(run), "id": run.label, "op": run.op, "chip": run.chip, "cycles": run.end - run.start, "seconds": (run.end - run.start) / log.clock}}


def _record(log, *names) -> list[dict]:
    """What to record for what isn't in the log."""
    have = {"waits": log.has & {"front", "back"}, "buffers": "buffers" in log.has, "counters": "counters" in log.has, "noc": "noc" in log.has, "units": False}
    return [{"id": n, "lacks": HOW[n][0], "set": HOW[n][1], "note": HOW[n][2]} for n in names if not have[n]]


def _layout(chip):
    return [{"x": x, "y": y, "is": kind} for (x, y), kind in sorted(chips.tiles(chip).items(), key=lambda t: (t[0][1], t[0][0]))]


# ---------------------------------------------------------------- the core grid

def grid(what, which=None) -> dict:
    log = report(what)
    run = pick(log, which)
    chip, out = _head(what, log, run)
    told = explain.explain_run(run, log, chip, "recorded")
    cores = []
    for xy, core in sorted(run.cores.items()):
        book = told.cores.get(xy)
        causes = [{k: c[k] for k in ("id", "share", "source", "detail", "evidence")} for c in (book.causes() if book else [])]
        rest = max(0.0, 1 - sum(c["share"] for c in causes))
        top = causes[0] if causes else None
        spans = core.kernel.values()
        cores.append({"x": xy[0], "y": xy[1], "limit": top["id"] if top and top["share"] >= rest else "unexplained", "causes": causes, "unexplained": rest,
                      "start": min(s for s, _ in spans) - run.start, "end": max(e for _, e in spans) - run.start})
    notes = list(log.notes)
    ran = int(logs.number(run.row.get("CORE COUNT"), 0) or 0)
    if ran > len(cores):
        notes.append(f"The operation ran on {ran} cores and this log has the RISC-V times of {len(cores)}. The others are drawn as not recorded.")
    if chip.id == "blackhole":
        notes.append("Two columns of ten Tensix tiles are switched off on every current board. A log doesn't say which.")
    if any(c["source"] == "modelled" for t in cores for c in t["causes"]):
        notes.append("Computing time is modelled here: tt-metal's ideal time for the operation, not a reading of the matrix unit.")
    return out | {"grid": chip.grid, "tiles": _layout(chip), "cores": cores, "words": WORDS, "notes": notes, "record": _record(log, "waits", "counters", "noc")}


# ---------------------------------------------------------------- one Tensix over time

def core(what, which=None, xy=None) -> dict:
    log = report(what)
    run = pick(log, which)
    _, out = _head(what, log, run)
    xy = tuple(xy) if xy else next(iter(sorted(run.cores)))
    if xy not in run.cores:
        raise logs.BadLog(f"Program {run.label} has no core {xy[0]},{xy[1]} in this log. It has: " + " ".join(f"{x},{y}" for x, y in sorted(run.cores)))
    c, zero = run.cores[xy], run.start
    lanes = []
    for risc, (short, job) in JOBS.items():
        if risc not in c.kernel and risc not in c.fw:
            continue
        zones = [{"name": z.name, "is": logs.WAITS.get(z.name, "zone"), "start": z.start - zero, "end": z.end - zero,
                  "buffer": next((n for r, w, n, t in c.buffers if r == risc and w == logs.WAITS.get(z.name) and z.start <= t <= z.end), None)} for z in c.zones if z.risc == risc]
        lanes.append({"id": risc, "name": short, "job": job, "firmware": _span(c.fw.get(risc), zero), "kernel": _span(c.kernel.get(risc), zero),
                      "zones": sorted(zones, key=lambda z: z["start"]) + _trips(run, xy, risc, c.moved, zero),
                      "waited": {k: c.waits[risc, k] for k in ("front", "back", "sem") if c.waits.get((risc, k))}})
    units = [{"id": i, "name": name, "counter": key, "busy": c.counters[key][0], "of": c.counters[key][1]} for i, name, key in UNITS if key in c.counters]
    notes = list(log.notes)
    if units:
        notes.append("A unit's bar is its total for the program, not when it was busy.")
    if run.traced:
        notes.append("The NoC transfers come from another run of the program, so they aren't on this timeline.")
    return out | {"core": list(xy), "cores": [list(p) for p in sorted(run.cores)], "end": run.end - zero, "lanes": lanes, "units": units, "buffers": _buffers(c, zero),
                  "notes": notes, "record": _record(log, "buffers", "counters", "units", *(() if log.has & {"front", "back"} else ("waits",)), "noc")}


def _span(pair, zero):
    return [pair[0] - zero, pair[1] - zero] if pair else None


def _trips(run, xy, risc, moved, zero):
    """What the NoC trace says this RISC-V core waited for: each barrier, from its start to its end."""
    out, opened = [], {}
    if run.traced:
        return out
    for e in sorted((e for e in run.noc if e["src"] == xy and e["proc"] == risc), key=lambda e: e["t"]):
        if e["type"].endswith("_BARRIER_START"):
            opened[e["type"][:-6], e["noc"]] = e["t"]
        elif e["type"].endswith("_BARRIER_END") and (e["type"][:-4], e["noc"]) in opened:
            out.append({"name": e["type"][:-4], "is": "barrier", "start": opened.pop((e["type"][:-4], e["noc"])) + moved - zero, "end": e["t"] + moved - zero, "buffer": None})
    return out


def _buffers(c, zero):
    """Each circular buffer: its pushes, pops, and the stretches in which a core waited because it held too little or was too full.

    The profiler gives no amounts. When every push has a pop, a level is worked out as if each pop took what one push had put in."""
    by = defaultdict(lambda: {"push": [], "pop": [], "front": [], "back": []})
    for risc, what, n, t in c.buffers:
        if what in ("push", "pop"):
            by[n][what].append(t - zero)
        else:
            z = next((z for z in c.zones if z.risc == risc and logs.WAITS.get(z.name) == what and z.start <= t <= z.end), None)
            if z:
                by[n][what].append([z.start - zero, z.end - zero, JOBS[risc][0]])
    out = []
    for n, b in sorted(by.items()):
        level, now = [[0, 0]], 0
        for t, step in sorted([(t, 1) for t in b["push"]] + [(t, -1) for t in b["pop"]], key=lambda s: (s[0], -s[1])):
            now += step
            level.append([t, now])
        fits = len(b["push"]) == len(b["pop"]) > 0 and min(v for _, v in level) >= 0
        out.append({"id": n, "pushes": sorted(b["push"]), "pops": sorted(b["pop"]), "too_empty": sorted(b["front"]), "too_full": sorted(b["back"]), "level": level if fits else None,
                    "level_source": "modelled" if fits else None,
                    "level_note": "Counted in pushes, as if each pop took what one push put in: the log has no amounts." if fits
                    else f"{len(b['push'])} pushes and {len(b['pop'])} pops, so they moved different amounts and no level can be worked out."})
    return out


# ---------------------------------------------------------------- the networks

def _fits(events):
    """The chips on which every address in a trace is a tile."""
    return [c for c in chips.CHIPS.values() if all(chips.tiles(c).get(p) for e in events for p in (e["src"], e["dst"]) if p)]


def noc(what, which=None, arch=None) -> dict:
    path = SAVED / EXAMPLES[what][0] if what in EXAMPLES else Path(what).expanduser()
    notes = []
    if path.suffix == ".json":
        if not path.exists():
            raise logs.BadLog(f"There is no {path}.")
        try:
            events = logs.noc_trace(path)
        except (ValueError, KeyError, TypeError, AttributeError) as err:
            raise logs.BadLog(f"{path.name} isn't a NoC trace from tt-metal.") from err
        fit = [chips.find(arch)] if arch else _fits(events)
        if len(fit) != 1 or not fit[0]:
            raise logs.BadLog(f"{path.name} doesn't say which chip it is from" + (", and its addresses fit both" if len(fit) > 1 else "") + ". Add --arch wormhole or --arch blackhole.")
        chip = fit[0]
        if not arch:
            notes.append(f"The trace doesn't name its chip. {chip.name} is the only one on which every address in it is a tile.")
        out = {"source": "recorded", "report": what if what in EXAMPLES else str(path), "example": EXAMPLES[what][1] if what in EXAMPLES else "", "arch": chip.id, "name": chip.name, "clock": chip.clock, "run": None}
        record = []
    else:
        log = report(what)
        run = pick(log, which)
        chip, out = _head(what, log, run)
        events, record = run.noc, _record(log, "noc")
    base = out | {"grid": chip.grid, "tiles": _layout(chip), "link_peak": chip.link, "links": [], "ports": [], "flows": [], "transfers": 0, "bytes": 0, "cycles": 0, "sources": 0}
    if not events:
        return base | {"notes": ["This report has no NoC trace, so there is nothing to draw on the links."], "record": record or _record_noc()}
    t = noc_.traffic(events, chip, {})
    moving = [e["t"] for e in events if e["bytes"]]
    cycles = max(moving) - min(moving) if moving else 0
    ways = {(0, "x"): (1, 0), (0, "y"): (0, 1), (1, "x"): (-1, 0), (1, "y"): (0, -1)}
    w, h = chip.grid
    links, ports = [], []
    for key, size in t.links.most_common():
        full = size / (cycles * chip.link) if cycles else None
        if key[0] in ("out", "in"):
            ports.append({"noc": key[2], "x": key[1][0], "y": key[1][1], "way": key[0], "bytes": size, "of_peak": full})
        else:
            n, x, y, axis = key
            dx, dy = ways[n, axis]
            links.append({"noc": n, "x": x, "y": y, "to": [(x + dx) % w, (y + dy) % h], "bytes": size, "of_peak": full})
    sources = sorted({e["src"] for e in events})
    notes.append("Bytes are recorded. The links they crossed are worked out from the documented routes, so loads are modelled.")
    if t.fabric:
        notes.append("Some data went on to other chips. Only its way to this chip's Ethernet tile is counted.")
    if t.lost:
        notes.append(f"{t.lost} transfers don't say where they went and are on no link.")
    if len(sources) == 1:
        notes.append(f"The trace holds one core ({sources[0][0]},{sources[0][1]}), so the links show its traffic alone and say nothing of congestion.")
    return base | {"links": links, "ports": ports, "transfers": t.count, "bytes": sum(e["bytes"] for e in events if e["bytes"] and not e["type"].startswith(("FABRIC", "SEMAPHORE")) and not e["type"].endswith("SET_STATE")), "cycles": cycles, "sources": len(sources),
                   "flows": [{"x": xy[0], "y": xy[1], "risc": p, "read": f.read, "written": f.written, "moving": f.moving, "waiting": f.waiting, "working": f.working, "exact": f.exact}
                             for (xy, p), f in sorted(t.flows.items())], "notes": notes, "record": record}


def _record_noc():
    return [{"id": "noc", "lacks": HOW["noc"][0], "set": HOW["noc"][1], "note": HOW["noc"][2]}]


# ---------------------------------------------------------------- as text

def _title(v):
    run = v["run"]
    what = f"{run['op']} (program {run['id']}, chip {run['chip']}), {run['cycles']:,} cycles, {run['seconds'] * 1e6:.1f} µs" if run else "a NoC trace"
    return f"{v['name']}, recorded: {what}\n" + (f"  Example: {v['example']}. Not run here.\n" if v["example"] else f"  From {v['report']}\n")


def _tail(v):
    out = [""] + [f"  {n}" for n in v["notes"]]
    for r in v["record"]:
        out += ["", f"  Not recorded: {r['lacks'][0].lower() + r['lacks'][1:]}."] + ([f"    Set {r['set']}"] if r["set"] else []) + [f"    {r['note']}"]
    return "\n".join(out)


def grid_text(v):
    at = {(c["x"], c["y"]): c for c in v["cores"]}
    kind = {(t["x"], t["y"]): t["is"] for t in v["tiles"]}
    out = [_title(v), "      " + " ".join(f"{x:>2}" for x in range(v["grid"][0]))]
    for y in range(v["grid"][1]):
        out.append(f"  {y:>2}  " + " ".join(f"{LETTER.get(at[x, y]['limit'], '#') if (x, y) in at else {'tensix': '.', 'dram': '-', '': ' '}.get(kind[x, y], '-'):>2}" for x in range(v["grid"][0])))
    seen = defaultdict(int)
    for c in v["cores"]:
        seen[c["limit"]] += 1
    out += ["", "  " + "; ".join(f"{LETTER.get(k, '#')} {WORDS.get(k, k)}, {n} cores" for k, n in sorted(seen.items(), key=lambda s: -s[1])), "  . Tensix tile not recorded, - another kind of tile", ""]
    out += [f"  {'core':<7}{'ends':>9}  what its time went on"]
    for c in v["cores"]:
        parts = [f"{WORDS.get(k['id'], k['id'])} {k['share']:.0%}{' (modelled)' if k['source'] == 'modelled' else ''}" for k in c["causes"] if k["share"] >= 0.005] + ([f"not explained {c['unexplained']:.0%}"] if c["unexplained"] >= 0.005 else [])
        out.append(f"  {c['x']},{c['y']:<5}{c['end']:>9,}  " + ", ".join(parts))
    return "\n".join(out) + "\n" + _tail(v)


def core_text(v, width=72):
    end = max(1, v["end"])

    def bar(parts):
        cells = [" "] * width
        for s, e, mark in parts:
            for i in range(max(0, int(s / end * width)), min(width, max(int(s / end * width) + 1, int(e / end * width)))):
                cells[i] = mark
        return "".join(cells)
    out = [_title(v), f"  Core {v['core'][0]},{v['core'][1]}, from the program's start to its end", ""]
    for l in v["lanes"]:
        parts = [(*l["firmware"], "-")] if l["firmware"] else []
        parts += [(*l["kernel"], "=")] if l["kernel"] else []
        parts += [(z["start"], z["end"], {"front": "w", "back": "f", "sem": "s", "barrier": "b"}.get(z["is"], "#")) for z in l["zones"]]
        k = l["kernel"] or l["firmware"]
        out.append(f"  {l['name']:<3}{l['job']:<11}|{bar(parts)}|  {k[0]:,} to {k[1]:,}")
        out += [f"      waited {n:,} cycles in all {({'front': 'for data', 'back': 'for room', 'sem': 'for another core'})[w]}" for w, n in l["waited"].items()]
    for b in v["buffers"]:
        top = max((n for _, n in b["level"]), default=0) if b["level"] else 0
        steps = [(t, nxt, min(9, n)) for (t, n), (nxt, _) in zip(b["level"], b["level"][1:] + [[end, 0]])] if b["level"] else []
        out.append(f"  buffer {b['id']:<7}|{bar([(s, e, str(n)) for s, e, n in steps if n]) if b['level'] else bar([(t, t, '+') for t in b['pushes']] + [(t, t, '-') for t in b['pops']])}|  "
                   + (f"at most {top} pushes in it (modelled)" if b["level"] else b["level_note"]))
    out += [f"  {u['name']}: busy {u['busy'] / max(1, u['of']):.0%} of {u['of']:,} cycles, in all" for u in v["units"]]
    out += ["", "  - firmware, = kernel, # a zone of the program's own, w waits for data, f waits for room, s waits for another core, b waits for the NoC"]
    return "\n".join(out) + "\n" + _tail(v)


def noc_text(v):
    out = [_title(v)]
    if v["links"]:
        out.append(f"  {v['transfers']} transfers, {v['bytes']:,} bytes, in the {v['cycles']:,} cycles from the first to the last\n")
        out.append(f"  {'link':<20}{'bytes':>9}  of a link's documented peak (modelled)")
        for l in v["links"][:16]:
            name = f"NoC {l['noc']} {l['x']},{l['y']} > {l['to'][0]},{l['to'][1]}"
            out.append(f"  {name:<20}{l['bytes']:>9,}  {l['of_peak'] or 0:.1%}")
        if len(v["links"]) > 16:
            out.append(f"  and {len(v['links']) - 16} more (--json)")
        out += [""] + [f"  Core {f['x']},{f['y']} {JOBS.get(f['risc'], (f['risc'],))[0]}: read {f['read']:,} bytes, wrote {f['written']:,}; cycles moving data {f['moving']:,.0f}, waiting for a signal {f['waiting']:,.0f}, other {f['working']:,.0f}"
                       + ("" if f["exact"] else " (modelled)") for f in v["flows"][:12]]
    return "\n".join(out) + "\n" + _tail(v)


def main(argv) -> int:
    ap = argparse.ArgumentParser(prog="explorer.py tt", description=__doc__.split("\n\n")[0], epilog=__doc__.split("\n\n")[2], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("view", choices=["grid", "core", "noc"])
    ap.add_argument("report", nargs="?", help="a profiler folder or file, or a recorded example")
    ap.add_argument("--run", help="a program's id, or @N for the Nth in --list (default: the longest)")
    ap.add_argument("--core", help="for `core`: which, as X,Y")
    ap.add_argument("--arch", choices=["wormhole", "blackhole"], help="for `noc`: the chip, when a trace alone doesn't settle it")
    ap.add_argument("--list", action="store_true", help="the recorded examples, or a report's programs")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.list:
            got = runs(report(a.report)) if a.report else [{"report": k, "what": v[1]} for k, v in EXAMPLES.items()]
            print(json.dumps(got, indent=1) if a.json else "\n".join(f"@{r['at']:<3} {r['id']:<8} {r['op']}, chip {r['chip']}, {r['cores']} cores, {r['cycles']:,} cycles" if "at" in r else f"{r['report']:<18} {r['what']}" for r in got))
            return 0
        what = a.report or ("noc-allgather" if a.view == "noc" else "blackhole-matmul")
        if a.view == "core":
            try:
                xy = tuple(map(int, a.core.split(","))) if a.core else None
                if xy and len(xy) != 2:
                    raise ValueError
            except ValueError:
                raise logs.BadLog("--core takes two numbers, such as 1,2.") from None
            got = core(what, a.run, xy)
        else:
            got = grid(what, a.run) if a.view == "grid" else noc(what, a.run, a.arch)
    except (logs.BadLog, OSError, UnicodeDecodeError) as err:
        raise SystemExit(str(err)) from err
    print(json.dumps(got, indent=1) if a.json else {"grid": grid_text, "core": core_text, "noc": noc_text}[a.view](got))
    return 0
