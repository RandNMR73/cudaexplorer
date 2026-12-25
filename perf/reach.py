"""How close a version is to the least time the hardware allows, and what a goal that ends short of it must say.

The limit is the longest of three least times: for arithmetic, for bandwidth, and for latency, which is work that waits for work before it.
Each is a count over a rate, and both say where they come from. There are two limits, and they are never mixed:

    now     for the work the program does as it is. It falls when a change removes work, so a percentage of it can fall after a real gain
    task    for the least work that any program for the task needs. Only somebody who can count that knows it, so it is stated or unknown

A percentage is shown only when all three parts are known. A part that isn't is named, with the reason. Nothing here is guessed, and a limit
longer than the run itself is called wrong. What the counts come from is roofline/ where that can count, the answer's own limit, and `state`.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import cli
from cli import Refused

ROOT = Path(__file__).resolve().parents[1]
NEAR = 1.1                      # this close to the least possible is at the limit
OVER = 0.9                      # a limit this far above the cost is wrong and not noise
LESS = 0.98                     # a limit that fell below this part of the old one fell because there is less work
COUNTING = 180                  # seconds the counting may take
PARTS = {"arithmetic": "arithmetic", "bandwidth": "bandwidth", "latency": "latency, work that waits for work before it"}
SOURCES = ("counted", "measured", "documented", "modelled")
KINDS = {"algorithm": "another algorithm, or less work", "layout": "another data layout: less to move, or nearer", "vectors": "vector instructions, or wider ones",
         "threads": "more threads or cores", "compiler": "the compiler: its flags, or what keeps it from doing better", "other": "something else"}
MUST = [k for k in KINDS if k != "other"]       # each was tried, or there is a reason why not, when a goal ends short of the limit
SECONDS = {"s": 1.0, "ms": 1e3, "us": 1e6, "ns": 1e9}
ASK = """import json, sys
sys.path.insert(0, sys.argv[1])
import roofline_api as r
try:
    doc = r.make(json.loads(sys.argv[2]))
    got = {**r.floors(doc), "ghz": doc.get("ghz")}
except r.Refused as err:
    got = {"refused": str(err)}
print("\\n" + json.dumps(got))"""


# --- the work it does now ---

def now(kept) -> dict:
    """The limits of the version a saved answer is about: {"parts", "unknown"}. It may count, and never raises for what can't be counted."""
    rec, parts, why = kept["record"], [], {}
    own = rec["limit"]
    if own:
        parts.append({"id": "whole", "what": own["reason"], "least": own["value"], "unit": own["unit"], "count": None, "rate": None, "source": own["source"], "by": "the answer", "covers": own.get("covers") or []})
    got = counted(kept)
    m, zero, slow = rec["metric"]["unit"], {}, []

    def add(x, least, unit, note=""):
        n = x.get("count")
        parts.append({"id": x["kind"], "what": x["what"] + note, "least": least, "unit": unit, "by": "the counts", "source": x["count_source"],
                      "count": n and {"value": n, "unit": {"arithmetic": "operations", "bandwidth": "bytes"}.get(x["kind"], "steps"), "source": x["count_source"]},
                      "rate": n and least and {"value": n / least, "unit": unit, "source": " and ".join(x["rate_source"]), "from": ", ".join(x.get("ceilings") or [])}})
    for x in got.get("limits", []):
        i, least, unit = x["kind"], x["least"] if x["kind"] != "arithmetic" else x.get("widest") or x["least"], got["unit"]
        if i not in PARTS:
            continue
        if unit == "s" and m == "cycles" and got.get("ghz"):
            least, unit = least * got["ghz"] * 1e9, "cycles"
        if not x["possible"]:
            why[i] = f"The counts give {cli.num(least)} {unit} for {x['what']}, longer than the run itself, so a count or a rate is wrong."
            continue
        if i == "arithmetic" and not x.get("widest"):
            slow.append((x, least, unit))
        else:
            add(x, least, unit, ", in the widest instructions" if i == "arithmetic" else "")
    for x, least, unit in slow:             # at the rate of the instructions it has, a loop without vectors would look finished. It is safe when even so another limit is longer
        if least <= max((p["least"] for p in parts if p["unit"] == unit), default=0):
            add(x, least, unit, ", in the instructions as they are")
        else:
            why["arithmetic"] = f"In the instructions as they are, {x['what']} takes at least {cli.num(least)} {unit}. What the widest instructions would take isn't known."
    for x in got.get("unknown", []):
        if x.get("nothing"):
            zero[x["kind"]] = x.get("source") or "counted"
        else:
            why.setdefault(x["kind"], x["why"])     # one level of memory that isn't known is enough: it may be the one that holds
    have = {p["id"] for p in parts} | set(zero)
    parts += [{"id": i, "what": next(x["why"] for x in got["unknown"] if x["kind"] == i and x.get("nothing")), "least": 0.0, "unit": m, "by": "the counts", "source": zero[i],
               "count": {"value": 0, "unit": "", "source": zero[i]}, "rate": None} for i in PARTS if i in zero and i not in why and i not in {p["id"] for p in parts}]
    covered = set((own or {}).get("covers") or [])
    return {"parts": parts, "unknown": [{"id": i, "why": why.get(i) or got.get("refused") or "Nobody counted it."} for i in PARTS if i not in covered and (i in why or i not in have)]}


def counted(kept) -> dict:
    """What roofline/ counts for a saved answer, or {"refused": why}. In a process of its own: it has modules of the same names."""
    home = ROOT / "roofline"
    if not kept.get("id") or not (home / "roofline_api.py").is_file():
        return {"refused": "Nothing here can count this work."}
    ask = {"answer": kept["id"], "n": (kept["record"]["workload"]["inputs"] or {}).get("n"), "flags": kept["request"].get("flags")}
    try:
        got = subprocess.run([sys.executable, "-c", ASK, str(home), json.dumps(ask)], capture_output=True, text=True, timeout=COUNTING, stdin=subprocess.DEVNULL)
        return json.loads(got.stdout.strip().rpartition("\n")[2])
    except subprocess.TimeoutExpired:
        return {"refused": f"Counting its work took over {COUNTING} seconds."}
    except (OSError, ValueError):
        return {"refused": "Counting its work failed: " + ((got.stderr.strip().splitlines() or ["it said nothing"])[-1][:200] if "got" in locals() else "it couldn't be started")}


# --- what somebody counted ---

def state(of, part, count, unit, rate, count_from, rate_from, count_source, rate_source) -> dict:
    """One part of a limit in somebody's own numbers. Stated limits are shown as that, and never end a goal by themselves."""
    if of not in ("now", "task") or part not in PARTS:
        raise Refused(f"Say which limit, now or task, and which part: {', '.join(PARTS)}.")
    if not (count_from or "").strip():
        raise Refused("Say where the count comes from: the lines of the code or the size of the data that give it.")
    if not (isinstance(count, (int, float)) and math.isfinite(count) and count >= 0):
        raise Refused("The count must be a number, 0 or more.")
    if count and not (isinstance(rate, (int, float)) and math.isfinite(rate) and rate > 0 and (rate_from or "").strip() and unit):
        raise Refused("A count needs its unit, and the rate this hardware does it at, in the same unit a second, with where that rate comes from. Never work the rate out from the program's own time.")
    bad = [s for s in (count_source, rate_source if count else "measured") if s not in SOURCES]
    if bad:
        raise Refused(f"Say of the count and of the rate what kind of number each is: {', '.join(SOURCES)}.")
    return {"id": part, "what": count_from.strip(), "least": count / rate if count else 0.0, "unit": "s", "by": "stated", "source": count_source,
            "count": {"value": count, "unit": unit or "", "source": count_source}, "rate": {"value": rate, "unit": "s", "source": rate_source, "from": rate_from.strip()} if count else None}


def of_version(goal, v) -> dict:
    """The limits of one version for the work it does: what was counted, and what somebody stated for this version where nothing was."""
    got = v.get("limit") or {"parts": [], "unknown": [{"id": i, "why": "It wasn't counted when this version ran."} for i in PARTS]}
    said = [p for p in (goal.get("stated") or {}).get("now", {}).get(str(v["n"]), {}).values() if p["id"] in {u["id"] for u in got["unknown"]}]
    return {"parts": got["parts"] + said, "unknown": [u for u in got["unknown"] if u["id"] not in {p["id"] for p in said}]}


def of_task(goal) -> dict:
    said = list((goal.get("stated") or {}).get("task", {}).values())
    return {"parts": said, "unknown": [{"id": i, "why": "Nobody counted what the task needs at least."} for i in PARTS if i not in {p["id"] for p in said}]}


# --- how close ---

def convert(part, unit) -> float | None:
    """A part's least time in the unit of the cost, or None."""
    if part["unit"] == unit or not part["least"]:
        return part["least"]
    return part["least"] / SECONDS[part["unit"]] * SECONDS[unit] if part["unit"] in SECONDS and unit in SECONDS else None


def reached(limit, metric) -> dict:
    """How close a cost is to a limit: `least` and the part that sets it, `times` that the cost is, and `percent`, which is None while a part isn't known."""
    parts, unknown, cost = [], list(limit["unknown"]), metric["value"]
    for p in limit["parts"]:
        least = convert(p, metric["unit"])
        why = f"It is counted in {p['unit']} and the cost in {metric['unit']}." if least is None else f"{cli.num(least)} {metric['unit']} is longer than the run itself, so a count or a rate is wrong." if cost < OVER * least else None
        if why:
            unknown += [{"id": i, "why": why} for i in ([p["id"]] if p["id"] in PARTS else p.get("covers") or ["whole"])]
        else:
            parts.append({**p, "least": least, "unit": metric["unit"]})
    top = max(parts, key=lambda p: p["least"], default=None)
    top = top if top and top["least"] > 0 else None
    return {"least": top and top["least"], "unit": metric["unit"], "by": top and top["id"], "stated": any(p["by"] == "stated" for p in parts), "times": cost / top["least"] if top else None,
            "percent": min(1.0, top["least"] / cost) if top and cost and not unknown else None, "cost": cost, "parts": sorted(parts, key=lambda p: -p["least"]), "unknown": unknown}


def look(goal, best, metric=None) -> dict:
    """Both limits for the best version, and the first version's own when a change removed work."""
    first, m = goal["baseline"], metric or best["metric"]
    a, b = reached(of_version(goal, first), first["metric"]), reached(of_version(goal, best), m)
    same = {p["id"] for p in a["parts"]} == {p["id"] for p in b["parts"]} and a["unit"] == b["unit"]
    return {"now": b, "task": reached(of_task(goal), m), "before": a if best["n"] and same and a["least"] and (b["least"] or 0) < LESS * a["least"] else None}


def at_limit(r) -> bool:
    """Whether nothing but less work can help. A chain of waiting work can often be broken, and what somebody stated wasn't checked, so neither is enough by itself."""
    x = r["now"]
    return bool(x["times"]) and x["times"] <= NEAR and x["by"] != "latency" and next(p for p in x["parts"] if p["id"] == x["by"])["by"] != "stated"


# --- the end of a goal ---

def tried(goal) -> list[str]:
    """The kinds of change that were tried and worked, whether or not they gained. A broken one says nothing of the idea."""
    got = {a.get("kind") for a in goal["attempts"] if a["verdict"] != "wrong"}
    return [k for k in KINDS if k in got]


def untried(goal) -> list[str]:
    return [k for k in MUST if k not in tried(goal)]


def explain(goal, held_by, evidence, not_tried) -> tuple[dict, list[str]]:
    """The explanation of a gap, and what is missing from it, in words."""
    missing, not_tried = [], {k: str(w).strip() for k, w in (not_tried or {}).items()}
    if not (held_by or "").strip():
        missing.append("what holds it now")
    for e in evidence or ():
        if str(e).isdigit() and int(e) <= len(goal["attempts"]):
            continue
        try:
            if len(str(e)) < 6:                 # a part of an id finds an answer, and a wrong number would find one by chance
                raise Refused("too short")
            cli.find(str(e))
        except Refused:
            raise Refused(f"There is no attempt and no saved answer {e!r}. Evidence is an attempt's number, or a saved answer's id.") from None
    if not evidence:
        missing.append("the evidence for that: an attempt's number or a saved answer's id")
    wrong = [k for k in not_tried if k not in MUST]
    if wrong:
        raise Refused(f"There is no kind of change {wrong[0]}. There are: {', '.join(MUST)}.")
    left = [k for k in untried(goal) if not not_tried.get(k)]
    if left:
        missing.append("why these were not tried: " + "; ".join(f"{k} ({KINDS[k]})" for k in left))
    return {"held_by": (held_by or "").strip(), "evidence": [str(e) for e in evidence or ()], "tried": [{"n": a["n"], "kind": a.get("kind"), "note": a["note"], "verdict": a["verdict"], "ratio": a["ratio"] and a["ratio"]["value"]} for a in goal["attempts"]],
            "not_tried": {k: w for k, w in not_tried.items() if k in untried(goal) and w}}, missing


# --- text ---

def pct(x) -> str:
    return f"{x:.0%}" if x >= 0.095 else f"{x:.1%}"


def short(x) -> str:
    return pct(x["percent"]) if x["percent"] is not None else "not known"


WORDS = {"now": "the limit for the work it does now", "task": "the limit for the least work the task needs"}


def line(x, which) -> str:
    """One limit in a sentence or two."""
    if x["percent"] is not None:
        return f"At {pct(x['percent'])} of {WORDS[which]}: {cli.num(x['cost'])} {x['unit']}, and the least is {cli.num(x['least'])} {x['unit']}, set by {x['by']}" + (" (stated, not checked)." if x["stated"] else ".")
    names = dict.fromkeys(u["id"] for u in x["unknown"])
    return f"How close it is to {WORDS[which]} isn't known, because this isn't: {', '.join(names)}." + (f" By what is known it takes at least {cli.num(x['least'])} {x['unit']}." if x["least"] else "")


def why(p) -> str:
    """The arithmetic of one part."""
    name = PARTS.get(p["id"], "the whole run")
    if not p["count"]:
        return f"{name}: at least {cli.num(p['least'])} {p['unit']} ({p['source']}): {p['what']}"
    if not p["rate"]:
        return f"{name}: nothing to do ({p['source']}): {p['what']}"
    c, r = p["count"], p["rate"]
    return (f"{name}: {cli.num(c['value'])} {c['unit']} ({c['source']}) at {cli.num(r['value'])} a {'second' if r['unit'] == 's' else r['unit'].rstrip('s')} ({r['source']}{': ' + r['from'] if r['from'] else ''}) is {cli.num(p['least'])} {p['unit']}. {p['what']}"
            + (" (stated)" if p["by"] == "stated" else ""))


def fell(r) -> str | None:
    """Why a percentage may be smaller after a gain."""
    a, b = r["before"], r["now"]
    if not a:
        return None
    return (f"The limit itself fell, because there is less work now or less of it waits for the rest: from {cli.num(a['least'])} {a['unit']}, set by {a['by']}, to {cli.num(b['least'] or 0)} {b['unit']}."
            + (f" It was at {pct(a['percent'])} of the old limit and is at {pct(b['percent'])} of the new one. A smaller percentage of a smaller limit is no step back." if a["percent"] is not None and b["percent"] is not None else ""))


def text(r, bold=lambda s: s) -> list[str]:
    out = [bold("How close to the limit")]
    for which in ("now", "task"):
        x = r[which]
        out += cli.wrap(line(x, which), "  ")
        if which == "task" and not x["parts"]:
            continue
        out += [y for p in x["parts"] for y in cli.wrap(why(p), "    - ", "      ")]
        out += [y for u in x["unknown"] for y in cli.wrap(f"{PARTS.get(u['id'], 'the whole run')}: not known. {u['why']}", "    - ", "      ")]
    return out + (cli.wrap(fell(r), "  ") if fell(r) else [])
