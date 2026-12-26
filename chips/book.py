"""Reads chips/*.json, one file a chip (FORMAT.md). It knows no chip by name."""
from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
KINDS = ("measured", "documented", "modelled", "unknown")
KEPT = {}               # file: (when it changed, its document)
BESIDE = ("cache/chips", "core/chips")          # other folders whose files add to a chip's lists: cache/FORMAT.md, core/FORMAT.md
LISTS = ("memory", "cores", "pipeline", "work")
MEMORY = {"count": "How many", "shared_by": "Shared by", "size": "Size", "line": "Line", "sector": "Sector", "ways": "Ways", "sets": "Sets", "banks": "Banks", "latency": "Latency", "bandwidth": "Bandwidth",
          "misses_in_flight": "Misses in flight", "write": "Writes go", "allocate": "A write that misses brings the line in", "inclusive": "Holds all that the levels above hold", "replacement": "Drops first", "coherent": "Sees other units' writes"}
PARTS = {"count": "How many", "shared_by": "Shared by", "size": "Places", "width": "Through in a cycle", "packs": "Held in one place", "latency": "Latency", "rate": "Started in a cycle by one", "late": "The number added may come later by"}


class Refused(ValueError):
    pass


def files():
    return sorted(HERE.glob("*.json"))


def read(path):
    """A file's document. One that changed since is read again, so a new fact shows without a restart."""
    at = path.stat().st_mtime_ns
    if KEPT.get(path, (None,))[0] != at:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or not all(isinstance(doc.get(k), list) for k in ("units", "facts")):
            raise ValueError("it needs lists of units and facts")
        KEPT[path] = (at, doc)
    return KEPT[path][1]


def same(x):
    return re.sub(r"[\W_]+", "_", str(x).lower()).strip("_")


def joined(doc):
    """The document with what files of the same chip in BESIDE add to its lists. Of two entries with one id, the later file's fields win."""
    out = doc
    for folder in BESIDE:
        for f in sorted((HERE.parent / folder).glob("*.json")):
            if same(f.stem) != same(doc.get("id")):
                continue
            try:
                more = json.loads(f.read_text(encoding="utf-8"))
                lists = {}
                for k in LISTS:
                    rows = {(x.get("core") if k == "work" else None, x["id"]): dict(x) for x in out.get(k, [])}
                    for x in more.get(k, []):
                        rows.setdefault((x.get("core") if k == "work" else None, x["id"]), {}).update(x)
                    if rows:
                        lists[k] = list(rows.values())
                out = {**out, **lists}
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue                                                    # that folder's own check.py says what is wrong with it
    levels = {x["id"]: x for x in out.get("memory") or []}
    return {**out, "facts": [settled(f, levels) if f.get("level") else f for f in out["facts"]]}


def settled(f, levels):
    """A fact that a memory level states too takes that level's value and source, so each number is one number on every page. What this fact had
    itself goes into its note, with how it was measured."""
    level, field = f["level"].split(".")
    v = (levels.get(level) or {}).get(field)
    if not isinstance(v, dict) or v.get("value") is None:
        return f
    one = {**told(f["name"], v)[0], **{k: f[k] for k in ("unit", "instructions") if k in f}, "level": f["level"]}
    if f.get("value") is not None and f["value"] != v["value"]:
        one["note"] = f"{one['note']} Asked another way it was {f['value']:.4g} {f.get('unit_of') or ''}: {f.get('note') or 'see ' + f['source']}".strip()
    return one


def elsewhere(f, name, short=False):
    """The chip a number is about when it isn't the one called `name`, else "". Short: up to the first comma. "Apple M4 Pro" and "Apple M4 80GB" aren't the Apple M4;
    "Apple M4, on battery" and "Apple M4 in this Mac" are. KX.elsewhere in cpu/web/shell.js is the same rule."""
    on = f.get("on") or ""
    at = on.lower().find(name.lower())
    same = at >= 0 and not re.search(r"\w$", on[:at]) and re.match(r"$|\s*[,(;]|\s+[a-z]", on[at + len(name):])
    return "" if same else on.partition(",")[0] if short else on


def told(name, v):
    """A value of a level or a part as facts: itself, then every other value there is for it."""
    if not isinstance(v, dict):
        return []
    note = " ".join(x for x in (f"By {v['by']}." if v.get("by") else "", v.get("note") or "") if x)
    x = v.get("value")
    f = {"name": name, "value": ("yes" if x else "no") if isinstance(x, bool) else x, "unit_of": v.get("unit"), "kind": v.get("kind"), "source": v.get("source") or "", "note": note}
    f.update({k: v[k] for k in ("spread", "when", "on") if v.get(k)}, **({"bound": "at least" if v.get("least") else "at most"} if v.get("least") or v.get("most") else {}))
    if v.get("weak"):
        f["weak"] = True
    return [f, *(o for x in v.get("others") or [] for o in told(name, x))]


def rows(xs, labels, names):
    out = []
    for x in xs:
        say = {**labels, **({"line": "Page"} if x.get("kind") == "tlb" else {}), **({"size": "Entries"} if x.get("kind_of") in ("predictor", "table") else {})}
        after = x.get("next")
        facts = [{**f, "of": k} for k in say if k in x for f in told(say[k], x[k])]
        for c in x.get("cases") or []:
            facts.append({**told(c.get("text"), {**c, "value": None if c.get("says") == "unknown" else c.get("says")})[0], "of": "cases"})
        out.append({"id": x["id"], "name": x.get("name", x["id"]), "about": x.get("about") or x.get("example") or "", "what": x.get("kind_of") or x.get("kind") or "", "stage": x.get("stage"),
                    "next": [names.get(n, n) for n in (after if isinstance(after, list) else [after] if after else [])], "facts": facts})
    return out


def sections(doc):
    """A chip's memory levels, and the parts of each kind of core, ready to show: [{"id", "name", "list", "rows"}]."""
    out, levels = [], doc.get("memory") or []
    if levels:
        out.append({"id": "+memory", "name": "Memory levels", "list": "memory", "rows": rows(levels, MEMORY, {x["id"]: x.get("name", x["id"]) for x in levels})})
    kinds = {c["id"]: c.get("name", c["id"]) for c in doc.get("cores") or []}
    for k, title in (("pipeline", "From fetch to retire"), ("work", "What each kind of work costs")):
        xs = doc.get(k) or []
        names = {x["id"]: x.get("name", x["id"]) for x in xs}
        for core in dict.fromkeys(x.get("core") for x in xs):
            of = kinds.get(core, core) if core is not None and len(kinds) > 1 else None
            out.append({"id": f"+{k}" + (f":{core}" if of else ""), "name": title + (f", {of}" if of else ""), "list": k, "core": core,
                        "rows": rows([x for x in xs if x.get("core") == core], {**PARTS, **({"rate": "Started in a cycle"} if k == "work" else {})}, names)})
    return out


def family(id, doc):
    """The die a chip is made from and the chips made from a die, where both files are here."""
    good, _ = every()
    link = lambda k: {"id": k, "name": good[k].get("name", k)}      # noqa: E731
    return {"die": link(doc["die"]) if doc.get("die") in good else None, "made_from_it": [link(k) for k, v in good.items() if v.get("die") == id]}


def every():
    """({id: document}, {file name: what is wrong}). A file that can't be read takes nothing else with it."""
    good, bad = {}, {}
    for f in files():
        try:
            good[f.stem] = joined(read(f))
        except (OSError, ValueError) as err:
            bad[f.name] = f"{type(err).__name__}: {err}"
    return good, bad


def brief(id, doc):
    """A chip in a line. Its facts are those of its units and of its memory levels, its core's parts and its work: some chips have only those."""
    kinds = [f.get("kind") for f in doc["facts"]] + [f.get("kind") for s in sections(doc) for r in s["rows"] for f in r["facts"]]
    return {"id": id, "name": doc.get("name", id), "maker": doc.get("maker"), "kind": doc.get("kind"), "page": doc.get("page"), "about": doc.get("about"), "units": len(doc["units"]), "levels": len(doc.get("memory") or []), "parts": len(doc.get("pipeline") or []), "facts": {k: kinds.count(k) for k in KINDS if k in kinds}}


def listing():
    good, bad = every()
    chips, dies = [k for k in good if not k.startswith("die-")], [k for k in good if k.startswith("die-")]
    order = [x for k in chips for x in (k, *(d for d in dies if d == good[k].get("die")))]          # a chip, then the die it is made from
    order = list(dict.fromkeys(order + dies))
    of = {}
    for k in chips:
        if good[k].get("die") in good:
            of.setdefault(good[k]["die"], []).append(good[k].get("name", k))
    return {"chips": [{**brief(k, good[k]), **({"die_of": of.get(k, [])} if k in dies else {})} for k in order], "broken": bad}


def find(name):
    """A chip by its id or name, or by a part of one that fits a single chip."""
    good, bad = every()
    want = re.sub(r"\W+", "", str(name).lower())
    plain = {k: {re.sub(r"\W+", "", x.lower()) for x in (k, str(v.get("name", "")))} for k, v in good.items()}
    fits = [k for k in good if want in plain[k]] or [k for k in good if want and any(want in x for x in plain[k])]
    if len(fits) != 1:
        if f"{name}.json" in bad:
            raise Refused(f"chips/{name}.json can't be read: {bad[f'{name}.json']}")
        raise Refused((f"{name} could be {', '.join(fits)}. " if fits else f"There is no chip {name}. ") + "There are: " + ", ".join(good) + ".")
    return fits[0], good[fits[0]]


def inside(doc, unit):
    """A unit's id and those of all within it."""
    out, more = [], [unit]
    while more:
        at = more.pop(0)
        if at not in out:
            out.append(at)
            more += [u["id"] for u in doc["units"] if u.get("parent") == at]
    return out


def part(doc, unit=None, kind=None, words=None):
    """The document with only the facts and curves asked for, and the units they belong to."""
    is_it = lambda x: str(unit).lower() in (str(x["id"]).lower(), str(x.get("name")).lower())        # noqa: E731
    lists = {k: doc[k] for k in ("memory", "pipeline", "work") if doc.get(k)}
    if unit:
        named = [u["id"] for u in doc["units"] if is_it(u)]
        lists = {k: v if unit.lower() == k else [x for x in v if is_it(x)] for k, v in lists.items()}
        if not named and not any(lists.values()):
            more = "".join(f" Its {what}: {', '.join(x['id'] for x in doc[k])}." for k, what in (("memory", "memory levels"), ("pipeline", "core's parts")) if doc.get(k))
            raise Refused(f"There is no unit {unit}. There are: {', '.join(u['id'] for u in doc['units'])}.{more}")
        keep = inside(doc, named[0]) if named else []
    else:
        keep = [None, *(u["id"] for u in doc["units"])]            # None: what is said of the whole chip
    if kind and kind not in KINDS:
        raise Refused(f"kind must be one of: {', '.join(KINDS)}.")
    names = {u["id"]: u["name"] for u in doc["units"]}
    ask = str(words or "").lower().split()

    def fits(f):
        text = " ".join(str(f.get(k) or "") for k in ("name", "value", "unit_of", "note", "series")).lower() + " " + names.get(f["unit"], "whole chip").lower()
        return f["unit"] in keep and (not kind or f["kind"] == kind) and all(w in text for w in ask)
    facts, curves = [f for f in doc["facts"] if fits(f)], [c for c in doc.get("curves", []) if fits(c)]
    if kind or ask:
        keep = {f["unit"] for f in facts + curves}

        def trim(x):
            """A level or part with only the values that fit, or None."""
            of = {"line": "page"} if x.get("kind") == "tlb" else {}
            says = lambda k, v: " ".join(str(y) for y in (x.get("name"), of.get(k, k), MEMORY.get(k, ""), PARTS.get(k, ""), v.get("value"), v.get("unit"), v.get("note"), v.get("by")) if y is not None).lower()     # noqa: E731
            good = {k: v for k, v in x.items() if isinstance(v, dict) and (not kind or v.get("kind") == kind) and all(w in says(k, v) for w in ask)}
            cases = [c for c in x.get("cases") or [] if (not kind or c.get("kind") == kind) and all(w in f"{x.get('name')} {c.get('text')} {c.get('says')} {c.get('note')}".lower() for w in ask)]
            return {**{k: v for k, v in x.items() if not isinstance(v, dict) and k != "cases"}, **good, **({"cases": cases} if cases else {})} if good or cases else None
        lists = {k: [y for y in map(trim, v) if y] for k, v in lists.items()}
    return {**doc, "units": [u for u in doc["units"] if u["id"] in keep], "facts": facts, "curves": curves, **lists}
