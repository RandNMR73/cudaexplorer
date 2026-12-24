"""Checks chip files against FORMAT.md:  python3 chips/check.py [ID or FILE ...]   (every file here when left out)"""
from __future__ import annotations

import datetime
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import book  # noqa: E402

NUM, TEXT, NONE = (int, float), str, type(None)
CHIPS = ("cpu", "gpu", "accelerator", "microcontroller", "design")
# what each thing may hold: name -> types; a name with ! must be there
CHIP = {"id!": TEXT, "name!": TEXT, "maker!": TEXT, "kind!": TEXT, "page!": (TEXT, NONE), "units!": list, "facts!": list, "curves": list, "about": TEXT, "isa": TEXT}
UNIT = {"id!": TEXT, "name!": TEXT, "parent!": (TEXT, NONE), "count!": (*NUM, NONE), "about!": TEXT, "find": TEXT}
FACT = {"unit!": (TEXT, NONE), "name!": TEXT, "value!": (*NUM, TEXT, NONE), "unit_of": (TEXT, NONE), "kind!": TEXT, "source!": TEXT, "spread": (list, NONE), "when": (TEXT, NONE), "on": (TEXT, NONE), "note": (TEXT, NONE), "instructions": list}
CURVE = {"unit!": (TEXT, NONE), "name!": TEXT, "x!": TEXT, "y!": TEXT, "points!": list, "kind!": TEXT, "source!": TEXT, "series": TEXT, "when": (TEXT, NONE), "on": (TEXT, NONE), "note": (TEXT, NONE)}


def number(x):
    return isinstance(x, NUM) and not isinstance(x, bool) and x == x and abs(x) != float("inf")


def shape(x, spec, at, out):
    if not isinstance(x, dict):
        out.append(f"{at} must be an object")
        return False
    known, ok = {k.rstrip("!"): v for k, v in spec.items()}, True
    for k in spec:
        if k.endswith("!") and k[:-1] not in x:
            out.append(f"{at} has no {k[:-1]}")
            ok = False
    for k, v in x.items():
        if k not in known:
            out.append(f"{at} has {k}, which the format doesn't have")
        elif not isinstance(v, known[k]) or isinstance(v, bool):
            out.append(f"{at}: {k} is of the wrong type")
            ok = False
    return ok


def day(x):
    try:
        return datetime.date.fromisoformat(x) <= datetime.date.today() + datetime.timedelta(days=1)
    except (TypeError, ValueError):
        return False


def measured(f, chip, at, out):
    if not day(f.get("when")):
        out.append(f"{at} was measured, so `when` must be a day, such as 2026-12-23")
    if chip["name"].lower() not in str(f.get("on") or "").lower():
        out.append(f"{at} was measured, so `on` must name this chip, {chip['name']}")


def check(doc, stem=None):
    """What is wrong, as sentences."""
    out = []
    if not shape(doc, CHIP, "the chip", out):
        return out
    if stem and doc["id"] != stem:
        out.append(f"the id is {doc['id']} and the file is {stem}.json; they must agree")
    if doc["kind"] not in CHIPS:
        out.append(f"the chip's kind must be one of: {', '.join(CHIPS)}")
    units = {}
    for i, u in enumerate(doc["units"]):
        at = f"unit {u.get('id', i + 1)}" if isinstance(u, dict) else f"unit {i + 1}"
        if shape(u, UNIT, at, out):
            if u["id"] in units:
                out.append(f"{at} is there twice")
            units[u["id"]] = u
    for id, u in units.items():
        seen, up = {id}, u["parent"]
        while up is not None:
            if up not in units:
                out.append(f"unit {id}: there is no unit {up} for its parent")
                break
            if up in seen:
                out.append(f"unit {id} is inside itself")
                break
            seen.add(up)
            up = units[up]["parent"]
    same = Counter()
    for i, f in enumerate(doc["facts"]):
        at = f"fact {i + 1} ({f.get('name')})" if isinstance(f, dict) else f"fact {i + 1}"
        if not shape(f, FACT, at, out):
            continue
        same[f["unit"], f["name"], f["source"], f["kind"], str(f["value"])] += 1
        if f["unit"] not in (None, *units):
            out.append(f"{at}: there is no unit {f['unit']}")
        if f["kind"] not in book.KINDS:
            out.append(f"{at}: kind must be one of: {', '.join(book.KINDS)}")
        if not f["source"].strip():
            out.append(f"{at} has no source")
        if (f["value"] is None) != (f["kind"] == "unknown"):
            out.append(f"{at}: a value of null goes with the kind unknown, and only with it")
        if f["kind"] == "unknown" and not (f.get("note") or "").strip():
            out.append(f"{at}: say in `note` why it isn't known")
        if isinstance(f["value"], NUM) and not number(f["value"]):
            out.append(f"{at}: the value isn't a finite number")
        if f["kind"] == "measured":
            measured(f, doc, at, out)
            s = f.get("spread")
            if number(f["value"]) and s is None and not (f.get("note") or "").strip():
                out.append(f"{at} was measured, so it needs a spread, or a note saying why there is none")
            if s is not None and not (len(s) == 2 and all(map(number, s)) and number(f["value"]) and s[0] <= f["value"] <= s[1]):
                out.append(f"{at}: spread must be [lowest, highest] with the value between them")
        elif f.get("spread") is not None:
            out.append(f"{at} has a spread, which only goes with what was measured")
        for x in f.get("instructions", []):
            if not isinstance(x, str) or x.count("/") < 1:
                out.append(f"{at}: an instruction is written SET/ID, not {x}")
    out += [f"the fact {k[1]} of {k[0] or 'the whole chip'} is there {n} times with one source and value" for k, n in same.items() if n > 1]
    for i, c in enumerate(doc.get("curves", [])):
        at = f"curve {i + 1} ({c.get('name')})" if isinstance(c, dict) else f"curve {i + 1}"
        if not shape(c, CURVE, at, out):
            continue
        if c["unit"] not in (None, *units):
            out.append(f"{at}: there is no unit {c['unit']}")
        if c["kind"] not in book.KINDS[:3]:
            out.append(f"{at}: kind must be one of: {', '.join(book.KINDS[:3])}")
        if c["kind"] == "measured":
            measured(c, doc, at, out)
        if len(c["points"]) < 2 or not all(isinstance(p, list) and len(p) == 2 and all(map(number, p)) for p in c["points"]):
            out.append(f"{at} needs two points or more, each [x, y]")
        elif [p[0] for p in c["points"]] != sorted({p[0] for p in c["points"]}):
            out.append(f"{at}: its points must go up in x, each x once")
    return out


def links(doc, engine):
    """Instructions a fact names that the atlas doesn't have."""
    out = []
    for f in doc["facts"]:
        for x in f.get("instructions", []):
            s, _, id = x.partition("/")
            try:
                engine.page(s, id)
            except Exception as err:            # noqa: BLE001
                out.append(f"the fact {f['name']}: {x} isn't in the atlas ({err})")
    return out


def main(argv=None):
    names, wrong = (sys.argv[1:] if argv is None else argv), 0
    todo = [Path(n) if n.endswith(".json") else book.HERE / f"{n}.json" for n in names] or book.files()
    for f in todo:
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
            said = check(doc, f.stem)
        except (OSError, ValueError) as err:
            said, doc = [f"{err}"], None
        if doc and not said and any(x.get("instructions") for x in doc["facts"]):
            import cli
            said = links(doc, cli.atlas())
        wrong += bool(said)
        if said:
            print(f"{f.name}: {len(said)} wrong")
            print("".join(f"  {x}\n" for x in said[:60]), end="")
        else:
            b = book.brief(f.stem, doc)
            print(f"{f.name}: good. {b['units']} units, " + ", ".join(f"{n} {k}" for k, n in b["facts"].items()) + f", {len(doc.get('curves', []))} curves")
    return bool(wrong)


if __name__ == "__main__":
    raise SystemExit(main())
