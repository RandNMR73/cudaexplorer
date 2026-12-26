"""Flame graphs as data: which calls something came from, for any amount that can be added up. Used by the command, the agent tools and the page.

A flame (the `flames` folder beside `records` holds one for each saved answer that has them):

    {"format": 1,
     "frames": [[name, file or "", line or 0, kind]],     kind: own, library, system, or part (no call: a kind of memory, or time nobody's code spent)
     "stacks": [[frame, ...]],                            indexes into frames, the outermost first
     "widths": [{"id", "name", "unit", "source", "total", "said", "values": [[stack, amount, error]]}],        what a box can be as wide as. error: the true amount is within it 19 times in 20
     "moments": [{"t", "total", "values"}],               memory held at some moments, for the graph over time (optional)
     "series": [{"id", "name", "unit", "source", "points": [[t, amount]]}]}      (optional)

A new kind of amount (energy, a GPU's memory) is one more entry in `widths`: nothing else has to change.
"""
from __future__ import annotations

import math
from collections import defaultdict

UNITS = ("B", "allocations", "s", "J")
SOURCES = ("measured", "sampled", "translated", "modelled", "simulated", "recorded")
KINDS = ("own", "library", "system", "part")
MOST = 1500                         # stacks kept; the rest are added up in one


class Maker:
    """Collects amounts by path, then writes the flame."""

    def __init__(self):
        self.frames, self.stacks, self.widths, self.moments, self.series = {}, {}, [], [], []

    def stack(self, path) -> int:
        """The number of a path of (name, file, line, kind), the outermost first."""
        ids = tuple(self.frames.setdefault(f, len(self.frames)) for f in path)
        return self.stacks.setdefault(ids, len(self.stacks))

    def width(self, ident, name, unit, source, values, said="", total=None):
        """`values`: {stack: (amount, variance)}"""
        self.widths.append({"id": ident, "name": name, "unit": unit, "source": source, "total": total, "said": said, "values": dict(values)})

    def done(self) -> dict:
        top = defaultdict(float)
        for w in self.widths + self.moments:
            whole = sum(v for v, _ in w["values"].values()) or 1
            for s, (v, _) in w["values"].items():
                top[s] = max(top[s], v / whole)
        keep = sorted(top, key=lambda s: -top[s])[:MOST]
        rest = self.stack([("smaller paths, added up", "", 0, "part")])
        paths, frames = list(self.stacks), list(self.frames)
        number, used, stacks = {}, {}, []
        for s in [*keep, rest]:
            number[s] = len(stacks)
            stacks.append([used.setdefault(f, len(used)) for f in paths[s]])

        def rows(values, least=0.0):
            out = defaultdict(lambda: [0.0, 0.0])
            for s, (v, var) in values.items():
                got = out[number[s] if s in number and v >= least else number[rest]]
                got[0] += v
                got[1] += var
            return [[i, rounded(v), rounded(1.96 * math.sqrt(max(0.0, var)))] for i, (v, var) in sorted(out.items()) if v]
        for w in self.widths + self.moments:
            w["values"] = rows(w["values"], sum(v for v, _ in w["values"].values()) / 2000 if "t" in w else 0.0)        # a moment without its smallest, to keep the file small
            if w["total"] is None:
                w["total"] = rounded(sum(v for _, v, _ in w["values"]))
        return {"format": 1, "frames": [list(frames[f]) for f in used], "stacks": stacks, "widths": self.widths, "moments": self.moments, "series": self.series}


def rounded(v):
    return round(v) if abs(v) >= 1000 else float(f"{v:.6g}")


def problems(f) -> list[str]:
    """What is wrong with a flame, in words."""
    if not isinstance(f, dict) or f.get("format") != 1 or not all(isinstance(f.get(k), list) for k in ("frames", "stacks", "widths", "moments", "series")):
        return ["a flame needs format 1 and the lists frames, stacks, widths, moments and series"]
    bad = []
    n, m = len(f["frames"]), len(f["stacks"])
    bad += [f"frames[{i}] must be [name, file, line, kind]" for i, x in enumerate(f["frames"]) if len(x) != 4 or x[3] not in KINDS or not isinstance(x[0], str)]
    bad += [f"stacks[{i}] names a frame there isn't" for i, x in enumerate(f["stacks"]) if not x or any(not 0 <= k < n for k in x)]
    for w in f["widths"]:
        if w.get("unit") not in UNITS or w.get("source") not in SOURCES or not w.get("name"):
            bad.append(f"width {w.get('id')} needs a name, a unit of {', '.join(UNITS)} and a source")
    if len({w.get("id") for w in f["widths"]}) != len(f["widths"]):
        bad.append("two widths have the same id")
    for w in f["widths"] + f["moments"]:
        if any(not 0 <= s < m or not math.isfinite(v) or v < 0 or e < 0 for s, v, e in w["values"]):
            bad.append(f"{w.get('id') or 'a moment'}: an amount needs a stack that is there, and no number under 0")
    return bad


def width(f, ident) -> dict:
    for w in f["widths"]:
        if w["id"] == ident:
            return w
    raise KeyError(ident)


def path(f, s) -> list[dict]:
    return [dict(zip(("name", "file", "line", "kind"), f["frames"][i])) for i in f["stacks"][s]]


NOBODY = ("no caller left to charge", "", 0, "part")


def reshaped(f, fold=(), hide=()) -> dict:
    """The same flame, read another way; the saved one isn't changed.
    fold: what these calls took is charged to whoever called them. `library` and `system` mean all of that kind; anything else is part of a library's name or file, and never matches the
    person's own code. Nothing is lost: every total stays as it was.
    hide: paths through these functions are left out, with all they called. A width then says in `hidden` how much that was, and its total is without it.
    KeyError(name) when nothing here has that name."""
    folds, seen, frames, stacks, to = [x.lower() for x in fold], set(), {}, {}, []

    def folded(x):
        hits = [k for k in folds if k == x[3] or k not in KINDS and x[3] in ("library", "system") and k in f"{x[0]} {x[1]}".lower()]
        seen.update(hits)
        return bool(hits)
    away = [folded(x) for x in f["frames"]]
    names = {x[0] for x in f["frames"]}
    lost = [x for x in hide if x not in names] + [x for x, k in zip(fold, folds) if k not in seen and k not in ("library", "system")]
    if lost:
        raise KeyError(lost[0])
    for path_ in f["stacks"]:
        if any(f["frames"][i][0] in hide for i in path_):
            to.append(None)
            continue
        kept = [tuple(f["frames"][i]) for i in path_ if not away[i]] or [NOBODY]
        to.append(stacks.setdefault(tuple(frames.setdefault(x, len(frames)) for x in kept), len(stacks)))

    def rows(values):
        out, gone = {}, 0.0
        for s, v, e in values:
            if to[s] is None:
                gone += v
                continue
            got = out.setdefault(to[s], [0.0, 0.0])
            got[0] += v
            got[1] += e * e
        return [[s, rounded(v), rounded(math.sqrt(e))] for s, (v, e) in sorted(out.items())], rounded(gone)

    def again(w):
        values, gone = rows(w["values"])
        return {**w, "values": values, "total": rounded(max(0.0, w["total"] - gone)), "hidden": gone}
    return {**f, "frames": [list(x) for x in frames], "stacks": [list(x) for x in stacks], "widths": [again(w) for w in f["widths"]], "moments": [again(m) for m in f["moments"]]}


def error(rows) -> float:
    return math.sqrt(sum(e * e for e in rows))


def said(x) -> str:
    """A frame in a few words."""
    return x["name"] + (f" ({x['file'].rsplit('/', 1)[-1]}:{x['line']})" if x["file"] and x["line"] else "")


def biggest(f, values, by="path", most=10, find="") -> list[dict]:
    """The largest rows of one width. by path: whole ways down to an allocation; by line: the person's own innermost line that asked, whatever way led there;
    by function: everything under a function, so a caller holds what its callees do."""
    whole = sum(v for _, v, _ in values) or 1
    got = {}
    for s, v, e in values:
        p = path(f, s)
        if find and not any(find.lower() in f"{x['name']} {x['file']}".lower() for x in p):
            continue
        if by == "path":
            keys = [("path", s)]
        elif by == "line":
            own = next((x for x in reversed(p) if x["kind"] == "own" and x["line"]), p[-1])
            keys = [(own["name"], own["file"], own["line"])]
        else:
            keys = {(x["name"], x["file"]) for x in p}
        for k in keys:
            row = got.setdefault(k, {"at": p[-1], "amount": 0.0, "errors": [], "paths": 0, "path": p})
            if by == "line":
                row["at"] = own
            elif by == "function":
                row["at"] = next(x for x in p if (x["name"], x["file"]) == k)
            row["amount"] += v
            row["errors"].append(e)
            row["paths"] += 1
    out = []
    for r in sorted(got.values(), key=lambda r: -r["amount"])[:most]:
        at = r["at"]
        out.append({"name": at["name"], "file": at["file"] or None, "line": at["line"] or None, "kind": at["kind"], "amount": r["amount"], "error": rounded(error(r["errors"])), "share": r["amount"] / whole,
                    **({"path": [said(x) for x in r["path"]]} if by == "path" else {"paths": r["paths"]})})
    return out


def difference(a, b, ident) -> dict:
    """One width in two flames as one flame: every path of both, with the amounts before and after. Paths match by function and file, not by line, because a change moves lines."""
    def rows(f):
        out = {}
        for s, v, e in width(f, ident)["values"]:
            p = path(f, s)
            k = tuple((x["name"], x["file"]) for x in p)
            row = out.setdefault(k, [p, 0.0, 0.0])
            row[1] += v
            row[2] += e * e
        return out
    old, new, wa, wb = rows(a), rows(b), width(a, ident), width(b, ident)
    frames, stacks, values = {}, [], []
    for k in {**new, **old}:
        p, after, ve = new.get(k, (None, 0.0, 0.0))
        q, was, we = old.get(k, (None, 0.0, 0.0))
        stacks.append([frames.setdefault((x["name"], x["file"], x["line"], x["kind"]), len(frames)) for x in p or q])
        values.append([len(stacks) - 1, rounded(was), rounded(after), rounded(math.sqrt(ve + we))])
    return {"format": 1, "id": ident, "name": wb["name"], "unit": wb["unit"], "source": wb["source"], "before": wa["total"], "after": wb["total"],
            "frames": [list(x) for x in frames], "stacks": stacks, "values": values}


def moved(d, most=10) -> list[dict]:
    """The paths of a difference that changed most. `sure` is False when the change is inside the sampling error."""
    out = []
    for s, was, after, e in sorted(d["values"], key=lambda r: -abs(r[2] - r[1]))[:most]:
        p = [dict(zip(("name", "file", "line", "kind"), d["frames"][i])) for i in d["stacks"][s]]
        if was != after:
            out.append({"path": [said(x) for x in p], "file": p[-1]["file"] or None, "line": p[-1]["line"] or None, "before": was, "after": after, "error": e, "sure": abs(after - was) > e})
    return out


def amount(v, unit) -> str:
    """A number for a person."""
    if unit == "B":
        for name, by in (("GiB", 1 << 30), ("MiB", 1 << 20), ("KiB", 1 << 10)):
            if abs(v) >= by:
                return f"{v / by:.3g} {name}" if abs(v) < 1000 * by else f"{v / by:,.0f} {name}"
        return f"{v:.0f} B"
    if unit == "s":
        return f"{v:.3g} s" if v >= 1 else f"{v * 1e3:.3g} ms" if v >= 1e-3 else f"{v * 1e6:.3g} us"
    return f"{v:,.0f} {unit}" if unit == "allocations" else f"{v:.3g} {unit}"
