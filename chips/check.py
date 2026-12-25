"""Checks chip files against FORMAT.md:  python3 chips/check.py [ID or FILE ...]   (every file here when left out)"""
from __future__ import annotations

import datetime
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import book  # noqa: E402

NUM, TEXT, NONE = (int, float), str, type(None)
CHIPS = ("cpu", "gpu", "accelerator", "microcontroller", "design")
# what each thing may hold: name -> types; a name with ! must be there
CHIP = {"id!": TEXT, "name!": TEXT, "maker!": TEXT, "kind!": TEXT, "page!": (TEXT, NONE), "units!": list, "facts!": list, "curves": list, "about": TEXT, "isa": TEXT, "die": TEXT, "notes": list,
        "memory": list, "start": (dict, NONE), "cores": list, "pipeline": list, "work": list}
UNIT = {"id!": TEXT, "name!": TEXT, "parent!": (TEXT, NONE), "count!": (*NUM, NONE), "about!": TEXT, "find": TEXT}
FACT = {"unit!": (TEXT, NONE), "name!": TEXT, "value!": (*NUM, TEXT, NONE), "unit_of": (TEXT, NONE), "kind!": TEXT, "source!": TEXT, "spread": (list, NONE), "when": (TEXT, NONE), "on": (TEXT, NONE), "note": (TEXT, NONE), "instructions": list, "level": TEXT}
CURVE = {"unit!": (TEXT, NONE), "name!": TEXT, "x!": TEXT, "y!": TEXT, "points!": list, "kind!": TEXT, "source!": TEXT, "series": TEXT, "when": (TEXT, NONE), "on": (TEXT, NONE), "note": (TEXT, NONE)}


LISTS = {"memory": "memory level", "cores": "core", "pipeline": "part", "work": "work"}          # their fields are for the folders that own them
OWNERS = {"memory": "cache/check.py", "pipeline": "core/check.py"}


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
        return datetime.date.fromisoformat(x[7:] if x.startswith("before ") else x) <= datetime.date.today() + datetime.timedelta(days=1)
    except (TypeError, ValueError, AttributeError):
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
        if "level" in f and not re.fullmatch(r"\w+\.(" + "|".join(book.MEMORY) + ")", f["level"]):
            out.append(f"{at}: level is written LEVEL.FIELD, such as l2.latency, not {f['level']}")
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
    for k, what in LISTS.items():
        out += entries(doc, k, what)
    return out


def value(v, at, chip, out):
    """A value of a level or part: {"value", "unit", "kind", "source"}."""
    if v.get("kind") not in book.KINDS:
        out.append(f"{at}: kind must be one of: {', '.join(book.KINDS)}")
    if not isinstance(v.get("source"), str) or not v["source"].strip():
        out.append(f"{at} has no source")
    if (v.get("value") is None) != (v.get("kind") == "unknown"):
        out.append(f"{at}: a value of null goes with the kind unknown, and only with it")
    if isinstance(v.get("value"), float) and not number(v["value"]):
        out.append(f"{at}: the value isn't a finite number")
    if v.get("kind") == "measured":
        measured(v, chip, at, out)
    others = v.get("others", [])
    if not isinstance(others, list) or not all(isinstance(o, dict) for o in others):
        out.append(f"{at}: others must be a list of values")
        return
    for i, o in enumerate(others):
        value(o, f"{at}, other {i + 1}", chip, out)


def entries(doc, k, what):
    """What memory levels and parts of a core have in common. The folder that owns the list checks the rest."""
    out, seen = [], set()
    rows = doc.get(k, [])
    ids = {x.get("id") for x in rows if isinstance(x, dict) and isinstance(x.get("id"), str)}
    for i, x in enumerate(rows):
        if not isinstance(x, dict) or not isinstance(x.get("id"), str) or not isinstance(x.get("name"), str):
            out.append(f"{what} {i + 1} needs an id and a name")
            continue
        at, key = f"{what} {x['id']}", (x["id"], x.get("core") if k == "work" else None)
        if key in seen:
            out.append(f"{at} is there twice")
        seen.add(key)
        after = x.get("next")
        for n in after if isinstance(after, list) else [after] if after is not None else []:
            if n not in ids:
                out.append(f"{at}: there is no {n} for its next")
        for f, v in x.items():
            if isinstance(v, dict):
                value(v, f"{at}: {f}", doc, out)
            elif f in book.MEMORY or f in book.PARTS:
                out.append(f"{at}: {f} needs a kind and a source, as an object")
    return out


def owners(path, doc):
    """What the checkers of cache/ and core/ say, where those folders are here."""
    out = []
    for k, tool in OWNERS.items():
        tool = book.HERE.parent / tool
        if doc.get(k) and tool.is_file():
            r = subprocess.run([sys.executable, str(tool), str(path)], capture_output=True, text=True)
            if r.returncode:
                out += (r.stdout + r.stderr).strip().splitlines()[-60:] or [f"{tool} failed"]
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
            said = check(doc, f.stem) or owners(f.resolve(), doc)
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
            print(f"{f.name}: good. {b['units']} units, " + ", ".join(f"{n} {k}" for k, n in b["facts"].items()) + f", {len(doc.get('curves', []))} curves" + "".join(f", {b[k]} {what}" for k, what in (("levels", "memory levels"), ("parts", "parts of a core")) if b[k]))
    return bool(wrong)


if __name__ == "__main__":
    raise SystemExit(main())
