"""Checks pipelines against FORMAT.md:  python3 core/check.py [ID or FILE ...]   (every chip that has one when left out)"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chips  # noqa: E402

STAGES = ("front", "middle", "back", "end")
KINDS = ("width", "queue", "unit", "predictor", "table", "rule")
SAYS = ("measured", "documented", "modelled", "unknown")
MOMENTS = ("fetched", "decoded", "renamed", "issued", "done", "retired", "written")
VALUES = ("count", "shared_by", "size", "width", "packs", "latency", "rate", "jumps")
WAYS = (None, "data", "address")
PLAIN = ("id", "core", "stage", "name", "kind_of", "takes", "next", "within", "about", "held", "order", "per", "file", "cases", "saves", "whole", "note")
INSIDE = ("value", "unit", "kind", "source", "spread", "when", "on", "note", "by", "least", "most", "weak", "others", "curve")
RULED = ("joined", "removed", "kept", "unknown")


def value(at, v, curves):
    if not isinstance(v, dict):
        return [f"{at} needs a kind and a source: {{\"value\": {json.dumps(v)}, \"unit\", \"kind\", \"source\"}}"]
    out = [f"{at} has {x}, which the format doesn't have" for x in v if x not in INSIDE]
    if v.get("kind") not in SAYS:
        out.append(f"{at} has kind {v.get('kind')!r}, not one of {', '.join(SAYS)}")
    if not v.get("source"):
        out.append(f"{at} has no source")
    if (v.get("value") is None) != (v.get("kind") == "unknown"):
        out.append(f"{at}: unknown and no value go together")
    if v.get("kind") == "unknown" and not v.get("note"):
        out.append(f"{at} is unknown, so its note says why")
    if v.get("kind") == "measured":
        if not (v.get("on") and v.get("when")):
            out.append(f"{at} is measured, so it needs on and when")
        s = v.get("spread")
        if not (isinstance(s, list) and len(s) == 2 and s[0] <= s[1]) and not v.get("note"):
            out.append(f"{at} is measured, so it needs a spread, lowest first, or a note saying why there is none")
    if v.get("curve") and v["curve"] not in curves:
        out.append(f"{at}: there is no curve named {v['curve']!r}")
    for i, o in enumerate(v.get("others", [])):
        out += value(f"{at}, other {i + 1}", o, curves)
    return out


def problems(chip):
    out, parts = [], chip["pipeline"]
    ids, cores, curves = [p.get("id") for p in parts], {c["id"] for c in chip["cores"]}, {c.get("name") for c in chip["curves"]}
    out += [f"{chip['id']}: two parts are called {i}" for i in chip.get("twice", [])]
    out += [f"{chip['id']}, core {c['id']}: order is \"in\" or left out" for c in chip["cores"] if c.get("order") not in (None, "in")]
    out += [f"{chip['id']}, core {c['id']}: rewrite is \"waits\" or left out" for c in chip["cores"] if c.get("rewrite") not in (None, "waits")]
    if chip.get("programs") not in (None, "arm64") or chip.get("programs") and not any(w["id"] == "int" for w in chip["work"]):
        out.append(f"{chip['id']}: programs is \"arm64\" or left out, and needs `work` that says what each class of instruction costs")
    known = {w["id"] for w in chip["work"]} | {"all"}
    for p in parts:
        at = f"{chip['id']}, {p.get('id', 'a part without an id')}"
        out += [f"{at}: no {k}" for k in ("id", "name", "about") if not isinstance(p.get(k), str) or not p[k]]
        if p.get("stage") not in STAGES:
            out.append(f"{at}: stage {p.get('stage')!r} is none of {', '.join(STAGES)}")
        if p.get("kind_of") not in KINDS:
            out.append(f"{at}: kind_of {p.get('kind_of')!r} is none of {', '.join(KINDS)}")
        if p.get("core") not in cores:
            out.append(f"{at}: core {p.get('core')!r} isn't in cores")
        out += [f"{at}: next, {n!r}, isn't a part" for n in p.get("next", []) if n not in ids]
        if "within" in p and p["within"] not in ids:
            out.append(f"{at}: within, {p['within']!r}, isn't a part")
        if "held" in p and not (isinstance(p["held"], list) and len(p["held"]) == 2 and all(m in MOMENTS for m in p["held"]) and MOMENTS.index(p["held"][0]) < MOMENTS.index(p["held"][1])):
            out.append(f"{at}: held is [from, until], two of {', '.join(MOMENTS)}, in that order")
        if p.get("saves") not in (None, "place", "unit"):
            out.append(f"{at}: saves is \"place\" or \"unit\"")
        if p.get("order") not in (None, "in"):
            out.append(f"{at}: order is \"in\" or left out")
        if chip["work"]:
            out += [f"{at}: takes {t!r}, which work doesn't have" for t in p.get("takes", []) if t not in known]
        for c in p.get("cases", []):
            if c.get("says") not in RULED or c.get("kind") not in SAYS or not c.get("source") or not c.get("text"):
                out.append(f"{at}: a case needs text, says ({', '.join(RULED)}), kind and source")
        for k, v in p.items():
            if k in VALUES:
                out += value(f"{at}: {k}", v, curves)
            elif k not in PLAIN:
                out.append(f"{at}: {k} isn't in the format")
    for w in chip["work"]:
        at = f"{chip['id']}, work {w.get('id')}"
        if w.get("core") not in cores:
            out.append(f"{at}: core {w.get('core')!r} isn't in cores")
        for k in ("latency", "rate", "late", "holds"):
            if k in w:
                out += value(f"{at}: {k}", w[k], curves)
        if isinstance(w.get("holds"), dict) and isinstance(w["holds"].get("value"), (int, float)) and w["holds"]["value"] <= 0:
            out.append(f"{at}: holds is a number of cycles above 0")
        for i, f in enumerate(w.get("feeds", [])):
            if not isinstance(f.get("to"), list) or not f["to"] or f.get("as") not in WAYS or [k for k in f if k not in ("to", "as", "latency", "later")]:
                out.append(f"{at}: feeds {i + 1} is {{\"to\": [classes], \"as\": \"data\" or \"address\" or left out, \"latency\", \"later\" or left out}}")
            if "later" in f:
                out += value(f"{at}: feeds {i + 1}, later", f["later"], curves)
            out += value(f"{at}: feeds {i + 1}, latency", f.get("latency"), curves)
    for c in chip["curves"]:
        at = f"{chip['id']}, curve {c.get('name')!r}"
        if c.get("part") not in ids:
            out.append(f"{at}: part {c.get('part')!r} isn't in the pipeline")
        out += [f"{at}: no {k}" for k in ("x", "y", "points", "kind", "source") if not c.get(k)]
    return out


def main(args):
    bad = 0
    for a in args or [x["id"] for x in chips.every()]:
        try:
            chip = chips.put_together([json.loads(Path(a).read_text(encoding="utf-8"))]) if a.endswith(".json") else chips.load(a)
        except (OSError, ValueError, KeyError) as e:
            print(f"{a}: {type(e).__name__}: {e}")
            bad += 1
            continue
        found = problems(chip) or ([] if chip["pipeline"] else [f"{a}: no pipeline"])
        bad += len(found)
        print("\n".join(found) if found else f"{chip['id']}: {len(chip['pipeline'])} parts, {len(chip['curves'])} curves, fine")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
