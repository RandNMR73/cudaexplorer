"""What view.js draws, as files: for each block the groups its cells fall into (a register, a line of the source, a block inside, a memory) and how they are joined; and, in a
file of its own that is read only when somebody looks closer, each gate with what it reads and drives."""
from __future__ import annotations

import json
import re
from collections import defaultdict

CLOCK = re.compile(r"(RD_|WR_)?(CLK|CLKN|CK|CP|GATE)(_N)?")
MOST = 60_000                                                           # gates of one block that are written out one by one


def group_of(v, mod, net, i):
    g = net.gates[i]
    if g.kind == "block":
        return ("block", g.name)
    if g.kind in ("macro", "memory"):
        return ("memory", next(iter(g.places)).memory if g.places else g.label)
    if g.kind in ("register", "latch"):
        return ("register", re.sub(r"\[.*", "", g.label))
    if len(g.places) == 1:
        p = next(iter(g.places))
        return ("line", f"{p.file}:{p.line}")
    return ("shared", ", ".join(f"{p.file}:{p.line}" for p in sorted(g.places, key=str)[:4]) + (" …" if len(g.places) > 4 else "") if g.places else "")


def write(out, v) -> list[dict]:
    index, made = [], []
    for n, (mod, net) in enumerate((m, x) for m, x in v.nets.items() if v.copies[m]):
        ids, groups, of = {}, [], []

        def group(kind, name):
            if (kind, name) not in ids:
                ids[(kind, name)] = len(groups)
                groups.append({"kind": kind, "name": name, "cells": 0, "area": 0.0, "at": None})
            return ids[(kind, name)]
        for i, g in enumerate(net.gates):
            k = group(*group_of(v, mod, net, i))
            of.append(k)
            groups[k]["cells"] += 1
            groups[k]["area"] = round(groups[k]["area"] + g.area, 4)
            if g.places and not groups[k]["at"]:
                p = min(g.places, key=lambda p: (p.file, p.line))
                groups[k]["at"] = [p.file, p.line]
            if g.kind == "block":
                groups[k]["opens"] = g.type
        joined, names = defaultdict(int), v.names(net)
        for b in {*net.driver, *net.inputs}:
            a = of[net.driver[b][0]] if b in net.driver else group("input", net.inputs[b][0])
            to = {of[j] for j, p, _ in net.readers.get(b, []) if p not in net.gates[j].outs} | {group("output", name) for name, _ in net.outputs.get(b, [])}
            for t in to:
                if t != a:
                    joined[(a, t)] += 1
        row = {"module": mod, "title": v.title(mod), "copies": v.copies[mod], "groups": groups, "joined": [[a, b, n_] for (a, b), n_ in sorted(joined.items())], "gates": None}
        if len(net.gates) <= MOST:
            types, index_of, rows, clocks = {}, {}, [], set()
            for i, g in enumerate(net.gates):
                ins = [(p, b) for p, bits in g.pins.items() if p not in g.outs for b in bits]
                outs = [(p, b) for p in g.outs for b in g.pins.get(p, [])]
                clocks.update(b for p, b in ins if CLOCK.fullmatch(p))
                label = g.name if g.kind == "block" else g.label
                if g.type not in types:
                    index_of[g.type] = len(types)
                    kind = "state" if g.kind in ("register", "latch") or g.kind == "memory" and not g.does else g.kind if g.kind in ("block", "macro") else "logic"
                    types[g.type] = [g.type, g.area, kind, [p for p, _ in ins], [p for p, _ in outs]]
                rows.append([index_of[g.type], of[i], [b for _, b in ins], [b for _, b in outs], *([label] if label else [])])
            used = {b for r in rows for b in (*r[2], *r[3])}
            row["gates"] = f"block{n}.json"
            (out / row["gates"]).write_text(json.dumps({"types": list(types.values()), "gates": rows, "nets": {b: v.spell(mod, *x) for b, x in names.items() if b in used},
                                                        "clocks": sorted(b for b in clocks if isinstance(b, int))}, separators=(",", ":")))
            made.append({"file": row["gates"], "about": f"Each cell of {row['title']}, with its line and what it is joined to"})
        index.append(row)
    used = sorted({g.type for net in v.nets.values() for g in net.gates if g.type in v.lib.cells})
    (out / "cells.json").write_text(json.dumps({
        "process": v.lib.process.name, "corner": v.lib.process.corner, "library": [str(f) for f in v.lib.files],
        "about": "For a later power estimate. A cell's energy for each change is in the library, by slew and load; what its wires add can't be known before they are placed.",
        "cells": {t: {"area_um2": c.area, "leakage_nW": c.leak_nw, "pins_fF": {p: round(x, 5) for p, x in c.loads.items()}} for t in used for c in [v.lib.cells[t]]}}))
    (out / "blocks.json").write_text(json.dumps(index, separators=(",", ":")))
    return [{"file": "blocks.json", "about": "What each block is made of, by register and by line, and how it is joined"},
            {"file": "cells.json", "about": "Each kind of cell used: its area, leakage and the load of its pins, from the library"}, *made]
