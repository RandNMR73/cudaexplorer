"""What changed between two sets of runs, and which functions, lines and commits explain it. stats.py gives the verdicts; this decides what may be compared at all."""
from __future__ import annotations

import math
import os
import statistics
from collections import defaultdict
from pathlib import Path

from . import stats
from .recorder import git

UNSURE = stats.UNSURE
UNITS = {"time": "s", "instructions": "instructions"}
MIN_SHARE = 0.005                   # of the whole: a function that changed by less isn't named


def value(p, by):
    """The cost of one piece, or None when it has none: a complete run's own, or, of a run that goes on, the cost of one piece of work."""
    f, a = p["facts"], p["amounts"]
    if f.get("complete") and p.get("slot", 0) == 0:
        got = f.get("wall") if by == "time" else f.get("whole", {}).get("instructions")
        return got / 1e9 if got and by == "time" else got or None
    if f.get("complete") or not a.get("work"):
        return None
    return (a.get("user", 0) + a.get("system", 0)) / 1e9 / a["work"] if by == "time" else a.get("instructions", 0) / a["work"] or None


def middle(rows, f):
    got = [v for p in rows if (v := f(p)) is not None]
    return statistics.median(got) if got else None


def cpu(p):
    w = p["facts"].get("whole") or p["amounts"]
    return w.get("user", 0) + w.get("system", 0), w


def crowd(p):
    c, w = cpu(p)
    return w["ready"] / (c + w["ready"]) if c and "ready" in w else None


def fast(p):
    c, w = cpu(p)
    return min(1.0, w["p_time"] / c) if c and "p_time" in w else None


def clock(p):
    c, w = cpu(p)
    return w["cycles"] / c if c and w.get("cycles") else None


def spoiled(a, b, turns) -> list:
    """What makes the times of these runs say more about the Mac than about the program. turns: the two sides ran one after the other, over and over, so a busy Mac hit both."""
    out, sides = [], ((a, "before"), (b, "after"))
    for rows, name in sides:
        load, cores = middle(rows, lambda p: (p["facts"].get("load") or [None])[-1]), middle(rows, lambda p: p["facts"].get("cores"))
        if load and cores and load > cores and not turns:
            out.append(f"the Mac was busy {name}: a load of {load:.0f} on {cores:.0f} cores")
        wait = middle(rows, crowd)
        if wait and wait > 0.1 and not turns:
            out.append(f"the runs {name} were ready but had no core for {wait:.0%} of their time")
    hot = [sum(1 for p in rows if p["facts"].get("heat")) / max(1, len(rows)) for rows, _ in sides]
    known = all(middle(rows, clock) for rows, _ in sides)       # heat slows a run through the clock, and that is measured and compared below
    if abs(hot[0] - hot[1]) > 0.2 or (max(hot) > 0 and not turns and not known):
        out.append(f"macOS reported heat pressure in {hot[0]:.0%} of the runs before and {hot[1]:.0%} after")
    for f, most, said in ((fast, 0.1, "{:.0%} of the work ran on fast cores before and {:.0%} after"), (clock, 0.05, "the cores ran at {:.2f} GHz before and {:.2f} GHz after")):
        x, y = middle(a, f), middle(b, f)
        if x and y and (abs(x - y) > most if f is fast else abs(y / x - 1) > most):
            out.append(said.format(x, y))
    return out


def compare(a, b, limit=0.0, alpha=stats.SURE) -> dict:
    """a, b: pieces with their `lines` ({frame: ns} or None), in the order they ran. With facts.pair on every one, a[i] ran next to b[i].

    {verdict, why, by, time, work, rare, conditions, functions, moved, notes}. `time` is about seconds, `work` about instructions: more instructions is more work, which usually but not
    always takes longer, so it is never called slower."""
    turns = bool(a) and len(a) == len(b) and all(p["facts"].get("pair") is not None for p in [*a, *b])
    out = {"verdict": UNSURE, "why": "", "by": None, "time": None, "work": None, "rare": None, "conditions": spoiled(a, b, turns), "turns": turns, "runs": [len(a), len(b)], "functions": [], "moved": False, "notes": []}
    for by, name in (("time", "time"), ("instructions", "work")):
        x, y = [value(p, by) for p in a], [value(p, by) for p in b]
        if turns:
            both = [(p, q) for p, q in zip(x, y) if p and q]
            x, y = [p for p, _ in both], [q for _, q in both]
        else:
            x, y = [v for v in x if v], [v for v in y if v]
        if not x or not y:
            continue
        got = stats.judge(x, y, turns, "count" if by == "instructions" else "beside" if turns else "alone", limit, alpha)
        out[name] = {**got, "unit": UNITS[by], "before": statistics.median(x), "after": statistics.median(y), "source": "measured"}
        if by == "time":
            out["rare"] = stats.rare(x, y)
    t, w = out["time"], out["work"]
    if t is None and w is None:
        out["why"] = ("These runs go on or were stopped, and they don't say how much work they did, so nothing says what one piece of it cost. perf_light_count(1) after each request or item would. "
                      "Below is how their time was spent.")
    elif t and t["verdict"] != UNSURE and not out["conditions"]:
        out.update(verdict=t["verdict"], why=t["why"], by="time")
    elif t and out["rare"] and out["rare"]["verdict"] != UNSURE and not out["conditions"]:
        r = out["rare"]
        out.update(verdict=r["verdict"], by="rare", why=f"The usual run takes as long as before, but {r['after'][0]} of {r['after'][1]} runs took far longer, about {r['slow']:.3g} s, against "
                                                       f"{r['before'][0]} of {r['before'][1]} before.")
    else:
        why = [t["why"]] if t else ["There are no times to compare."]
        if out["conditions"]:
            why = ["The times can't be trusted: " + "; ".join(out["conditions"]) + "."]
        out.update(why=" ".join(why), by="time" if t else None)
        if w and w["verdict"] != UNSURE:
            more = w["ratio"]["value"] - 1
            out["notes"].append(f"It does {abs(more):.1%} {'more' if more > 0 else 'less'} work, counted in instructions. That count doesn't depend on how busy the Mac is.")
    out["functions"] = functions(a, b, turns, out, alpha)
    sure = [f for f in out["functions"] if f["sure"]]
    if out["verdict"] == UNSURE and any(f["change"] > 0 for f in sure) and any(f["change"] < 0 for f in sure) and not (w and w["verdict"] != UNSURE):
        out["moved"] = True
        out["notes"].append("The whole costs the same, but work moved from one function to another.")
    return out


def functions(a, b, turns, out, alpha=stats.SURE) -> list:
    """The functions whose cost changed, the largest change first, with their lines. Cost is the run's total, shared out by where the samples fell: instructions when they are known, because
    then a slow moment of the Mac isn't in it."""
    rows = [[(p, p["lines"]) for p in side if p.get("lines")] for side in (a, b)]
    if turns:
        keep = [bool(p.get("lines")) and bool(q.get("lines")) for p, q in zip(a, b)]
        rows = [[(p, p["lines"]) for p, k in zip(side, keep) if k] for side in (a, b)]
    if not rows[0] or not rows[1]:
        return []
    unit = "instructions" if all(value(p, "instructions") for side in rows for p, _ in side) else "s" if all(value(p, "time") for side in rows for p, _ in side) else "of the time"
    table, lines = defaultdict(lambda: ([], [])), defaultdict(lambda: ([0.0, 0.0]))
    sides = []
    for side in rows:
        got = []
        for p, spots in side:
            whole = sum(spots.values()) or 1
            c, _ = cpu(p)
            # a complete run's processor time, not its wall time: a thread that waits isn't in the samples
            total = value(p, "instructions") if unit == "instructions" else c / 1e9 if unit == "s" and p["facts"].get("complete") else value(p, "time") if unit == "s" else 1.0
            each = defaultdict(float)
            for (name, file, line, kind), ns in spots.items():
                each[name, file, kind] += ns / whole * total
                lines[name, file, line][len(sides)] += ns / whole * total / len(side)
            got.append(each)
        sides.append(got)
    for k in {k for side in sides for e in side for k in e}:
        if k[3 - 1] != "part":
            table[k] = ([e.get(k, 0.0) for e in sides[0]], [e.get(k, 0.0) for e in sides[1]])
    whole = max(statistics.fmean(sum(e.values()) for e in side) for side in sides)
    got = stats.each(table, turns, alpha, least=MIN_SHARE * whole)
    if not got:                                     # one or two on a side: only the error of the samples themselves is known, never how much two runs differ
        n = [sum(p["facts"].get("samples") or p["amounts"].get("looks") or 0 for p, _ in side) for side in rows]
        for k, (x, y) in table.items():
            x, y = statistics.fmean(x), statistics.fmean(y)
            error = 1.96 * math.sqrt(sum((v / whole) * max(0.0, 1 - v / whole) / m for v, m in zip((x, y), n))) * whole if all(n) else None
            if error is not None and abs(y - x) > 1.5 * error:
                got[k] = {"before": x, "after": y, "change": y - x, "error": error, "sure": False}
        out["notes"].append("There are too few runs or profiles on a side to know how much two of the same version differ. The differences below are larger than chance in the samples alone would give, no more.")
    listed = []
    for (name, file, kind), c in sorted(got.items(), key=lambda x: -abs(x[1]["change"])):
        if abs(c["change"]) < MIN_SHARE * whole and not c["sure"] or len(listed) >= 12:
            continue
        near = sorted(((n, v) for (g, f, n), v in lines.items() if g == name and f == file and n), key=lambda x: -abs(x[1][1] - x[1][0]))
        listed.append({"name": name, "file": file, "kind": kind, "unit": unit, "source": "sampled", "before": c["before"], "after": c["after"], "change": c["change"], "error": c["error"], "sure": c["sure"],
                       "of_all": c["change"] / whole, "lines": [{"line": n, "before": v[0], "after": v[1]} for n, v in near[:4]]})
    return listed


# --- git ---

def one(rows, key):
    got = {p["facts"].get(key) for p in rows}
    return got.pop() if len(got) == 1 else None


def commits(d, a, b, repo=None, old=None, new=None) -> dict | None:
    """Which commits between the two versions touched what changed. None when the sides aren't one commit each of one repository."""
    repo, old, new = repo or one(b, "repo"), old or one(a, "commit"), new or one(b, "commit")
    if not repo or not old or not new or not Path(repo).is_dir():
        return None
    between = (git(repo, "rev-list", "--max-count=2000", f"{old}..{new}") or "").split()
    dirty = any(p["facts"].get("changed") for p in b)
    if not between and not dirty:
        return None
    votes = defaultdict(float)
    for f in d["functions"]:
        if not f["sure"] or not f["file"]:
            continue
        file = os.path.relpath(f["file"], one(b, "root") or repo)
        if file.startswith(".."):
            continue
        hit = set()
        for x in f["lines"]:
            got = git(repo, "blame", "-s", "-l", "-L", f"{x['line']},{x['line']}", new, "--", file) if x["after"] >= x["before"] or f["change"] < 0 else None
            sha = got.split()[0].lstrip("^") if got else ""
            if sha in between:
                x["commit"] = sha
                hit.add(sha)
        if not hit:                                 # the line itself is old: what else changed in the function's file
            hit = set((git(repo, "rev-list", "--max-count=20", f"{old}..{new}", "--", file) or "").split())
        for sha in hit:
            votes[sha] += abs(f["change"]) / len(hit)
    named = sorted(votes, key=lambda s: -votes[s])[:5] or (between if len(between) == 1 else [])
    return {"between": len(between), "uncommitted": dirty, "likely": [{"commit": s, "subject": git(repo, "log", "-1", "--format=%s", s) or "", "source": "lines that changed" if votes else "the only commit"} for s in named]}


# --- for people ---

def amount(v, unit) -> str:
    if unit == "of the time":
        return f"{v:.1%}"
    if unit == "s":
        return f"{v:.3g} s" if abs(v) >= 1 else f"{v * 1e3:.3g} ms" if abs(v) >= 1e-3 else f"{v * 1e6:.3g} us"
    for n, by in (("G", 1e9), ("M", 1e6), ("k", 1e3)):
        if abs(v) >= by:
            return f"{v / by:.3g}{n} instructions"
    return f"{v:.0f} instructions"


def sentence(d, name="It") -> str:
    """The verdict in one or two sentences."""
    x = d["time"] if d["by"] == "time" else None
    if d["by"] == "rare":
        return f"{name} is {d['verdict']} now and then. {d['why']}"
    if d["verdict"] != UNSURE and x:
        r = x["ratio"]
        return f"{name} is {d['verdict']}: {r['value']:.3g} times the time, between {r['low']:.3g} and {r['high']:.3g}."
    return f"Can't tell whether {name[0].lower() + name[1:] if name in ('It',) else name} is slower or faster. {d['why']}" + "".join(f" {n}" for n in d["notes"][:1])


def text(d, git_=None, name="It", bold=lambda s: s, wrap=None, columns=None) -> str:
    out = [bold(x) for x in wrap(sentence(d, name))] + [""]
    rows = [["", "before", "after", "ratio", "between"]]
    for k, said in (("time", "time"), ("work", "instructions")):
        if d[k]:
            r = d[k]["ratio"] or {"value": None}
            rows.append([said, amount(d[k]["before"], d[k]["unit"]), amount(d[k]["after"], d[k]["unit"]), f"{r['value']:.4g}" if r["value"] else "-", f"{r['low']:.4g} and {r['high']:.4g}" if r.get("low") else "too few runs"])
    if len(rows) > 1:
        out += columns(rows, right=(1, 2, 3)) + [f"  {d['runs'][0]} runs before and {d['runs'][1]} after, {'taken in turns' if d['turns'] else 'from different moments'}."]
    sure = [f for f in d["functions"] if f["sure"]]
    few = not sure and d["functions"] and min(d["runs"]) < 3
    if sure or few:
        out += ["", bold("Largest differences, not certain" if few else "Where the change is")]
        sure = sure or d["functions"][:8]
        table = []
        for f in sure:
            at = f"{Path(f['file']).name}:{f['lines'][0]['line']}" if f["file"] and f["lines"] else Path(f["file"]).name if f["file"] else ""
            table.append([f["name"][:44], at, amount(f["before"], f["unit"]), amount(f["after"], f["unit"]), f"{f['of_all']:+.1%} of all"])
        out += columns(table, right=(2, 3, 4))
    elif d["functions"]:
        out += ["", *wrap("No single function's change stands out from the noise.")]
    if git_ and (sure or git_["likely"]) and (git_["between"] or git_["uncommitted"]):
        out += ["", bold("Commits")]
        out += [x for c in git_["likely"] for x in wrap(f"{c['commit'][:12]} {c['subject']} ({c['source']})", "  ")] or (wrap(f"None of the {git_['between']} commits between touches these lines.", "  ") if git_["between"] else [])
        if git_["uncommitted"]:
            out += wrap("The later version also has changes that aren't committed.", "  ")
    if d["notes"] or d["conditions"]:
        out += [""] + [x for n in [*d["notes"], *(f"Spoils the times: {c}." for c in d["conditions"])] for x in wrap(n, "  - ")]
    return "\n".join(out)


# --- for agents ---

def few(v):
    """Four digits are plenty for whoever reads it."""
    return float(f"{v:.4g}") if isinstance(v, float) else v


def brief(d) -> dict:
    """The same answer, small."""
    def one_(x):
        r = x["ratio"] or {}
        return {"before": few(x["before"]), "after": few(x["after"]), "unit": x["unit"], "source": x["source"], "ratio": {k: few(r.get(k)) for k in ("value", "low", "high")}, "verdict": x["verdict"], **({"beyond_limit": x["beyond"]} if x["limit"] else {})}
    sure = [f for f in d["functions"] if f["sure"]]
    rows = [{**{k: few(f[k]) for k in ("name", "file", "unit", "source", "before", "after", "error", "sure")}, "of_all": few(f["of_all"]),
             "lines": [{k: few(v) for k, v in x.items()} for x in f["lines"][:2]]} for f in (sure or d["functions"])[:6]]
    return {"verdict": d["verdict"], "why": d["why"], "by": d["by"], "runs": d["runs"], "taken_in_turns": d["turns"], **({"time": one_(d["time"])} if d["time"] else {}), **({"work": one_(d["work"])} if d["work"] else {}),
            **({"rare": d["rare"]} if d["rare"] and d["rare"]["verdict"] != UNSURE else {}), "functions": rows, **({"moved_between_functions": True} if d["moved"] else {}), "spoils_the_times": d["conditions"], "notes": d["notes"]}
