"""Checks a document of the forms a program takes (lower/FORMAT.md). Standard library only.

    python3 lower/lowering.py FILE.json
"""
from __future__ import annotations

import json
import sys

KINDS = ("source", "expanded", "tree", "graph", "ir", "machine_ir", "assembly", "machine_code", "bytecode", "microcode", "circuit", "netlist")
ORIGINS = ("emitted", "rebuilt", "recorded", "decoded", "matched", "published")
FIELDS = {"format": int, "target": dict, "subject": dict, "forms": list, "steps": list, "links": list, "missing": list}


def problems(doc) -> list[str]:
    """What is wrong with a document, in words; an empty list when it is fine."""
    if not isinstance(doc, dict):
        return ["a document is a JSON object"]
    bad = [f"{k} is missing or has the wrong type" for k, t in FIELDS.items() if not isinstance(doc.get(k), t)]
    if bad:
        return bad
    if doc["format"] != 1:
        bad.append("format must be 1")

    def need(where, d, *keys):
        gone = [k for k in keys if not isinstance(d, dict) or k not in d]
        bad.extend(f"{where}.{k} is missing" for k in gone)
        return not gone

    need("target", doc["target"], "name", "detail")
    need("subject", doc["subject"], "file", "function", "digest")
    lines, published = {}, set()
    for i, f in enumerate(doc["forms"]):
        w = f"forms[{i}]"
        if not need(w, f, "id", "title", "kind", "language", "from", "tool", "command", "text", "origin", "note"):
            continue
        if f["id"] in lines or f["from"] is not None and f["from"] not in lines:
            bad.append(f"{w}: ids are unique and a form comes after the one it was made from")
        if f["origin"] == "published":
            if f["from"] is not None and f["from"] not in published:
                bad.append(f"{w}: a published example wasn't made from this program, so it can't come from its forms")
            if not f["note"]:
                bad.append(f"{w}.note must say where a published form was copied from, and which version")
            published.add(f["id"])
        elif (f["from"] is None) != (f["kind"] == "source"):
            bad.append(f"{w}: the source, and only the source, was made from nothing")
        if f["kind"] not in KINDS:
            bad.append(f"{w}.kind {f['kind']!r} is unknown")
        if f["origin"] not in ORIGINS:
            bad.append(f"{w}.origin must be one of {', '.join(ORIGINS)}")
        if not isinstance(f["text"], str) or not f["text"].strip():
            bad.append(f"{w} has no text: a form that can't be shown goes in missing")
            continue
        lines[f["id"]] = len(f["text"].splitlines())
    if not lines:
        bad.append("there are no forms")
    for i, s in enumerate(doc["steps"]):
        w = f"steps[{i}]"
        if need(w, s, "form", "name", "changed", "before", "after", "seconds"):
            if s["form"] not in lines:
                bad.append(f"{w}.form must be the id of a form")
            if not isinstance(s["changed"], bool):
                bad.append(f"{w}.changed must be true or false")
            elif None not in (s["before"], s["after"]) and s["changed"] == (s["before"] == s["after"]):
                bad.append(f"{w}: changed doesn't agree with before and after")
    for i, k in enumerate(doc["links"]):
        w = f"links[{i}]"
        if need(w, k, "from", "to", "origin", "pairs"):
            if k["origin"] not in ORIGINS:
                bad.append(f"{w}.origin must be one of {', '.join(ORIGINS)}")
            if k["from"] not in lines or k["to"] not in lines:
                bad.append(f"{w}: from and to must be ids of forms")
                continue
            for p in k["pairs"]:
                try:
                    (a, b), (c, d) = p
                    fine = 1 <= a <= b <= lines[k["from"]] and 1 <= c <= d <= lines[k["to"]]
                except (TypeError, ValueError):
                    fine = False
                if not fine:
                    bad.append(f"{w}: {p!r} isn't a pair of line ranges inside the two forms")
                    break
    for i, m in enumerate(doc["missing"]):
        if need(f"missing[{i}]", m, "title", "why", "how"):
            if not (m["title"] and m["why"]):
                bad.append(f"missing[{i}] needs a title and a reason")
            if m.get("after") is not None and m["after"] not in lines:
                bad.append(f"missing[{i}].after must be the id of a form")
    return bad


if __name__ == "__main__":
    found = problems(json.load(open(sys.argv[1], encoding="utf-8")))
    print("\n".join(found) or "ok")
    raise SystemExit(bool(found))
