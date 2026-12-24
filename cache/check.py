"""Checks memory levels against FORMAT.md:  python3 cache/check.py [ID or FILE ...]   (every chip that has some when left out)"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chips  # noqa: E402
import model  # noqa: E402

KINDS = ("cache", "scratchpad", "buffer", "tlb", "main")
SAYS = ("measured", "documented", "modelled", "unknown")
VALUES = ("count", "shared_by", "size", "line", "sector", "ways", "sets", "banks", "write", "allocate", "inclusive", "replacement", "latency", "bandwidth", "misses_in_flight", "coherent")
PLAIN = ("id", "name", "kind", "next", "about", "holds", "for", "note")
INSIDE = ("value", "unit", "kind", "source", "spread", "when", "on", "note", "by", "weak", "to", "cases")


def problems(chip):
    out, ids = [], {x.get("id") for x in chip["memory"]}
    for m in chip["memory"]:
        at = f"{chip['id']}, {m.get('id', 'a level without an id')}"
        for k in ("id", "name", "kind"):
            if not isinstance(m.get(k), str) or not m[k]:
                out.append(f"{at}: no {k}")
        if m.get("kind") not in KINDS:
            out.append(f"{at}: kind {m.get('kind')!r} is none of {', '.join(KINDS)}")
        if m.get("next") is not None and m["next"] not in ids:
            out.append(f"{at}: next, {m['next']!r}, isn't a level")
        if m.get("for") is not None and m["for"] not in ids:
            out.append(f"{at}: for, {m['for']!r}, isn't a level")
        for k, v in m.items():
            if k in PLAIN:
                continue
            if k not in VALUES:
                out.append(f"{at}: {k} isn't in the format")
            elif not isinstance(v, dict):
                out.append(f"{at}: {k} needs a kind and a source: {{\"value\": {json.dumps(v)}, \"unit\", \"kind\", \"source\"}}")
            else:
                out += [f"{at}: {k} has {x}, which the format doesn't have" for x in v if x not in INSIDE]
                if v.get("kind") not in SAYS:
                    out.append(f"{at}: {k} has kind {v.get('kind')!r}, not one of {', '.join(SAYS)}")
                if not v.get("source"):
                    out.append(f"{at}: {k} has no source")
                if (v.get("value") is None) != (v.get("kind") == "unknown"):
                    out.append(f"{at}: {k}: unknown and no value go together")
                if v.get("kind") == "measured" and not (v.get("on") and v.get("when")):
                    out.append(f"{at}: {k} is measured, so it needs on and when")
    if not out:
        try:
            model._Sim(chip["memory"], None, (), True, 8)
        except model.Refused as e:
            out.append(f"{chip['id']}: {e}")
    return out


def main(args):
    bad = 0
    for a in args or [x["id"] for x in chips.every()]:
        try:
            chip = json.loads(Path(a).read_text()) if a.endswith(".json") else chips.load(a)
        except (OSError, ValueError) as e:
            print(e)
            bad += 1
            continue
        if not chip.get("memory"):
            print(f"{a}: no memory levels")
            bad += 1
            continue
        found = problems(chip)
        bad += len(found)
        print("\n".join(found) if found else f"{chip['id']}: {len(chip['memory'])} levels, fine")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
