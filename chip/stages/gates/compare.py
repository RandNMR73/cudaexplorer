"""Two versions beside each other: what a change costs. Lines are matched by their text, so that one added at the top of a file doesn't move all the others."""
from __future__ import annotations

import difflib
import json
import time

from chipsuite.stages import place

ALIKE = ("aim", "flat", "memories", "reader")                           # two runs with different ones of these say nothing about the design
MOST = 30
ROWS = (("Cells", "cells", 1), ("Area µm²", "area", 1), ("… logic", "logic", 1), ("… registers", "registers", 1), ("… memories from registers", "memories", 1), ("Bits kept in registers", "bits", 1),
        ("Bits in memories left whole", "whole", 1), ("Most cells in a row", "levels", 1), ("Slowest path ns, without wires", "ps", 1000))


def shown(x) -> str:
    return "" if x is None else f"{x:,.0f}" if abs(x) >= 1000 or x == int(x) else f"{x:,.3f}" if abs(x) < 10 else f"{x:,.1f}"


def change(was, now) -> str:
    if was is None or now is None:
        return ""
    return "same" if abs(now - was) < 1e-6 else ("+" if now > was else "") + shown(round(now - was, 4))


def part(was, now) -> str:
    return f"{100 * (now - was) / was:+.1f}%" if was and now is not None and now != was else ""


def about(name, was, now) -> str:
    keys = [k for k in {**was["parameters"], **now["parameters"]} if was["parameters"].get(k) != now["parameters"].get(k)]
    return ", ".join(f"{k}={was['parameters'].get(k, 'its default')}" for k in keys) or name


def lines(was, now):
    """(now's line, was's line, [cells, area] before, and now) for lines that differ, the largest change first. A line that is new or gone has None; "" is no single line."""
    pairs, rows, done = {}, [], set()
    for f in {*was["texts"], *now["texts"]}:
        a, b = ([x.strip() for x in t["texts"].get(f, "").splitlines()] for t in (was, now))
        for tag, i, i2, j, j2 in difflib.SequenceMatcher(None, a, b, False).get_opcodes():
            if tag == "equal" or tag == "replace" and i2 - i == j2 - j:
                pairs.update({f"{f}:{i + k + 1}": f"{f}:{j + k + 1}" for k in range(i2 - i)})
    for key, x in was["lines"].items():
        to = pairs.get(key) if key else ""
        rows.append((to, key, x, now["lines"].get(to, [0, 0.0])))
        done.add(to)
    rows += [(k, None, [0, 0.0], y) for k, y in now["lines"].items() if k not in done]
    return sorted((r for r in rows if r[2] != r[3]), key=lambda r: (-abs(r[3][1] - r[2][1]), str(r[0])))


def tables(name, was, now, basis) -> list[dict]:
    rows, found, empty = [], [], {"copies": 0, "cells": 0, "area": 0}
    for label, k, scale in ROWS:
        a, b = (x.get(k) and x[k] / scale for x in (was, now))
        if a or b:
            rows.append([label, shown(a), shown(b), change(a, b), part(a, b)])
    out = [{"title": f"Before ({about(name, was, now)}) and now", "columns": ["", "Before", "Now", "Change", "In percent"], "rows": rows, "source": "estimated", "basis": basis}]
    both = {**was["blocks"], **now["blocks"]}
    for title in both:
        a, b = was["blocks"].get(title, empty), now["blocks"].get(title, empty)
        if a != b:
            found.append([title, a["copies"], b["copies"], round(a["area"], 1), round(b["area"], 1), change(a["area"], b["area"])])
    if found and len(both) > 1:
        found.sort(key=lambda r: -abs(r[4] - r[3]))
        out.append({"title": "What changed, by block", "columns": ["Block, without those inside", "Copies before", "Copies now", "Area before", "Area now", "Change"], "rows": found[:MOST], "source": "estimated", "basis": basis})
    rows = []
    for to, key, x, y in lines(was, now)[:MOST]:
        f, _, n = (to or key or "").rpartition(":")
        text = (was if to is None else now)["texts"].get(f, "").splitlines()
        at = {"text": to, "file": f, "line": int(n)} if to else f"{key}, which is gone" if to is None else "No single line"
        rows.append([at, text[int(n) - 1].strip()[:90] if n and int(n) <= len(text) else "", x[0], y[0], round(x[1], 1), round(y[1], 1), change(x[1], y[1])])
    if rows:
        out.append({"title": "What changed, by line", "columns": ["Line", "Source", "Cells before", "Cells now", "Area before", "Area now", "Change"], "rows": rows, "source": "estimated", "basis": basis})
    return out


def sentence(name, was, now) -> str:
    """What the change did, in one sentence."""
    head = about(name, was, now)
    if all(was.get(k) == now.get(k) for k in ("cells", "area", "ps", "levels", "whole", "bits")):
        return f"Nothing changed against {head}."
    said = ["the same area" if was["area"] == now["area"] else f"{change(was['area'], now['area'])} µm² ({part(was['area'], now['area'])})"]
    if was.get("ps") and now.get("ps"):
        d = now["ps"] - was["ps"]
        said.append(f"{abs(d) / 1000:.2f} ns {'slower' if d > 0 else 'faster'}" if abs(d) >= 5 else "as fast")
    if was["whole"] != now["whole"]:
        said.append(f"{change(was['whole'], now['whole'])} bits of memory")
    return f"Against {head}: {', '.join(said)}."


def history(job, now) -> list[dict]:
    try:
        got = json.loads((place(job.design, "gates") / "history.json").read_text())
    except (OSError, ValueError):
        got = []
    row = {k: now[k] for k in ("parameters", "process", "top", "options", "cells", "area", "bits", "levels", "ps", "whole")}
    if not got or {k: v for k, v in got[-1].items() if k != "when"} != row:
        got.append({**row, "when": int(time.time())})
    return got[-20:]


def earlier(got, basis):
    now = got[-1]
    alike = [x for x in reversed(got) if all(x[k] == now[k] for k in ("process", "top", "options"))]
    rows = [[time.strftime("%d %b %H:%M", time.localtime(x["when"])), ", ".join(f"{k}={v}" for k, v in x["parameters"].items()) or "as written", x["cells"], round(x["area"], 1), shown(x["levels"]),
             shown(x["ps"] and x["ps"] / 1000)] for x in alike]
    return {"title": "This block's runs, newest first", "columns": ["When", "Parameters", "Cells", "Area µm²", "Cells in a row", "Slowest path ns"], "rows": rows, "source": "estimated", "basis": basis}
