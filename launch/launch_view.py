"""One launch of a CUDA kernel, looked at in seven ways: what each view found, and for every number where it comes from.

The views themselves are gpu/look.py's and gpu/units.py's. This file adds a sentence to each, a source to each of its numbers, and what all of them say of one instruction.
"""
from __future__ import annotations

import importlib.util
import json
import shlex
import sys
import zlib
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIEWS = ("warps", "lanes", "memory", "caches", "registers", "units", "slots")
TITLES = {"warps": "Warps", "lanes": "Lanes", "memory": "Memory", "caches": "Caches", "registers": "Registers", "units": "Units", "slots": "Slots"}
MOST = 300_000_000             # bytes of a recording
ASKS = {"warps": "When did each warp run, and what did it wait for?", "lanes": "How many of the 32 lanes did useful work?", "memory": "Which addresses did each load and store touch?",
        "caches": "Which cache would answer each load?", "registers": "How many warps fit on an SM?", "units": "Which unit runs each instruction, and whose result does it wait for?",
        "slots": "Where do the schedulers' cycles go?"}
KINDS = {"measured": "Measured on the {gpu}", "read": "Read from the compiled code", "modelled": "Modelled", "elsewhere": "Measured on another card, a Blackwell", "unknown": "Not known", "made up": "Made up, for a test"}
COMPARED = ("Compared with a timed launch once, for one kernel that is busy most of the time: an L4 used 84% of the slots, and the model says 83% to 87%, by where loads are answered. "
            "What it blames lost slots on has never been checked.")
WHY = {"count": "the compiler's own stall counts", "result": "results that weren't there yet", "sync": "warps waiting at a barrier", "empty": "schedulers with no warp left"}


class Refused(Exception):
    """Something the person or agent can act on. The text says how."""


class Launch(dict):
    """A recording, and the views already made of it: a click on an instruction asks for six."""
    def __init__(self, *a):
        super().__init__(*a)
        self.made_views = {}


def look():
    """gpu/look.py, by its file: other folders have modules with such names too."""
    if "launch_look" not in sys.modules:
        spec = importlib.util.spec_from_file_location("launch_look", ROOT / "gpu/look.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sys.modules["launch_look"] = mod
    return sys.modules["launch_look"]


# view: {number: (where it comes from, how)}. A dot goes into a table's rows. The page shows these beside the columns.
NUMBERS = {
    "warps": {
        "sms.alive": ("measured", "warps alive in each slice of the launch, from the time every warp noted at its start and its end"),
        "sms.warps": ("measured", "the warps that noted a time on this SM"),
        "sms.last": ("measured", "cycles from the first warp's start; SMs' clocks agree to about a microsecond"),
        "close.warps.start, end": ("measured", "each warp's own clock reads"),
        "close.warps.waits": ("measured", "clock reads before and after an instruction that had to wait. In a loop, the last pass only"),
        "waited_for.share": ("measured", "the timed waits over the time those warps were alive, on the SMs looked at closely"),
        "waited_for.sass": ("read", "which instruction's result it was, from the scheduling in the machine code"),
        "why an SM started late": ("unknown", "the times say when, not why")},
    "lanes": {
        "on": ("measured", "from the traced warps only"),
        "instructions.on, least, most, runs": ("measured", "the lanes that were on each time a traced warp ran it"),
        "lines.off, part_of_all_lost": ("measured", "added up from the instructions of that line"),
        "blocks that were not traced": ("unknown", "one block in the middle was")},
    "memory": {
        "instructions.pattern, next": ("measured", "from the addresses each lane asked for"),
        "instructions.lines, sectors": ("measured", "counted from those addresses"),
        "instructions.sectors_needed, used": ("measured", "worked out from those addresses: the fewest sectors that could hold the bytes"),
        "places.shared, written_and_shared": ("measured", "among the traced warps only"),
        "cache hits": ("unknown", "they need hardware counters, which Modal's cards don't give. The caches view models them")},
    "caches": {
        "requests": ("measured", "from the addresses the traced warps asked for"),
        "levels.hits, misses, reasons": ("modelled", "those addresses played through the L4's measured cache sizes, on empty caches"),
        "levels.fetched, used": ("modelled", "bytes moved in that model"),
        "what the card's caches did": ("unknown", "no hardware counter was read")},
    "registers": {
        "used": ("read", "from the build"),
        "live_peak": ("read", "from the build"),
        "warps_fit, warps_in_whole_blocks, table": ("modelled", "from the size of the register file. It agreed with the L4 in three launches: 48, 48 and 8 warps"),
        "most_alive_seen": ("measured", "on the SMs looked at closely")},
    "units": {
        "rows.can": ("read", "the instruction's unit. Whether that was timed on this card is said for each"),
        "rows.busy": ("measured", "how long the unit is taken for one warp. Where it wasn't timed on this card, the row says so"),
        "rows.control": ("read", "the stall count and barriers the compiler wrote"),
        "rows.waits": ("read", "worked out from those barriers"),
        "how long a wait took": ("unknown", "that isn't in the code. The warps view has the waits that were timed")},
    "slots": {
        "slots, cycles": ("modelled", "warps played through the four schedulers, a cycle at a time. Compared with one timed launch"),
        "worst.slots": ("modelled", "the same. What lost slots are blamed on was never checked"),
        "units.share": ("modelled", "the same"),
        "how far this is from the card": ("unknown", "it was 3 points or less for the one kernel compared")}}
CHECKED = {
    "caches": "Checked in part: the same as timed loads while the data fits L1. Just past that it misses everything, where the card misses about a third.",
    "registers": "Checked: warps seen alive at once in three launches were 48, 48 and 8, as modelled.",
    "slots": COMPARED}


CARD = "L4"             # cache sizes, warps an SM and the scheduler are this card's: another card's launch would be explained with the wrong numbers
ME = "python3 " + shlex.quote(str(ROOT / "explorer.py"))
MAKE = f"Such a file comes from this command, which costs 2 to 4 cents and asks first: {ME} launch take KERNEL.cu -o FILE"


def sound(run, name="This file") -> dict:
    """The run, if it is one that `take` saved."""
    if not isinstance(run, dict) or run.get("look") != 1:
        raise Refused(f"{name} is not a recorded launch. {MAKE}")
    rows = run.get("rows")
    if not isinstance(rows, dict) or not all(str(k).isdigit() and isinstance(v, list) and len(v) == 2 and isinstance(v[1], str) for k, v in rows.items()):
        raise Refused(f"{name} has no listing of the kernel, so it isn't whole.")
    base = {"gpu": "L4", "file": "kernel.cu", "function": "kernel", "digest": None, "blocks": 0, "warps_a_block": 1, "inputs": {}, "made_up": [], "notes": [], "time": None, "trace": None,
            "registers": {}, "control": {}, "source": None, "made": False}
    run = Launch({**base, **run})
    run["registers"] = {"used": None, "live_peak": None, "shared_bytes": 0, **(run["registers"] or {})}
    if run["gpu"] != CARD:
        raise Refused(f"{name} is from a card this can't read: {str(run['gpu'])[:40]}. These views are worked out for the {CARD} only.")
    return run


def share(x) -> str:
    return "under 1%" if 0 < x < 0.005 else "over 99%" if 0.995 < x < 1 else f"{int(100 * x + 0.5 + 1e-9)}%"        # halves go up, as on the page


def at(line, sass="") -> str:
    op = sass.split(None, 1)
    op = (op[1] if op and op[0].startswith("@") and len(op) > 1 else sass).split(None, 1)
    return (f"line {line}" if line else "no source line") + (f" ({op[0].rstrip(';')})" if op else "")


def waited(v) -> list:
    """What the closely watched warps waited for, by the instruction whose result it was."""
    lives = sum(w["end"] - w["start"] for c in v["close"] for w in c["warps"]) or 1
    cost, times, about = Counter(), Counter(), {}
    for c in v["close"]:
        for w in c["warps"]:
            for x in w["waits"]:
                cost[x["for"]] += x["to"] - x["from"]
                times[x["for"]] += 1
                about[x["for"]] = (x["line"], x["text"], x["kind"])
    return [{"row": r, "line": about[r][0], "sass": about[r][1], "kind": about[r][2], "share": round(n / lives, 5), "cycles": n / times[r], "times": times[r]} for r, n in cost.most_common()]


def head_warps(run, v):
    last = sorted(s["last"] for s in v["sms"])
    middle, end = last[len(last) // 2] if last else 0, last[-1] if last else 0
    late = (end - middle) / end if end else 0
    said = f"The last SM finished {share(late)} after the middle one." if late >= 0.02 else "All SMs finished at about the same time." if len(last) > 1 else ""
    top = v["waited_for"][:1]
    if top:
        return f"Warps spent {share(top[0]['share'])} of their time waiting for {at(top[0]['line'], top[0]['sass'])}. {said}".strip()
    return ("No wait was timed. " + said).strip()


def head_lanes(run, v):
    if v["on"] is None:
        return "No instruction was counted."
    part = " in the part that was traced" if any(w["lost"] for w in run["trace"]) else ""
    if v["on"] > 0.97:
        return f"{share(v['on'])} of the lanes were on{part}, so branches cost little."
    top = v["lines"][0]
    return f"Only {share(v['on'])} of the lanes were on{part}. {share(top['part_of_all_lost'])} of what was lost is on {at(top['line'])}."


def head_memory(run, v):
    rows = v["instructions"]
    if not rows:
        return "The traced warps touched no memory."
    moved = [r for r in rows if r["used"] is not None]
    if not moved:
        return "The traced warps touched only shared memory, which isn't a cache, so no lines or sectors moved."
    worst = max(moved, key=lambda r: (r["sectors"] - r["sectors_needed"]) * r["runs"])
    fought = sum(p["written_and_shared"] for p in v["places"])
    tail = f" {fought:,} cache lines are written by one traced warp and touched by another." if fought else ""
    if worst["used"] > 0.9:
        return f"Every load and store{' outside shared memory' if len(moved) < len(rows) else ''} used nearly all it touched." + tail
    return f"{at(worst['line'], worst['text'])[:1].upper()}{at(worst['line'], worst['text'])[1:]} moves {worst['sectors'] / worst['sectors_needed']:.3g} times the memory it needs: its lanes' addresses are {worst['pattern']}." + tail


def head_caches(run, v):
    first = next((x for x in v["levels"] if x["id"] == "l1"), None)
    if not first:
        return "Modelled: only atomics were asked for, and L2 does those."
    why = max(first["reasons"].items(), key=lambda kv: kv[1])
    words = {"first": "nothing had asked for that line before", "taken": "another unit took the line", "pushed": "the level below pushed it out", "conflict": "its set was full", "capacity": "the cache was full"}
    return f"Modelled: L1 answers {share(first['hits'] / (first['accesses'] or 1))} of {first['accesses']:,} requests." + (f" Most misses: {words.get(why[0], why[0])}." if why[1] else "")


def head_registers(run, v):
    most, now = v["table"][0]["warps"], v["warps_in_whole_blocks"]
    whole = most // run["warps_a_block"] * run["warps_a_block"]
    if now >= whole:
        return f"Modelled: {v['used']} registers leave room for all {now} warps an SM can hold, so registers don't limit this kernel."
    better = [t for t in v["table"] if t["warps"] // run["warps_a_block"] * run["warps_a_block"] > now]
    goal = better[-1]
    return (f"Modelled: {v['used']} registers leave room for {now} warps in whole blocks, of {whole}. At {goal['registers']} registers or fewer, "
            f"{goal['warps'] // run['warps_a_block'] * run['warps_a_block']} would fit.")


def head_units(run, v):
    n = len(v["rows"])
    unit, many = next(iter(v["units"].items()), ("none", 0))
    said = f"{many:,} of {n:,} instructions use {unit}." if n else "The listing is empty."
    if not v["scheduling"]:
        return said + " This recording has no scheduling, so whose result each one waits for isn't known."
    return said + f" {sum(bool(r['waits']) for r in v['rows']):,} wait for another's result."


def head_slots(run, v):
    s = v["slots"]
    lost = [(k, n) for k, n in s.items() if k not in ("all", "used")]
    top = max(lost, key=lambda kv: kv[1], default=None)
    return f"Modelled: {share(s['used'] / (s['all'] or 1))} of the schedulers' slots are used." + (
        f" The largest loss, {share(top[1] / s['all'])}, is {WHY.get(top[0]) or 'the ' + top[0][5:] + ' unit being busy'}." if top and top[1] else "")


HEADS = {"warps": head_warps, "lanes": head_lanes, "memory": head_memory, "caches": head_caches, "registers": head_registers, "units": head_units, "slots": head_slots}


def kind_of(run, kind) -> str:
    return "made up" if run["made"] and kind == "measured" else kind


def numbers(run, name) -> list:
    return [{"number": n, "kind": kind_of(run, k), "how": how} for n, (k, how) in NUMBERS[name].items()]


def view(run, name, sm=None, warps=None, answered="l1") -> dict:
    key = (str(name), str(sm), str(warps), str(answered))
    if key not in run.made_views:
        run.made_views[key] = viewed(run, name, sm, warps, answered)
    return run.made_views[key]


def viewed(run, name, sm, warps, answered) -> dict:
    """One view with its sentence and its numbers' sources; or, when the recording lacks what it needs, `missing` with the reason."""
    if name not in VIEWS:
        raise Refused(f"There is no view {str(name)[:40]}. There are: {', '.join(VIEWS)}.")
    mod = look()
    if answered not in mod.units.ANSWERS:
        raise Refused(f"Loads can be answered by {', '.join(mod.units.ANSWERS)}.")
    for x in (sm, warps):
        if x is not None and type(x) is not int:
            raise Refused("An SM and a count of warps are whole numbers.")
    about = {"view": name, "title": TITLES[name], "asks": ASKS[name]}
    try:
        make = mod.VIEWS[name][0]
        got = make(run, sm) if name == "warps" else make(run, warps, answered) if name == "slots" else make(run)
        if name == "warps":
            got["waited_for"] = waited(got)
        if name == "units":
            for r in got["rows"]:
                r["can_from"] = "unknown" if not r["can"] else "measured" if r["sure"] else "elsewhere"
                r["busy_kind"] = {"measured": "measured", "assumed": "elsewhere"}.get(r["busy_from"], "unknown")
        head = HEADS[name](run, got)
    except ValueError as err:                       # the recording lacks something, or was asked for more than it has
        why = str(err)
        if name == "slots" and not run["control"]:
            why = "This recording has no scheduling in it, so the schedulers can't be played. Recordings taken from now on save it."
        return {**about, "source": "unknown", "headline": "Not known for this launch.", "missing": why[:1].upper() + why[1:], "checked": CHECKED.get(name), "numbers": [], "notes": []}
    except (KeyError, TypeError, IndexError, AttributeError, ZeroDivisionError) as err:
        raise Refused(f"The {name} view can't read this recording: it isn't whole ({type(err).__name__}: {err}).") from None
    source = got.pop("source")
    return {**about, "source": kind_of(run, "read" if source.startswith("read") else source), "headline": head, "missing": None, "checked": CHECKED.get(name), "numbers": numbers(run, name), **got}


def about(run) -> dict:
    return {k: run[k] for k in ("gpu", "file", "function", "digest", "blocks", "warps_a_block", "inputs", "made_up", "notes", "made")}


def glance(run) -> list:
    """What each view found, in a sentence."""
    out = []
    for name in VIEWS:
        v = view(run, name)
        out.append({k: v[k] for k in ("view", "title", "asks", "source", "headline", "missing", "checked")})
    return out


def instruction(run, row) -> dict:
    """What every view says of one instruction: [{view, name, value, kind, how}]."""
    if type(row) is not int or str(row) not in run["rows"]:
        raise Refused(f"There is no instruction #{str(row)[:20]} in this listing. It has {len(run['rows']):,}, from #0.")
    line, sass = run["rows"][str(row)]
    facts = []

    def say(where, name, value, kind, how=""):
        facts.append({"view": where, "name": name, "value": value, "kind": kind_of(run, kind), "how": how})
    v = view(run, "warps")
    for x in v.get("waited_for", []):
        if x["row"] == row:
            say("warps", "Warps waited for it", f"{share(x['share'])} of their time, {x['cycles']:,.0f} cycles each time", "measured", "on the SMs looked at closely")
    v = view(run, "lanes")
    for x in v.get("instructions", []):
        if x["row"] == row:
            say("lanes", "Lanes on", f"{x['on']:.3g} of 32 ({x['least']} to {x['most']}), {x['runs']:,} times", "measured", "in the traced warps")
    v = view(run, "memory")
    for x in v.get("instructions", []):
        if x["row"] == row:
            say("memory", "Addresses", f"{x['bytes']} bytes a lane, {x['pattern']}", "measured", "in the traced warps")
            if x["used"] is not None:
                say("memory", "Memory it needed", f"{share(x['used'])} of the {x['sectors']:.3g} sectors it touched", "measured", "sectors are 32 bytes")
    v = view(run, "caches")
    for lv in v.get("levels", []):
        for x in lv["instructions"]:
            if x["row"] == row and lv["kind"] == "cache":
                say("caches", f"{lv['id'].upper()} answers", f"{x['hits']:,} of {x['accesses']:,}", "modelled", "on empty caches")
    waits = []
    for x in view(run, "units").get("rows", []):
        if x["row"] == row:
            say("units", "Unit", " or ".join(x["can"]) or "none", x["can_from"])
            say("units", "Takes the unit", f"{x['busy']:g} cycles a warp" if x["busy"] else "not known", x["busy_kind"])
            if x["control"]:
                say("units", "Compiler's stall count", f"{x['control']['stall']}", "read")
            waits = [{"row": o["row"], "sass": o["sass"], "until": o["until"], "from_the_turn_before": o["from_the_turn_before"]} for w in x["waits"] for o in w["on"]]
    v = view(run, "slots")
    if not v["missing"]:
        n = sum(x["slots"] for x in v["worst"] if x["row"] == row)
        if n:
            say("slots", "Slots lost at it", share(n / v["slots"]["all"]), "modelled", "what lost slots are blamed on was never checked")
    return {"row": row, "line": line, "sass": sass, "facts": facts, "waits_for": waits}


def lines(run) -> list:
    """The listing, in order: [row, source line, sass]."""
    return [[int(k), *run["rows"][k]] for k in sorted(run["rows"], key=int)]


ORDER = {("lanes", "instructions"): lambda r: r["on"], ("caches", "instructions"): lambda r: -r["misses"], ("memory", "instructions"): lambda r: 2 if r["used"] is None else r["used"]}


def brief(v, most=40) -> dict:
    """The same with long lists cut to what matters most, and how many rows were left out. A launch has thousands of warps."""
    left = {}

    def cut(key, rows, where, most=most):
        if len(rows) > most:
            left[where] = len(rows) - most
        return sorted(rows, key=ORDER[v["view"], key])[:most] if (v["view"], key) in ORDER else rows[:most]
    out = dict(v)
    for k, x in v.items():
        if isinstance(x, list) and k not in ("numbers", "notes", "sms"):
            out[k] = cut(k, x, k)
    if v["view"] == "warps" and not v["missing"]:
        out["sms"] = [{k: x for k, x in s.items() if k != "alive"} for s in v["sms"]]
        left["sms.alive"] = sum(len(s["alive"]) for s in v["sms"])
        out["close"] = [{**c, "warps": cut("warps", c["warps"], f"SM {c['sm']} warps", 8)} for c in v["close"]]
    if v["view"] == "caches" and not v["missing"]:
        out["levels"] = [{**x, "instructions": cut("instructions", x["instructions"], f"{x['id']} instructions")} for x in v["levels"]]
    return {**out, "left_out_of_this_answer": left}


def load(data, name="This file") -> dict:
    """A recording from bytes, packed or not."""
    try:
        if data[:2] == b"\x1f\x8b":
            opener = zlib.decompressobj(31)
            data = opener.decompress(data, MOST)
            if opener.unconsumed_tail:
                raise Refused(f"{name} is larger than any recorded launch.")
        return sound(json.loads(data.decode("utf-8")), name)
    except (zlib.error, UnicodeDecodeError, ValueError, RecursionError):
        raise Refused(f"{name} can't be read as a recorded launch. {MAKE}") from None

