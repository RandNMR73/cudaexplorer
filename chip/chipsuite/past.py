"""Every finished run of a stage, numbered, with the source it ran on: so that a change can be held against the run before it. The newest result has everything (stages.kept);
an earlier one keeps its numbers, messages, options and files, but not its tables or outputs."""
from __future__ import annotations

import difflib
import gzip
import json
import os
import re
from collections import Counter

from . import Refused

KEEP = 30                                                               # runs of one stage of one design
MOST_MESSAGES, MOST_TEXT = 400, 4_000_000
SETUP = ("period_ns", "period", "process", "corner")                    # what a stage aimed at. Where its data or an option says one, two runs must agree on it to be compared
FIELDS = ("run", "stage", "title", "status", "answer", "note", "options", "numbers", "when", "seconds", "digest", "made_with", "caveats")
UNIT = re.compile(r"([pnµumkMG]?)(W|J|s|Hz|V|A|F|m)([²³]?)")
SCALE = {"p": 1e-12, "n": 1e-9, "µ": 1e-6, "u": 1e-6, "m": 1e-3, "": 1, "k": 1e3, "M": 1e6, "G": 1e9}


def folder_of(place):
    """`place` is where the stage's newest result is."""
    return place.parent / ".past" / place.name


def numbers_of(place) -> list[int]:
    return sorted(int(p.name.split(".")[0]) for p in folder_of(place).glob("[0-9]*.json.gz"))


def keep(place, result, contents) -> None:
    """Put a run beside the earlier ones. `contents` are the design's files as they were when it began."""
    at = folder_of(place)
    at.mkdir(parents=True, exist_ok=True)
    texts = {n: b.decode("utf-8", "replace") for n, b in contents.items()} if sum(map(len, contents.values())) <= MOST_TEXT else None
    full = {**{k: result.get(k) for k in FIELDS}, "messages": result["messages"][:MOST_MESSAGES], "messages_in_all": len(result["messages"]), "setup": {**setup(result.get("options")), **setup(result.get("data"))}, "texts": texts}
    tmp = at / f".{result['run']}.{os.getpid()}"
    tmp.write_bytes(gzip.compress(json.dumps(full).encode()))
    os.replace(tmp, at / f"{result['run']}.json.gz")
    for n in numbers_of(place)[:-KEEP]:
        (at / f"{n}.json.gz").unlink()


def read(place, run) -> dict:
    try:
        return json.loads(gzip.decompress((folder_of(place) / f"{int(run)}.json.gz").read_bytes()))
    except (OSError, ValueError, EOFError):
        there = numbers_of(place)
        raise Refused(f"There is no run {run}. " + (f"The runs kept are {', '.join(map(str, there))}." if there else "This stage hasn't finished a run on this design yet.")) from None


def setup(data, at="", deep=3) -> dict:
    out = {}
    for k, v in (data or {}).items() if isinstance(data, dict) else ():
        if k in SETUP and isinstance(v, (str, int, float)):
            out[at + k] = v
        elif isinstance(v, dict) and deep > 1:
            out.update(setup(v, f"{at}{k}/", deep - 1))
    return out


# --- two runs beside each other

def scaled(unit) -> tuple:
    """(what is measured, how many of it one of these is): nW and mW are both watts."""
    m = UNIT.fullmatch(unit or "")
    return (m[2] + m[3], SCALE[m[1]] ** {"": 1, "²": 2, "³": 3}[m[3]]) if m else (unit or "", 1)


def tidy(x):
    return x if isinstance(x, int) else float(f"{x:.6g}")


def numbers(was, now) -> tuple[list, list]:
    """(those that can be subtracted, those that can't, each with why)."""
    same, other, left = [], [], list(was)
    exact = lambda a, b: all((a.get(k) or "") == (b.get(k) or "") for k in ("name", "source", "basis"))            # noqa: E731
    pairs = []
    for n in now:                                                       # the same number from the same place first, so that two with one name don't get mixed up
        a = next((a for a in left if exact(a, n)), None)
        pairs.append((a, n))
        if a:
            left.remove(a)
    for a, n in pairs:
        if not a and (a := next((x for x in left if x["name"] == n["name"]), None)):
            left.remove(a)
        row = {"name": n["name"], "before": a and a["value"], "now": n["value"], "unit": n.get("unit", "")}
        if not a:
            other.append({**row, "why": "only this run has it"})
            continue
        (kind, one), (kind2, one2) = scaled(a.get("unit")), scaled(n.get("unit"))
        words = isinstance(a["value"], str) or isinstance(n["value"], str)
        if not exact(a, n):
            other.append({**row, "unit_before": a.get("unit", ""), "why": f"it comes from something else now: {a['source']}, {a.get('basis') or 'no basis'}; then {n['source']}, {n.get('basis') or 'no basis'}"})
        elif words or kind != kind2:
            if a["value"] != n["value"] or kind != kind2:
                other.append({**row, "unit_before": a.get("unit", ""), "why": "text" if words else "the units differ"})
        else:
            before = a["value"] if one == one2 else tidy(a["value"] * one / one2)
            by = tidy(n["value"] - before)
            same.append({**row, "before": before, "change": by, **({"percent": round(100 * by / abs(before), 2)} if before else {})})
    other += [{"name": a["name"], "before": a["value"], "now": None, "unit": a.get("unit", ""), "why": "only the run before has it"} for a in left]
    return same, other


def files(was, now) -> tuple[list, str] | None:
    """(each changed file, with its lines and the number of places, the change as text), or None when the source of one wasn't kept."""
    if was["texts"] is None or now["texts"] is None:
        return None
    out, text = [], []
    for n in sorted({*was["texts"], *now["texts"]}):
        a, b = (x["texts"].get(n) for x in (was, now))
        if a != b:
            diff = list(difflib.unified_diff((a or "").splitlines(), (b or "").splitlines(), n, n, lineterm="", n=1))
            out.append({"file": n, "what": "new" if a is None else "gone" if b is None else "changed", "places": sum(d.startswith("@@") for d in diff),
                        "added": sum(d.startswith("+") for d in diff[2:]), "removed": sum(d.startswith("-") for d in diff[2:])})
            text += diff
    return out, "\n".join(text)


def messages(was, now) -> dict:
    """New and gone ones. A line's number isn't compared, since a line added above moves it."""
    key = lambda m: (m["level"], m["file"], m.get("code"), m["text"])   # noqa: E731
    a, b = Counter(map(key, was["messages"])), Counter(map(key, now["messages"]))

    def those(among, more, less):
        extra, out = more - less, []
        for m in among:
            if extra[key(m)] > 0:
                extra[key(m)] -= 1
                out.append({k: m[k] for k in ("level", "file", "line", "code", "text", "cycle") if m.get(k) is not None})
        return out
    return {"new": those(now["messages"], b, a), "gone": those(was["messages"], a, b)}


def compare(was, now) -> dict:
    head = lambda r: {k: r[k] for k in ("run", "status", "answer", "note", "when") if r.get(k)}           # noqa: E731
    same, other = numbers(was["numbers"], now["numbers"])
    options = {k: [was["options"].get(k), now["options"].get(k)] for k in {**was["options"], **now["options"]} if was["options"].get(k) != now["options"].get(k)}
    aims = {k: [was["setup"].get(k), now["setup"].get(k)] for k in {**was["setup"], **now["setup"]} if was["setup"].get(k) != now["setup"].get(k)}
    tools = lambda r: {t["tool"]: t["version"] for t in r["made_with"]}                                     # noqa: E731
    moved = {k: [tools(was).get(k), tools(now).get(k)] for k in {**tools(was), **tools(now)} if tools(was).get(k) != tools(now).get(k)}
    got, notes = files(was, now), []
    changed, diff = got or ([], "")
    if got is None:
        notes.append("The design is too large for its source to be kept with each run, so what changed in it isn't known." if was["digest"] != now["digest"] else "The files are the same.")
    elif not changed and not options and not moved:
        notes.append("Nothing changed between these two runs: the same files, options and tools. A difference in the numbers is chance, or a stage's own earlier result.")
    if (changed or was["digest"] != now["digest"]) and options:
        notes.append("Both the files and the options changed, so a difference can't be put down to one of them.")
    if sum(c["places"] for c in changed) > 1:
        notes.append("The files changed in more than one place, so a difference can't be put down to one of them.")
    if aims:
        notes.append("What was aimed at changed (" + ", ".join(f"{k}: {a} to {b}" for k, (a, b) in aims.items()) + "), so slack, power and area aren't like for like.")
    if moved:
        notes.append("A tool's version changed, which can change the numbers by itself.")
    if was["status"] != now["status"]:
        notes.append(f"It went from {was['status']} to {now['status']}.")
    if was["messages_in_all"] > MOST_MESSAGES or now["messages_in_all"] > MOST_MESSAGES:
        notes.append(f"Only the first {MOST_MESSAGES} messages of each run are compared.")
    return {"stage": now["stage"], "before": head(was), "now": head(now), "changed": {"files": changed, "options": options, "aims": aims, "tools": moved}, "notes": notes,
            "numbers": same, "not_compared": other, "messages": messages(was, now), "diff": diff}
