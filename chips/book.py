"""Reads chips/*.json, one file a chip (FORMAT.md). It knows no chip by name."""
from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
KINDS = ("measured", "documented", "modelled", "unknown")
KEPT = {}               # file: (when it changed, its document)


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


def every():
    """({id: document}, {file name: what is wrong}). A file that can't be read takes nothing else with it."""
    good, bad = {}, {}
    for f in files():
        try:
            good[f.stem] = read(f)
        except (OSError, ValueError) as err:
            bad[f.name] = f"{type(err).__name__}: {err}"
    return good, bad


def brief(id, doc):
    kinds = [f.get("kind") for f in doc["facts"]]
    return {"id": id, "name": doc.get("name", id), "maker": doc.get("maker"), "kind": doc.get("kind"), "page": doc.get("page"), "about": doc.get("about"), "units": len(doc["units"]), "facts": {k: kinds.count(k) for k in KINDS if k in kinds}}


def listing():
    good, bad = every()
    return {"chips": [brief(k, v) for k, v in good.items()], "broken": bad}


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
    if unit:
        named = [u["id"] for u in doc["units"] if unit.lower() in (u["id"].lower(), u["name"].lower())]
        if not named:
            raise Refused(f"There is no unit {unit}. There are: {', '.join(u['id'] for u in doc['units'])}.")
        keep = inside(doc, named[0])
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
    return {**doc, "units": [u for u in doc["units"] if u["id"] in keep], "facts": facts, "curves": curves}
