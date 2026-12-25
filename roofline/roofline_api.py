"""The roofline as one document, for the page, the command and the agent tool. FORMAT.md has its shape.

`make` finds what can count the thing asked about (sources/), reads each point against the chip's ceilings (ceilings.py, reading.py), and keeps the result,
so that a later attempt can be compared with it.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import importlib.util
import json
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
import ceilings  # noqa: E402
import reading  # noqa: E402
from ceilings import Refused  # noqa: E402

PROG = "python3 explorer.py roofline"
C = {".c": "c", ".cc": "c++", ".cpp": "c++", ".cxx": "c++"}
AMD = {".cl": "cl", ".hip": "hip"}
FORMAT = 1
MOST_KEPT, MOST_LOG = 200, 600
KINDS = {"measured": "Measured by the hardware's clocks or counters, on the machine named.", "counted": "Counted from the instructions that ran.", "published": "Published by the maker.",
         "modelled": "Worked out by a model from other numbers, such as a simulated cache.", "simulated": "From an emulator that runs the real instructions, on no real card.", "unknown": "Nobody here knows."}
EXAMPLES = [            # what the page offers: (id, title, what it shows, request)
    ("triad", "A triad: memory limits it", "Two multiply-adds' worth of work for 24 bytes. Counted and timed on this Mac", {"file": "roofline/tests/programs/triad.c"}),
    ("matmul_naive", "A matrix multiply, plain", "Strides through a matrix by column. Counted and timed on this Mac", {"file": "roofline/tests/programs/matmul_naive.c"}),
    ("matmul_blocked", "The same multiply, in blocks", "Compare it with the plain one", {"file": "roofline/tests/programs/matmul_blocked.c"}),
    ("polynomial", "A polynomial in registers", "Arithmetic and nothing else. Counted and timed on this Mac", {"file": "roofline/tests/programs/polynomial.c"}),
    ("three_loops", "Three loops of one function", "Each loop is its own point, and they are shown over time", {"file": "roofline/tests/programs/three_loops.c"}),
    ("chase", "A pointer chase", "What a roofline can't show", {"file": "roofline/tests/programs/chase.c"}),
    ("particles", "One field of a large struct, on an L4", "From a recorded launch of a CUDA kernel. Nothing runs", {"launch": "particles"}),
    ("saxpy_amd", "saxpy on an MI300, emulated", "Counts from AMD's emulator, so there is no time", {"file": "amd/examples/saxpy.cl", "chip": "gfx942"}),
    ("blackhole", "A matrix multiply on a Blackhole", "From a saved report of Tenstorrent's profiler", {"file": "perf/backends/tt/tests/saved/blackhole_matmul"}),
]


def source(name):
    """One file of sources/, by its path: `cpu`, `tt` and `cuda` are names other folders have too."""
    key = "roofline_from_" + name
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, HERE / "sources" / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        order = list(sys.path)
        sys.modules[key] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            del sys.modules[key]
            raise
        sys.path[:] = order + [p for p in sys.path if p not in order]       # what it added comes last, whoever asked first
    return sys.modules[key]


def asked(name, call, *args, **more):
    """A source's answer; whatever it refuses with becomes ours."""
    mod = source(name)
    try:
        return getattr(mod, call)(*args, **more)
    except Refused:
        raise
    except Exception as err:
        if type(err).__name__ in ("Refused", "Untold", "Missing", "BadLog"):
            raise Refused(str(err)) from None
        raise


# ---------------------------------------------------------------- kept results

def folder() -> Path:
    """Beside the saved answers of `why`, by the same rule."""
    return Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer")) / "rooflines"


def keep(doc) -> dict:
    """Save it under an id that says what it is about. The oldest go when there are too many."""
    data = json.dumps({k: v for k, v in doc.items() if k not in ("id", "when")}, sort_keys=True).encode()
    name = re.sub(r"[^\w]+", "-", doc["title"]).strip("-")[:40] or "roofline"
    doc["id"] = f"{name}-{hashlib.sha256(data).hexdigest()[:8]}"
    box = folder()
    box.mkdir(parents=True, exist_ok=True)
    tmp = box / f".{doc['id']}.{os.getpid()}.{threading.get_ident()}"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(doc, f)
    os.replace(tmp, box / f"{doc['id']}.json")
    for old in _files()[MOST_KEPT:]:
        old.unlink(missing_ok=True)
    return doc


def _files():
    def when(f):
        try:
            return f.stat().st_mtime
        except OSError:
            return 0
    return sorted((f for f in folder().glob("*.json") if not f.name.startswith(".")), key=when, reverse=True)


def kept() -> list:
    out = []
    for f in _files():
        try:
            d = json.loads(f.read_text())
            out.append({k: d[k] for k in ("id", "title", "when", "on", "from")} | {"says": d["points"][0]["reading"]["says"]})
        except (OSError, ValueError, LookupError, TypeError):
            continue
    return out


def find(ident) -> dict:
    """One kept result by its id, or by any part of it that fits only one; `last` is the newest."""
    files = _files()
    hits = files[:1] if ident == "last" else [f for f in files if ident and ident in f.stem]
    hits = [f for f in hits if f.stem == ident] or hits
    if len(hits) != 1:
        raise Refused(f"{'More than one kept result fits' if hits else 'No kept result fits'} {str(ident)[:100]!r}. List them with: {PROG} --list")
    try:
        d = json.loads(hits[0].read_text())
    except (OSError, ValueError):
        raise Refused(f"The kept result {hits[0].stem} can't be read. Run it again.") from None
    if d.get("format") != FORMAT:
        raise Refused(f"The kept result {hits[0].stem} is of another version. Run it again.")
    return d


# ---------------------------------------------------------------- making one

def _shown(p, chip, cores, ghz):
    """A point with what the chart and the text need."""
    out = {**p, "reading": reading.read(p, chip, cores, ghz), "intensity": reading.intensity(p)}
    total = sum((p.get("ops") or {}).values())
    out["rate"] = total / p["seconds"] if total and p.get("seconds") and p.get("unit") != "cycles" else None
    return out


def _brief(p, chip, cores, ghz):
    """One stretch of the time axis: when, how long, and how near which ceiling."""
    ls = reading.limits(p, chip, cores, ghz)
    top = ls[0] if ls else None
    total = sum((p.get("ops") or {}).values())
    return {"id": p["id"], "name": p["name"], "start": p["start"], "seconds": p["seconds"], "rate": total / p["seconds"] if total and p["seconds"] else None, "intensity": reading.intensity(p),
            "limit": top and top["id"], "what": top and top["what"], "share": top and top["share"]}


def document(got, chip, cores, title, on, kind) -> dict:
    ghz = got.get("ghz")
    plain = chip or {"id": None, "name": on, "kind": kind, "page": None, "scopes": [], "levels": [], "ceilings": [], "unknown": []}
    points = [_shown(p, plain, cores, ghz) for p in got["points"]]
    log = [_brief(p, plain, cores, ghz) for p in got["log"]]
    if len(log) > MOST_LOG:
        got["notes"].append(f"The time axis shows the first {MOST_LOG} of {len(log):,} stretches.")
        log = log[:MOST_LOG]
    used = {c for p in points for x in p["reading"]["limits"] for c in x["ceiling"]}
    return {"format": FORMAT, "title": title, "when": int(time.time()), "on": on, "from": kind, "cores": cores, "ghz": ghz, "chip": plain, "points": points, "log": log, "notes": got["notes"],
            "chart": any(p["intensity"] for p in points) and bool(plain["ceilings"]), "used": sorted(used), "source": got.get("source"), "function": got.get("function"), "n": got.get("n"), "command": got.get("command")}


def make(request) -> dict:
    """{"file" or "launch" or "answer" or "points", "function", "chip", "n", "flags", "compiler", "cores"} to a document, kept."""
    r = {k: v for k, v in request.items() if v not in (None, "")}
    given = [k for k in ("file", "source", "launch", "answer", "points") if k in r]
    if len(given) != 1:
        raise Refused("Say one thing to look at: a file, a recorded launch, or a saved answer of `why`.")
    how = given[0]
    if how == "answer":
        return _answer(r)
    if how == "launch":
        return _launch(r)
    if how == "points":
        return _own(r["points"], r)
    if how == "source":
        name = str(r.get("name") or "kernel.c")
        return _code(str(r["source"]), Path(name).name, r)
    path = Path(str(r["file"]))
    path = path if path.is_absolute() or path.exists() else ROOT / path
    if not path.exists():
        raise Refused(f"There is no file {r['file']}.")
    if path.is_dir() or path.suffix == ".csv":
        got = asked("tt", "points", path)
        return _done(got, r, path.name if path.is_dir() else path.parent.name, "tt")
    if path.suffix == ".json" and path.stat().st_size < 50_000_000:
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            raise Refused(f"{path.name} isn't JSON.") from None
        if isinstance(d, dict) and "points" in d:
            return _own(d, {**r, "title": path.stem})
    if path.suffix in (".json", ".gz"):
        api = source("cuda").api
        try:
            return _launch({**r, "launch": api.keep(api.view.load(path.read_bytes(), path.name))})
        except api.Refused as err:
            raise Refused(str(err)) from None
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise Refused(f"{path.name} isn't text.") from None
    return _code(text, path.name, r)


def _code(text, name, r):
    suffix = Path(name).suffix.lower()
    if suffix in AMD:
        chip = r.get("chip") or "gfx942"
        got = asked("amd", "points", text, chip, AMD[suffix], r.get("function"), r.get("flags") or "-O3")
        return _done(got, r, f"{got['function']} in {name}", "amd")
    if suffix in C:
        chip = ceilings.load(r.get("chip") or ceilings.here() or "this computer") if ceilings.here() else None
        if not chip:
            raise Refused("The roofline of a C function counts and times it on an Apple Mac's own cores, and this isn't one. A saved answer of `why` still has its limits: " + PROG + " --answer last")
        if chip["id"] != ceilings.here():
            raise Refused(f"A C function is timed on this computer, {ceilings.load(ceilings.here())['name']}. Its time says nothing about {chip['name']}.")
        got = asked("cpu", "points", text, r.get("function"), C[suffix], r.get("compiler") or "clang", r.get("flags") or "-O3", r.get("n"))
        if got["threads"]:
            cores = max(chip["scopes"], key=lambda s: s["cores"] or 0)["id"]
            got["ghz"] = None
        else:
            cores = "P1" if got["pcore"] is not False else "E1"
            if cores == "E1":
                got["notes"].append("Most of the timed calls ran on an efficiency core, so it is compared with that core's ceilings.")
        got["chip"], got["source"] = chip["id"], text
        return _done(got, {**r, "cores": r.get("cores") or cores}, f"{got['function']} in {name}", "cpu", chip)
    if suffix == ".cu":
        raise Refused(f"A CUDA kernel needs a recorded launch, and there is no card here. Record one: python3 explorer.py launch take {name}. It costs 2 to 4 cents and asks first. Then: {PROG} ID")
    raise Refused(f"The roofline takes C and C++ (.c, .cpp), OpenCL and HIP (.cl, .hip), a recorded CUDA launch, a Tenstorrent report, or a saved answer of `why`. {name} is none of them.")


def _launch(r):
    got = asked("cuda", "points", str(r["launch"]).partition("=")[2] or str(r["launch"]))
    return _done(got, r, got["points"][0]["name"], "cuda")


def _done(got, r, title, kind, chip=None):
    try:
        chip = chip or ceilings.load(got["chip"])
    except Refused as err:
        got["notes"].append(str(err))
        chip = None
    cores = r.get("cores") or (chip["scopes"][0]["id"] if chip else None)
    if chip and cores not in [s["id"] for s in chip["scopes"]]:
        raise Refused(f"{chip['name']} has no {cores!r}. There are: {', '.join(s['id'] for s in chip['scopes'])}.")
    doc = document(got, chip, cores, r.get("title") or title, chip["name"] if chip else str(got.get("chip") or "an unknown chip"), kind)
    return keep(doc)


def _answer(r):
    """A saved answer of `why`. Where something here can count the same work, that; else the answer's own limits."""
    old = asked("answer", "find", str(r["answer"]))
    backend, req = old["record"]["backend"], old.get("request") or {}
    file, why = Path(req.get("file") or "/none"), None
    try:
        if backend == "cuda":
            return _done(asked("cuda", "points", None, old["id"]), r, old["record"]["subject"].get("function") or "a kernel", "cuda")
        if backend == "tt":
            return _done(asked("tt", "points", file), r, file.parent.name, "tt")
        if backend == "cpu" and not req.get("command") and file.suffix in C and file.is_file():
            if old.get("file_sha256") and hashlib.sha256(file.read_bytes()).hexdigest() != old["file_sha256"]:
                raise Refused(f"{file.name} changed since that answer. For the file as it is now: {PROG} {file.name}")
            same = {"file": str(file), "function": req.get("function"), "n": (req.get("inputs") or {}).get("n"), "flags": req.get("flags")}
            return make({**same, **{k: v for k, v in r.items() if k != "answer"}})
    except Refused as err:
        why = str(err)
    try:
        got = asked("answer", "points", old)
    except Refused as err:
        raise Refused(f"{why} {err}" if why else str(err)) from None
    if why:
        got["notes"].append(why)
    doc = document(got, None, None, got["function"], old["record"]["target"]["name"], "answer")
    return keep(doc)


def _own(d, r):
    """Points somebody else counted: {"chip", "cores", "points", "notes"}, checked."""
    bad = checked(d)
    if bad:
        raise Refused("These points can't be used. " + " ".join(bad[:5]))
    got = {"points": d["points"], "log": [p for p in d.get("log") or []], "chip": d["chip"], "notes": list(d.get("notes") or []), "ghz": d.get("ghz")}
    for p in got["points"] + got["log"]:
        p.setdefault("ops", {}), p.setdefault("bytes", {}), p.setdefault("ops_source", "unknown"), p.setdefault("line", None), p.setdefault("seconds", None)
        for b in p["bytes"].values():
            b.setdefault("source", "unknown")
            b["written"] = b.get("written") or 0
    return _done(got, {**r, "cores": r.get("cores") or d.get("cores")}, d.get("title") or r.get("title") or "points", "points")


def checked(d) -> list:
    """What is wrong with a file of points, in words."""
    number = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x < 1e30  # noqa: E731
    if not isinstance(d, dict) or not isinstance(d.get("points"), list) or not d["points"]:
        return ["There must be a list called points."]
    bad = [] if isinstance(d.get("chip"), str) else ["chip must be the id of a chip."]
    sources = ("measured", "counted", "modelled", "simulated", "unknown")
    for i, p in enumerate(d["points"] + (d.get("log") or [])):
        if not isinstance(p, dict) or not p.get("id") or not p.get("name"):
            bad.append(f"Point {i} needs an id and a name.")
            continue
        if p.get("seconds") is not None and (not number(p["seconds"]) or not p["seconds"]):
            bad.append(f"{p['id']}: seconds must be a number above 0, or null.")
        for k, v in (p.get("ops") or {}).items():
            if not re.fullmatch(r"\w+\.(scalar|vector|matrix)\.\w+", k) or not number(v) or k.split(".")[2] not in ceilings.HOW or k.split(".")[0] not in ceilings.NAMES:
                bad.append(f"{p['id']}: ops takes names such as f32.vector.fma, each with a number. {k} isn't one.")
        if p.get("ops") and p.get("ops_source") not in sources:
            bad.append(f"{p['id']}: ops_source must be one of {', '.join(sources)}.")
        for k, b in (p.get("bytes") or {}).items():
            if not isinstance(b, dict) or b.get("source") not in sources or b["source"] != "unknown" and not (number(b.get("read")) and number(b.get("written"))):
                bad.append(f"{p['id']}: bytes at {k} needs read, written and source ({', '.join(sources)}).")
    if any("start" not in p for p in d.get("log") or []):
        bad.append("Each entry of log needs a start, in seconds.")
    return bad


# ---------------------------------------------------------------- the limits alone, for the rest of the profiler

def floors(doc, point=None) -> dict:
    """The least times the hardware allows for the work of one point (the first when `point` is None). Other parts of the profiler call this: FORMAT.md
    has its shape, and it only ever gains fields. `doc` is what `make` or `find` gives. What can't be counted is in `unknown` with the reason, never as a 0."""
    p = next((p for p in doc["points"] if point in (None, p["id"])), None)
    if not p:
        raise Refused(f"There is no point {point!r}. There are: {', '.join(p['id'] for p in doc['points'])}.")
    chip, r, T = doc["chip"], p["reading"], p.get("seconds")
    unit, out, unknown = p.get("unit") or "s", [], []
    total = sum((p.get("ops") or {}).values())
    for x in r["limits"]:
        kind = "arithmetic" if x["id"] == "arithmetic" else "bandwidth" if x["id"] in (p.get("bytes") or {}) or x["id"].startswith("move") else "whole"
        count = total if kind == "arithmetic" else x.get("bytes")
        least = (x.get("range") or [x["seconds"]])[0]
        out.append({"id": x["id"], "kind": kind, "what": x["what"], "least": x["seconds"], "least_range": x.get("range"), "count": count, "count_source": x["count"], "rate": count / x["seconds"] if count and x["seconds"] and unit == "s" else None,
                    "rate_source": x["ceiling_source"], "ceilings": x["ceiling"], "certain": x["certain"], "possible": not T or least <= T * reading.OVER, "notes": x.get("notes") or []})
        if x["id"] == "arithmetic":
            out[-1]["widest"] = _widest(p, chip, doc["cores"], doc.get("ghz"))
    also, clock = p.get("also") or {}, doc.get("ghz") or next((s.get("ghz") for s in chip["scopes"] if s["id"] == doc["cores"]), None)
    chains, plain = also.get("latency") or {}, also.get("whole")
    fast = str(doc["cores"]).startswith("P")                # the latencies and rates behind both were measured on a performance core
    if also and not fast:
        chains = {"why": "This run was on an efficiency core, and the latencies of its instructions were only measured on a performance core."}
    if clock and unit == "s" and fast:
        for ident, kind, x, count, source in (("latency", "latency", chains, chains.get("turns"), "counted"), ("whole_number", "arithmetic", plain or {}, (plain or {}).get("count"), "counted")):
            if not x.get("cycles"):
                continue
            least = x["cycles"] / clock / 1e9
            top = x["loops"][0] if ident == "latency" else None
            what = (f"waiting for the turn before: {top['chain']:.3g} cycles a turn" + (f" in the loop at line {top['line']}" if top["line"] else "")) if top else "whole-number arithmetic in ordinary registers"
            notes = ["Loads are taken to hit the first cache. A chain of loads from further away takes longer than this."] if top else ["Multiplications and divisions are taken to be as fast as additions, and they are slower."]
            out.append({"id": ident, "kind": kind, "what": what, "least": least, "count": count, "count_source": source, "rate": count / least, "rate_source": ["modelled"], "ceilings": [], "certain": False,
                        "possible": not T or least <= T * reading.OVER, "notes": notes + [f"From {x['from']}."]})
            if ident == "whole_number":
                out[-1]["widest"] = None                    # which of it is work on data that vectors could do isn't told apart
        out.sort(key=lambda x: -x["least"])
    held = [x for x in out if x["possible"]]
    best = max(held, key=lambda x: x["least"], default=None)
    have = {x["id"] for x in out}

    def lack(ident, kind, why, nothing=False, source=None):
        unknown.append({"id": ident, "kind": kind, "why": why, "nothing": nothing, "source": source if nothing else None})
    if "arithmetic" not in have:
        known = p.get("ops_source") in ("counted", "measured") and not p.get("at_least") and not p.get("calls")
        if p.get("ops_source") == "unknown":
            lack("arithmetic", "arithmetic", "How many operations it does isn't known.")
        elif total:
            lack("arithmetic", "arithmetic", "The run has no time, so its limits aren't compared with one." if not T else "The chip's rate for this arithmetic isn't known.")
        elif plain or p.get("whole_number"):
            lack("arithmetic", "arithmetic", "It does whole-number arithmetic in ordinary registers only, and which of that is work on data and which finds addresses and counts turns isn't told apart.")
        else:
            lack("arithmetic", "arithmetic", "It does no arithmetic on data." if known else "No arithmetic was seen, but not all of its work was counted.", known, p["ops_source"])
    for level in [x["id"] for x in chip["levels"]]:
        if level in have:
            continue
        b, said = (p.get("bytes") or {}).get(level), ceilings.level_said(chip, level)
        if not b or b.get("read") is None:
            lack(level, "bandwidth", f"What went through {said} isn't known.")
        elif not b["read"] + (b.get("written") or 0):
            whole = not p.get("at_least") and not p.get("calls") and not b.get("range")
            lack(level, "bandwidth", f"Nothing went through {said}." if whole else f"Nothing was seen to go through {said}, but not all of its work was counted.", whole, b["source"])
        else:
            lack(level, "bandwidth", "The run has no time, so its limits aren't compared with one." if not T else f"The bandwidth of {said} isn't known.")
    if "latency" not in have:
        short = bool(clock and unit == "s" and best and chains.get("most") is not None and chains["most"] / clock / 1e9 < best["least"])
        lack("latency", "latency", "Even if all its work outside its loops waited for the work before it, that would take less than its longest limit." if short else chains.get("why")
             or ("Its loops end too soon to say how long they wait for their own last turn." if "cycles" in chains else "The counts here don't say which work needed the work before it, so no least time from latency is given."), short, "modelled")
    sure = max((x for x in held if x["certain"]), key=lambda x: x["least"], default=None)
    return {"id": doc["id"], "point": p["id"], "name": p["name"], "on": doc["on"], "cores": doc["cores"], "unit": unit, "time": T, "time_source": p.get("time"), "least": best and best["least"], "least_by": best and best["id"],
            "certain_least": sure and sure["least"], "certain_by": sure and sure["id"], "limits": out, "unknown": unknown, "at_least": bool(p.get("at_least")), "notes": doc["notes"]}


def _widest(p, chip, cores, ghz):
    """The least time of the same operations with this chip's widest instructions of each type, or None where a rate isn't known."""
    ghz, seconds = ghz or next((s.get("ghz") for s in chip["scopes"] if s["id"] == cores), None), 0.0
    for key, n in (p.get("ops") or {}).items():
        type_, _, how = key.split(".")
        got = ceilings.pick(chip, cores, type=type_, how=how)
        if not got:
            return None
        seconds += n / max(reading._clocked(c, ghz) for c in got)
    return seconds or None


# ---------------------------------------------------------------- two attempts

def compare(before, after) -> dict:
    """Two documents, point by point: the whole with the whole, and the loops in order when there are as many."""
    a, b = before["points"], after["points"]
    report = before["from"] == after["from"] == "tt"        # operations side by side, with no point for the whole
    if report:
        left, pairs = list(a), []
        for y in b:
            x = next((x for x in left if x["name"] == y["name"]), None)
            if x:
                left.remove(x)
                pairs.append((x, y))
        if not pairs:
            raise Refused("The two reports have no operation of the same name.")
    else:
        pairs = [(a[0], b[0])] + (list(zip(a[1:], b[1:])) if len(a) == len(b) else [])
    out = []
    for x, y in pairs:
        if x.get("unit") != y.get("unit"):
            raise Refused("One of the two is in cycles and the other in seconds, so they can't be compared.")
        got = reading.compare({"point": x, "reading": x["reading"]}, {"point": y, "reading": y["reading"]})
        out.append({"before": x["id"], "after": y["id"], "name": y["name"], **got})
    notes = []
    if before["chip"]["id"] != after["chip"]["id"] or before["on"] != after["on"]:
        notes.append(f"They ran on different hardware: {before['on']}, and {after['on']}.")
    if before.get("n") != after.get("n"):
        notes.append(f"They ran with different sizes: n = {before.get('n')}, and n = {after.get('n')}. A faster time may only mean less work.")
    if len(a) != len(b):
        notes.append("They have different numbers of operations. Those of the same name are compared, in order." if report else "They have different numbers of loops, so only the whole is compared.")
    return {"before": before["id"], "after": after["id"], "titles": [before["title"], after["title"]], "points": out, "notes": notes}


def brief(doc) -> dict:
    """The document for an agent: the readings, without the source, the time axis or the ceilings no point rests on."""
    ceil = {c["id"]: c for c in doc["chip"]["ceilings"]}
    keep_ = ("id", "name", "line", "seconds", "unit", "share", "time", "ops", "ops_source", "bytes", "rate", "intensity", "whole_number", "at_least", "cores")
    return {**{k: doc[k] for k in ("id", "title", "on", "from", "cores", "n", "function", "notes")},
            "points": [{**{k: p[k] for k in keep_ if p.get(k) is not None}, "reading": {**p["reading"], "limits": [{k: x[k] for k in ("id", "what", "share", "certain", "count", "ceiling_source") if k in x} for x in p["reading"]["limits"]]}} for p in doc["points"]],
            "ceilings": [{k: ceil[c].get(k) for k in ("id", "value", "source", "from")} for c in doc["used"] if c in ceil], "stretches_over_time": len(doc["log"])}


# ---------------------------------------------------------------- the page's calls

def state(_):
    return {"examples": [{"id": i, "title": t, "what": w} for i, t, w, _ in EXAMPLES], "kept": kept(), "chips": ceilings.every(), "kinds": KINDS, "here": ceilings.here()}


def api_make(body):
    """{example}, {id} of a kept one, {chip} for its ceilings alone, or what `make` takes; {data, name} is a file sent from the browser."""
    if body.get("example"):
        got = next((e for e in EXAMPLES if e[0] == body["example"]), None)
        if not got:
            raise Refused(f"There is no such example. There are: {', '.join(e[0] for e in EXAMPLES)}.")
        return make({**got[3], "title": got[1]})
    if body.get("id"):
        return find(str(body["id"]))
    if body.get("data") is not None:
        name = Path(str(body.get("name") or "file")).name
        try:
            data = base64.b64decode(body["data"], validate=True)
        except (TypeError, binascii.Error):
            raise Refused("The file didn't arrive whole. Open it again.") from None
        with tempfile.TemporaryDirectory(prefix="roofline-") as d:
            path = Path(d) / name
            path.write_bytes(data)
            return make({"file": str(path), **{k: body.get(k) for k in ("function", "chip", "n", "flags", "cores")}})
    return make({k: body.get(k) for k in ("file", "launch", "answer", "function", "chip", "n", "flags", "compiler", "cores")})


def api_compare(body):
    return compare(find(str(body.get("before"))), find(str(body.get("after"))))


def api_chip(body):
    return ceilings.load(str(body.get("chip") or ""))


API = {"state": state, "make": api_make, "compare": api_compare, "chip": api_chip}
