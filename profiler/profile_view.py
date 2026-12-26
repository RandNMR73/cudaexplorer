"""What the program profiler page shows of one saved answer (perf/FORMAT.md), worked out here so that it can be tested without a browser.

Every level adds up to the one above it: the groups to the whole run, a group's parts to the group. What an answer doesn't have is named in it.
"""
from __future__ import annotations

import re
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PERF = str(ROOT / "perf")
if PERF not in sys.path:
    sys.path.append(PERF)
import energy  # noqa: E402
import record  # noqa: E402

LABELS = {"compute": "Calculating", "scalar": "One at a time where many would fit", "dependency": "Waiting for the previous result", "l1_miss": "First-level cache misses",
          "l2_miss": "Second-level cache misses", "memory": "Memory", "tlb": "Address lookups", "branch": "Wrongly guessed branches", "frontend": "Fetching instructions",
          "divide": "Long operations such as division", "store_order": "Loads behind an earlier store", "sync": "Locks and signals", "sharing": "Cores fighting over a line",
          "imbalance": "Some finish early", "divergence": "Lanes that part ways", "occupancy": "Units with nothing to do", "transfer": "Copies between chips", "launch": "Start-up",
          "overhead": "Language runtime and memory", "network": "Network", "storage": "Disk and files", "system": "Operating system", "waiting": "Other programs and people"}
TIMERS, OURS = "Timers", "This profiler"
# What a whole program can wait for. Each has a line in every answer, also when it cost nothing or wasn't looked at.
ALWAYS = (("system", LABELS["system"]), ("network", LABELS["network"]), ("storage", LABELS["storage"]), ("sync", LABELS["sync"]), ("timers", TIMERS), ("launch", LABELS["launch"]), ("ours", OURS))
SURE = ("measured", "simulated", "translated", "recorded", "sampled", "modelled")             # from the most to the least
MOST_SPANS = 3000
SAID = {"a timer: sleep": "sleeping", "a timer: nothing came before the time was up": "waiting until a time ran out"}         # what a person calls it
BUSY = re.compile(r"\bload (?:was |of )?(\d+)(?: when it began)? on (\d+) cores")
UNSURE = re.compile(r"\s*(not reliable|don't act on|too close to say)", re.I)


def group(ident, label, cause, size, source, evidence, parts) -> dict:
    named = sum(p["share"] for p in parts)
    return {"id": ident, "label": label, "cause": cause, "share": size, "source": source, "evidence": evidence, "parts": parts,
            "rest": size - named if parts and size - named > 0.0005 else 0.0, "known": True}


def is_program(k) -> bool:
    """Whether this accounts for a whole program from start to end, and not for a function."""
    return bool(k["request"].get("command"))


def groups(k) -> list[dict]:
    """Where all the time went. The shares and the unexplained part add up to 1, as the record's do."""
    rec, program, out = k["record"], is_program(k), []
    taken_out = {"waiting": (lambda n: n.startswith("a timer"), "timers", TIMERS), "overhead": (lambda n: n == "this profiler", "ours", OURS)}
    for c in rec["causes"]:
        label = LABELS[c["id"]] if program or not c.get("detail") else c["detail"][:1].upper() + c["detail"][1:]
        parts, size = c.get("parts") or [], 0.0
        if c["id"] in taken_out:
            test, ident, name = taken_out[c["id"]]
            off, parts = [p for p in parts if test(p["name"])], [p for p in parts if not test(p["name"])]
            size = min(c["share"], sum(p["share"] for p in off))
            if off and not parts and c["share"] - size < 0.0005:
                size = c["share"]                          # rounding, not another cause
            if off:
                out.append(group(ident, name, c["id"], size, max((p["source"] for p in off), key=SURE.index), "; ".join(SAID.get(p["name"], p["name"]) for p in off[:4]), off))
        if c["share"] - size > 1e-9 or not size:
            seen = "; ".join(p["name"] for p in parts[:4]) if size and parts else c["evidence"]              # its sentence also names what was taken out
            out.append(group(c["id"], label, c["id"], c["share"] - size, c["source"], seen, parts))
    if program:
        looked, here = bool(rec["units"]), {g["id"] for g in out}         # an answer without a thread in it saw only totals
        for ident, label in ALWAYS:
            if ident not in here:
                out.append({**group(ident, label, None, 0.0, None, "Nothing on the path waited for this." if looked else "Not known: this program let nothing look inside it.", []), "known": looked})
    out.sort(key=lambda g: (not g["known"], -g["share"]))
    left = rec["unexplained"] if rec["unexplained"] > 1e-9 else 0.0       # less is only rounding
    return out + [group("unexplained", "Unexplained", None, left, None, "No evidence says where this went." if left else "Everything has a name.", [])]


def not_looked_at(k) -> list[str]:
    """For a function: what a whole program would be asked about and this answer says nothing of."""
    have = {c["id"] for c in k["record"]["causes"]}
    return [] if is_program(k) else [label for ident, label in ALWAYS if ident not in have]


def bottleneck(k, plan) -> dict | None:
    """The first screen: the largest thing a change to the program could save, where, why, the most it could save, and what to try. The order and every ceiling are
    perf/attempts.py's, as in the command: parts of the program's own time, without this profiler's. None when more is unexplained than explained by any one."""
    each = [(p or row, p, row) for row in plan["next"] for p in row["parts"] or [None]]         # a cause's parts are bottlenecks of their own: one fix doesn't help both
    _, part, top = max(each, key=lambda x: x[0]["alone"] if x[1] is None else x[0]["at_most"]["saves"], default=(None, None, None))
    if not top or top["id"] == "unexplained":
        return None
    raw = next((p for c in k["record"]["causes"] if c["id"] == top["id"] for p in c.get("parts") or [] if part and p["name"] == part["name"]), None)
    line = raw if raw and raw.get("file") else top["where"][0] if top["where"] and not part else None
    tip = next((a for a in top["advice"] if not a["about"] or part and a["about"] == part["name"]), None)
    most = (part or top)["at_most"]
    if tip and tip["predicted"] and 1 - tip["predicted"]["low"] > most["saves"]:       # what to try reaches further than this part
        most = top["at_most"]
    name = part["name"] if part else top["name"] or LABELS[top["id"]]
    return {"group": "timers" if name.startswith("a timer") and top["id"] == "waiting" else top["id"], "name": name, "share": part["at_most"]["saves"] if part else top["alone"], "most": most, "source": (part or top)["source"], "why": top["evidence"],
            "file": line and line["file"], "line": line and line["line"], "tip": tip}


# --- the path ---

def is_path(k) -> bool:
    known, rec = k["record"].get("timeline"), k["record"]
    if known:
        return bool(known.get("path"))
    # answers from before `path` was written down: only the whole-program profiler gave both a command and `overheads`, and its spans were the path
    return bool(rec["spans"] and is_program(k) and rec.get("overheads"))


def ended_by(s) -> str:
    """Who ended a wait on the path, in words. Only what the record says or the kind of wait makes certain."""
    if s["cause"] is None:
        return ""
    if s.get("with"):
        return s["with"]
    if s["name"].startswith("a timer"):
        return "the clock"
    return {"storage": "the disk or the file system", "system": "the operating system"}.get(s["cause"], "not known")


def path(k) -> dict:
    """The run over time. `known` when the spans are the critical path; otherwise they are what each part did, and `why` says what is missing."""
    rec, spans, units, known = k["record"], k["record"]["spans"], {u["id"]: u for u in k["record"]["units"]}, is_path(k)
    if not spans:
        return {"known": False, "steps": [], "lanes": [], "length": 0, "many": 0, "others": 0, "covered": None, "why": "Not known: this answer says how much time each cause took, not when."}
    length = max(s["end"] for s in spans)
    steps, before = [], None
    for s in spans[:MOST_SPANS]:
        one = {**s, "by": s.get("by"), "with": s.get("with"), "ended": ""}
        if known:
            one["by"] = one["by"] or (before if before != s["unit"] else None)
            one["ended"] = ended_by(s)
        before = s["unit"]
        steps.append(one)
    lanes = [{"unit": n, "kind": units[n]["kind"], "parent": units[n]["parent"], "share": sum(s["end"] - s["start"] for s in steps if s["unit"] == n) / length if known and length else None}
             for n in dict.fromkeys(s["unit"] for s in steps)]
    why = "" if known else "This shows what each part did when, not which of it the run waited for."
    if len(spans) > MOST_SPANS:
        why += f" Only the first {MOST_SPANS:,} of {len(spans):,} pieces are drawn here."
    on = {x["unit"] for x in lanes} | {x["parent"] for x in lanes}
    return {"known": known, "steps": steps, "lanes": lanes, "length": length, "many": len(spans), "why": why.strip(), "others": sum(u not in on for u in units),
            "covered": min(1.0, sum(s["end"] - s["start"] for s in steps) / length) if known and length else None}


# --- the source, and the other pages ---

def files_of(k) -> list[str]:
    """Every source file the answer names: the only ones the page may read."""
    rec, request = k["record"], k["request"]
    rows = [*rec["lines"], *((rec.get("energy") or {}).get("lines") or []), *rec.get("operations", []), *rec.get("overheads", []), *(p for c in rec["causes"] for p in c.get("parts") or [])]
    names = [str(r["file"]) for r in rows if r.get("file")]
    if not is_program(k):
        names.append(str(request.get("file") or rec["subject"]["file"]))
    return list(dict.fromkeys(names))


def where_is(name, k) -> Path:
    """A file the record names. A function's own file may be named without its folder."""
    asked = k["request"].get("file")
    return Path(asked) if asked and not is_program(k) and Path(name).name == Path(asked).name else Path(name)


OPENS = {".c": "cpu", ".cc": "cpu", ".cpp": "cpu", ".cxx": "cpu", ".py": "cpu", ".cl": "amd", ".hip": "amd"}


def deeper(k) -> list[dict]:
    """The hot lines of a whole program whose function can be looked into on its own, which says why the line is slow."""
    if not is_program(k) or k["record"]["backend"] != "cpu":
        return []
    return [{"file": l["file"], "line": l["line"], "function": l["function"]} for l in k["record"]["lines"]
            if re.fullmatch(r"[A-Za-z_]\w*", l.get("function") or "") and Path(str(l["file"])).suffix in (".c", ".cc", ".cpp", ".cxx") and Path(l["file"]).is_absolute()]


CLOSER = {"cpu/cycles": "cycles", "cpu/core": "cycles", "cpu/cache": "cache", "cpu/memory": "memory"}       # the views that are a tab of a page this one can open


def closer(rows, command) -> list[dict]:
    """The closer views of one cause: each with the page that shows it, or else the command for a terminal."""
    out = []
    for r in rows:
        a = r["arguments"]
        opens = {"page": "cpu", "file": a["file"], "function": a.get("function", ""), "tab": CLOSER[a["view"]]} if a["view"] in CLOSER and a.get("file") and not r.get("ask") else None
        try:
            typed = command(r)
        except ValueError:
            typed = None
        out.append({"shows": r["shows"], "source": r["source"], "ask": r.get("ask", ""), "opens": opens, "command": typed})
    return out


def links(k, known) -> list[dict]:
    """The other pages that can show more, and for those that can't, why not."""
    rec, out = k["record"], []
    file = str(k["request"].get("file") or rec["subject"]["file"])
    kind = OPENS.get(Path(file).suffix.lower())
    if is_program(k):
        pass                                               # closer() has what fits each cause, and a line's file has a button of its own
    elif kind == "cpu":
        out += [{"page": "cpu", "title": t, "file": file, "function": rec["subject"]["function"] or "", "tab": tab} for tab, t in (("overview", "Instructions"), ("cycles", "Cycle by cycle and Core"), ("cache", "Cache levels"))]
    elif kind:
        out.append({"page": kind, "title": "Instructions", "file": file, "function": "", "tab": ""})
    else:
        out.append({"title": "Instructions", "why": f"No page here opens {Path(file).suffix or 'a file without a suffix'}. The lines are all this answer has."})
    if len(rec["spans"]) > 1 and not known:
        out.append({"page": "timeline", "title": "Every part over time", "record": k["id"]})
    elif not rec["spans"]:
        out.append({"title": "Every part over time", "why": "This answer has no times in it."})
    return out


def again(k) -> str:
    """The command that asks the same thing again, for a terminal."""
    r, rec = k["request"], k["record"]
    words = ["python3", str(ROOT / "explorer.py"), "why", "--on", rec["backend"]] + (["--target", r["target"]] if r.get("target") else []) + (["--threads", str(r["threads"])] if r.get("threads") else [])
    if r.get("attached"):
        words += ["--pid", "NUMBER", "--for", f"{r['attached']:g}"]          # it has another number when it is started again
    elif is_program(k):
        words += (["--once"] if r.get("once") else []) + (["--window", "{:g}:{:g}".format(*r["window"])] if r.get("window") else []) + ["--run", *r["command"]]
    else:
        words += [f"--flags={r['flags']}"] if r.get("flags") else []
        words += [x for n, v in (r.get("inputs") or {}).items() for x in ("--set", f"{n}={str(v).lower() if isinstance(v, bool) else v}")]
        words.append(str(r.get("file") or rec["subject"]["file"]) + (f":{r['function']}" if r.get("function") else ""))
    there = f"cd {shlex.quote(r['folder'])} && " if is_program(k) and r.get("folder") else ""          # its paths may begin there
    return there + shlex.join(map(str, words))


def flags(rec) -> list[str]:
    """What stands before everything else: that the answer isn't to be relied on, or that its causes are too close."""
    said = [c for c in rec["caveats"] if UNSURE.match(c) or c.startswith(("The program ended with an error", record.UNTRIED))]
    if "too close to say" in rec["answer"] and not said:
        said.append("The two largest causes are too close to say which is more, so don't start with one because it stands first.")
    if rec["target"].get("reliable") is False and not said:
        said = ["Not reliable: the profiler marked this answer so. The notes say what it saw."]
    return said


def title(k) -> str:
    r, s = k["request"], k["record"]["subject"]
    if is_program(k):
        return shlex.join([Path(r["command"][0]).name, *r["command"][1:]])
    return Path(str(r.get("file") or s["file"])).name + (f": {s['function']}" if s["function"] else "")


def busy(rec) -> str:
    """That others kept the machine busy, when they did: the answer may then be about them. Empty when the load was no more than the cores, or isn't known."""
    t, load, cores = rec["target"], None, None
    if t.get("load") and t.get("cores"):
        load, cores = max(t["load"]), t["cores"]
    else:
        said = next(filter(None, map(BUSY.search, rec["caveats"])), None)
        if said:
            load, cores = map(int, said.groups())
    if not load or load <= cores or any("load" in f for f in flags(rec)):            # the profiler itself has said it already
        return ""
    return f"The machine was busy: load {load:.0f} on {cores} cores. Part of this answer may be about the other programs. Run it again when it is quieter before you act on it."


def named(x):
    """The same record with the names a person knows, wherever a wait is named."""
    if isinstance(x, dict):
        return {k: SAID.get(v, v) if k in ("name", "about") and isinstance(v, str) else named(v) for k, v in x.items()}
    return [named(v) for v in x] if isinstance(x, list) else x


def ranked(rows, command) -> list[dict]:
    """The ranking, with a wait that is mostly for a timer called that and not another program's."""
    def timer(n):
        return n["id"] == "waiting" and n["parts"] and max(n["parts"], key=lambda p: p["at_most"]["saves"])["name"].startswith("a timer")
    return [{**n, "closer": closer(n.get("closer", []), command), **({"name": TIMERS} if timer(n) else {})} for n in rows]


def power(k, plan, command) -> dict | None:
    """Where the energy went: what `why` says of it, each cause and line beside its share of the time, and the ranking by energy when it is split."""
    e, rec = k["record"].get("energy"), k["record"]
    if not e:
        return None
    total = e.get("joules")
    out = {"kind": energy.kind(e), "joules": total, "watts": e.get("watts"), "delay": e.get("delay"), "said": energy.said(e), "causes": [], "lines": [], "next": [], "aside": []}
    if not total:
        return out
    time_, at = {c["id"]: c["share"] for c in rec["causes"]}, {(l["file"], l["line"]): l["share"] for l in rec["lines"]}
    rows = [{"id": c["id"], "label": LABELS[c["id"]], "joules": c["joules"], "share": c["joules"] / total, "time": time_.get(c["id"], 0.0), "kind": c["kind"]} for c in e.get("causes") or []]
    if e.get("idle"):
        rows.append({"id": "idle", "label": "Idle power", "joules": e["idle"]["joules"], "share": e["idle"]["joules"] / total, "time": None, "kind": e["idle"]["kind"]})
    if rows:
        rows.append({"id": "unexplained", "label": "Unexplained", "joules": e["unexplained"], "share": e["unexplained"] / total, "time": rec["unexplained"], "kind": None})
    out["causes"] = rows
    out["lines"] = [{**l, "share": l["joules"] / total, "time": at.get((l["file"], l["line"]), 0.0)} for l in e.get("lines") or []]
    return {**out, **({"next": ranked(plan["next"], command), "aside": plan["aside"]} if plan else {})}


def page(k, plan, command, by_energy=None) -> dict:
    rec, r = k["record"], k["request"]
    way, found = path(k), groups(k)
    return named({"id": k["id"], "when": k["when"], "title": title(k), "busy": busy(rec), "program": is_program(k), "folder": r.get("folder"), "command": r.get("command") or None, "function": rec["subject"]["function"], "again": again(k),
            "backend": rec["backend"], "target": rec["target"], "inputs": rec["workload"]["inputs"], "generated": rec["workload"]["generated"], "answer": rec["answer"], "metric": rec["metric"],
            "flags": flags(rec), "caveats": [c for c in rec["caveats"] if c not in flags(rec)], "groups": found, "absent": not_looked_at(k),
            "first": bottleneck(k, plan), "path": way, "lines": sorted(rec["lines"], key=lambda x: -x["share"]), "links": links(k, way["known"]),
            "next": ranked(plan["next"], command), "deeper": deeper(k), "aside": plan["aside"], "limits": plan["limits"], "own": plan["metric"],
                  **{n: rec.get(n) for n in ("operations", "overheads", "stages", "units", "moves", "device_time", "counters", "advice")},
                  "series": [{n: v for n, v in s.items() if n != "points"} for s in rec.get("series") or []], "energy": power(k, by_energy, command)})


# --- two answers ---

def before(k, others) -> dict | None:
    """The answer to hold k against: the newest earlier one of another version of the code, asked the same way; else the newest earlier one."""
    old = [x for x in others if x["when"] < k["when"]]
    alike = [x for x in old if x["record"]["metric"]["name"] == k["record"]["metric"]["name"]]
    other = [x for x in alike if x["record"]["subject"]["digest"] != k["record"]["subject"]["digest"]]
    return next(iter(other or alike or old), None)


def change(cli, a, b, runs) -> dict:
    """What changed from the older answer a to the newer b. `runs` are all the saved answers: those of the same code and command as a or b show how much a run
    varies by itself. Two single runs alone can't tell a change from noise, and then it says so."""
    try:
        got = cli.compare(a, b)
    except cli.Refused as err:
        if a["record"]["metric"]["name"] != b["record"]["metric"]["name"] and is_program(a) and is_program(b):
            err = "One was started once and only watched, the other also alone, so their times mean different things. Run both the same way."
            return {"possible": False, "a": a["id"], "b": b["id"], "why": err}
        return {"possible": False, "a": a["id"], "b": b["id"], "why": "They have " + str(err).split(" Run both the same way:")[0].removeprefix("These two can't be compared: ")}

    def like(k):
        """The costs of k and of every other answer to the same question about the same code."""
        costs = []
        for x in runs:
            if x["record"]["subject"] == k["record"]["subject"] and x["request"] == k["request"] and x["record"]["target"]["name"] == k["record"]["target"]["name"] and \
                    x["record"]["metric"]["name"] == k["record"]["metric"]["name"]:
                costs.append(x["record"]["metric"])
        return costs or [k["record"]["metric"]]
    same = a["record"]["subject"]["digest"] == b["record"]["subject"]["digest"]
    old, new = like(a), like(b)
    count = [sum(m["samples"] for m in x) for x in (old, new)]
    low, high = [min(m["low"] for m in x) for x in (old, new)], [max(m["high"] for m in x) for x in (old, new)]
    if got["before"]["unit"] == "instructions":
        verdict, said = "unclear", "The cost is a count of instructions, so it can't say which is faster."
    elif same:
        verdict, said = "same", ("The file it starts from hasn't changed. If nothing else it uses has either, the difference is noise." if is_program(a) else
                                 "The code is the same in both, so the difference is noise.")
    elif min(count) < 2:
        verdict, said = "unknown", "Too few runs to know the noise: " + " and ".join(f"{n} {w}" for n, w in zip(count, ("before", "after"))) + ". Run each at least twice before you believe the difference."
    elif low[1] > high[0] or high[1] < low[0]:
        verdict, said = "faster" if high[1] < low[0] else "slower", f"Larger than the noise: the {count[0]} runs before and the {count[1]} after don't overlap."
    else:
        verdict, said = "unclear", "Too close to say: the runs before and after overlap."
    sides = [{g["id"]: g for g in groups(k)} for k in (a, b)]                                    # the rows of the answers themselves, so the two can't disagree
    causes = [{"id": i, "label": (sides[1].get(i) or sides[0][i])["label"], **{when: side[i]["share"] * got[when]["value"] if i in side else 0.0 for when, side in zip(("before", "after"), sides)}}
              for i in {**sides[0], **sides[1]}]
    return {"possible": True, "a": a["id"], "b": b["id"], "verdict": verdict, "said": said, "runs": count, "same": same, "before": got["before"], "after": got["after"], "ratio": got["cost_ratio"]["value"],
            "causes": sorted(causes, key=lambda c: -abs(c["after"] - c["before"])), "notes": got["notes"], "energy": got["energy"]}
