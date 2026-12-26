"""What two files both say about one chip: the chip page's facts, and the same thing in core/chips or cache/chips, where other tools measured it.

    python3 chips/elsewhere.py [ID]         fill what the chip page doesn't know and another file does, and add what bandwidth.py measured

chips/tests/test_chips.py fails when a page says "not known" of something another file here has a value for.
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import bandwidth  # noqa: E402

# (unit, fact on the chip page): (folder, part, value, its unit there, words). A value of a part may hold others; the words pick the one from that experiment.
SAME = {("front", "Cost of a wrongly guessed branch"): ("core", "guess", "latency", "cycles", "show guess_late"),
        ("front", "Branches the predictor remembers"): ("core", "guess", "size", "outcomes", None),
        ("window", "Adds that fit"): ("core", "int", "size", "adds", None),
        ("window", "Vector adds that fit"): ("core", "fp", "size", "vector adds", None),
        ("ls", "Loads that fit in the window"): ("core", "loads", "size", "loads", None),
        ("ls", "Stores that fit in the window"): ("core", "stores", "size", "stores", None),
        ("l1d", "Ways"): ("cache", "l1d", "ways", None, None), ("l2", "Ways"): ("cache", "l2", "ways", None, None)}

LESS = {"Loads that fit in the window": 2}      # the page counts those between two loads, core/chips the two as well

BY = "python3 chips/bandwidth.py"
# facts about one core that bandwidth.py answers too, where the page's own question got no answer: the kind of core, where the data is, and what is done
ALONE = {("e_l2", "Read by one core"): ("E", "l2", "read"), ("e_l2", "Written by one core"): ("E", "l2", "write"), ("memory", "Written by one efficiency core"): ("E", "memory", "write"),
         ("memory", "Read by one efficiency core"): ("E", "memory", "read"), ("memory", "Read by one performance core"): ("P", "memory", "read"), ("memory", "Written by one performance core"): ("P", "memory", "write")}


def other(id_, folder):
    f = ROOT / f"{folder}/chips/{id_}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def found(id_, unit, name):
    """The value another file has for this fact, or None. `unit` begins with the kind of core, as p_front."""
    if (unit, name) in ALONE and len(got := bandwidth.answers(bandwidth.kept(id_)[1]).get((*ALONE[unit, name], 1), {}).get("cycles", ())) >= 5:
        return {"value": round(statistics.median(got), 2), "unit": "bytes/cycle", "kind": "measured", "source": BY, "spread": [round(got[0], 2), round(got[-1], 2)], **days(id_, ALONE[unit, name]),
                "note": f"In order, over {size(ALONE[unit, name])} of its own: the middle one of {len(got)} samples. Cycles are that core's own."}
    kind, _, rest = unit.partition("_")
    if (rest, name) not in SAME:
        return None
    folder, part, key, _, pick = SAME[rest, name]
    v = next((p.get(key) for p in other(id_, folder).get("pipeline" if folder == "core" else "memory", []) if p.get("id") == f"{kind}_{part}"), None)
    if v and pick:
        v = next((x for x in (v, *v.get("others", [])) if pick in x.get("source", "")), None)
    return v


def size(key):
    n = bandwidth.SIZES[key[0]][key[1]]
    return f"{n >> 20} MB" if n >= 1 << 20 else f"{n >> 10} KB"


def days(id_, key):
    return {"when": bandwidth.answers(bandwidth.kept(id_)[1])[(*key, 1)]["when"], "on": json.loads((HERE / f"{id_}.json").read_text(encoding="utf-8"))["name"]}


def taken(f):
    """Whether this fact isn't the page's own: not known, or copied from another file here."""
    return f["kind"] == "unknown" or f["source"].startswith(("python3 core/measure.py", "python3 cache/measure.py", BY))


def contradictions(doc):
    """The facts this page calls unknown and another file knows, and those it copied that have changed there."""
    out = []
    for f in doc["facts"]:
        v = found(doc["id"], f["unit"] or "", f["name"]) if taken(f) else None
        if v and v.get("value") is not None and (f["value"] is None or f["value"] != v["value"] - LESS.get(f["name"], 0)):
            out.append(f"{f['unit']}, {f['name']}: {'not known' if f['value'] is None else f['value']} here, and {v['value']} in another file ({v['source']})")
    return out


def fill(doc):
    """Puts in what other files know. What was measured for the page itself stays."""
    for f in doc["facts"]:
        v = found(doc["id"], f["unit"] or "", f["name"]) if taken(f) else None
        if not v:
            continue
        folder, _, _, unit_of, _ = SAME.get((f["unit"].partition("_")[2], f["name"]), ("chips", None, None, "bytes/cycle", None))
        if v.get("value") is None:                          # not known there either, and it says what was tried
            f["note"], f["source"] = v.get("note") or v["source"], f"{folder}/chips/{doc['id']}.json"
            continue
        less = LESS.get(f["name"], 0)
        note = ((f"By {v['by']}. " if v.get("by") else "") + ("At least this many. " if v.get("least") else "") + (v.get("note") or "")).strip()
        head = {k: f[k] for k in ("unit", "name", "level") if k in f}
        f.clear()
        f.update({**head, "value": v["value"] - less, **({"unit_of": unit_of} if unit_of else {}), "kind": v["kind"], "source": v["source"],
                  **({"spread": [x - less for x in v["spread"]]} if v.get("spread") else {}), **{k: v[k] for k in ("when", "on") if v.get(k)}, **({"note": note} if note else {})})
    return doc


WHERE = {"l1": "l1d", "l2": "l2", "memory": None}
SAYS = {"read": "Read", "write": "Written", "copy": "Copied"}


def several(doc):
    """The rows of bandwidth.py: 1 to 4 cores of a kind at once."""
    _, samples = bandwidth.kept(doc["id"])
    rows = []
    for (core, where, what, n), a in sorted(bandwidth.answers(samples).items(), key=lambda kv: (kv[0][0] == "E", kv[0][1], bandwidth.WHAT.index(kv[0][2]), kv[0][3])):
        kind = "" if WHERE[where] else {"P": "performance ", "E": "efficiency "}[core]
        rows.append({"unit": f"{core.lower()}_{WHERE[where]}" if WHERE[where] else "memory",
                     "name": f"{SAYS[what]} by {n} {kind}core{'s at once' * (n > 1)}", "value": round(a["gbs"], 1), "unit_of": "GB/s", "kind": "measured",
                     "source": BY, "spread": [round(a["low"], 1), round(a["gbs"], 1)], "when": a["when"], "on": doc["name"],
                     "note": ("All of them together, each with" if n > 1 else "With") + f" {size((core, where))} of its own, in order. The best of {a['n']} samples; the middle one is {a['middle']:.1f}. {a['cycle']:.1f} bytes in a cycle of {'each' if n > 1 else 'that'} core."
                             + (" A copy counts each byte once read and once written." if what == "copy" else "") + (f" The Mac was busy: load {a['busy']:.0f}." if a["busy"] > 8 else "")})
    if rows:
        doc["facts"] = [f for f in doc["facts"] if f["source"] != BY or (f["unit"], f["name"]) in ALONE]
        for r in rows:                                      # after the last fact of its unit, so that the file keeps its order
            at = max((i for i, f in enumerate(doc["facts"]) if f["unit"] == r["unit"]), default=len(doc["facts"]) - 1)
            doc["facts"].insert(at + 1, r)
    return doc


def save(path, doc, was):
    """The file as measure_mac.py writes it: one line a fact."""
    def one(rows):
        return "[\n" + ",\n".join("  " + json.dumps(r, ensure_ascii=False) for r in rows) + "\n ]"
    text = path.read_text(encoding="utf-8")
    if text.count(one(was)) != 1:
        raise SystemExit(f"{path} isn't laid out as measure_mac.py writes it, so its facts can't be replaced in place.")
    path.write_text(text.replace(one(was), one(doc["facts"])), encoding="utf-8")


def main(id_="apple_m3"):
    path = HERE / f"{id_}.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    was = [dict(f) for f in doc["facts"]]
    several(fill(doc))
    save(path, doc, was)
    print(f"{path.relative_to(ROOT)}: {len(doc['facts'])} facts, {sum(f['kind'] == 'unknown' for f in doc['facts'])} not known")


if __name__ == "__main__":
    main(*sys.argv[1:])
