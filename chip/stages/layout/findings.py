"""A finished run in words and numbers, and a failed one in a sentence that says what to change."""
from __future__ import annotations

import re
from collections import Counter, defaultdict

MARK = re.compile(r"violation type: (?P<kind>[^\n]*)\n\s*srcs: (?P<srcs>[^\n]*)\n(?:\s*comment[^\n]*\n)?\s*bbox = \((?P<x1>[-\d.]+), (?P<y1>[-\d.]+)\) - \((?P<x2>[-\d.]+), (?P<y2>[-\d.]+)\) on Layer (?P<layer>\S+)")
WORDS = {"Short": "Two different wires touch", "Metal Spacing": "Two pieces of metal are too close", "Min Area": "A piece of metal is too small", "Cut Spacing": "Two vias are too close", "Min Width": "A wire is too narrow",
         "EOL Spacing": "The end of a wire is too close to other metal", "Off Grid": "A shape isn't on the process's grid", "Min Step": "An edge of a shape is too short", "NS Metal": "Two pieces of metal touch on too short a length",
         "Recheck": "A place the router left unchecked"}


def count(n, one, many=None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def rounded(v, digits=1):
    return round(v) if abs(v) >= 1000 else round(v, digits)


def marks(text) -> list[dict]:
    """What OpenROAD's router reports about its own wires, with the place of each in µm."""
    return [{"rule": m["kind"], "text": f"{WORDS.get(m['kind'], m['kind'])} on {m['layer']}: {', '.join(dict.fromkeys(x.split(':', 1)[-1] for x in m['srcs'].split()))}", "layer": m["layer"],
             "box": [float(m[k]) for k in ("x1", "y1", "x2", "y2")]} for m in MARK.finditer(text)]


def antennas(log) -> tuple[int, int] | None:
    """(nets, pins) that the last check of antennas found wrong."""
    nets, pins = re.findall(r"ANT-0002\] Found (\d+) net violations", log), re.findall(r"ANT-0001\] Found (\d+) pin violations", log)
    return (int(nets[-1]), int(pins[-1]) if pins else 0) if nets else None


def busiest(g, most=5) -> list[dict]:
    """The tiles whose wire tracks are fullest, and what sits there."""
    m, d = g.map, g.d
    x0, y0 = d.die[:2]
    best = sorted((i for i, v in enumerate(m["wires"]) if v), key=lambda i: -m["wires"][i])[:most]
    inside = {i: Counter() for i in best}
    for n, placed in d.cells.items():
        if g.is_idle(placed[0]):
            continue
        a, b, c, e = g.box(placed)
        t = min(m["ny"] - 1, int(((b + e) / 2 - y0) // m["h"])) * m["nx"] + min(m["nx"] - 1, int(((a + c) / 2 - x0) // m["w"]))
        if t in inside:
            inside[t][g.block_of(n)] += 1
    titles = {b["path"]: b["path"] or "the top" for b in g.blocks}
    out = []
    for i in best:
        layer = max((n for n in m["layers"] if m["layers"][n][i] is not None), key=lambda n: m["layers"][n][i], default=None)
        out.append({"x_um": round(g.um((i % m["nx"] + 0.5) * m["w"] + x0), 1), "y_um": round(g.um((i // m["nx"] + 0.5) * m["h"] + y0), 1), "wires": m["wires"][i], "density": m["density"][i],
                    "layer": layer, "layer_wires": m["layers"][layer][i] if layer else None, "blocks": [titles[b] for b, _ in inside[i].most_common(3)]})
    return out


def blocks(g) -> list[dict]:
    """Each block's cells, area and outline in the finished layout, its own cells only."""
    got = defaultdict(lambda: [0, 0.0, None])
    for n, placed in g.d.cells.items():
        if g.is_idle(placed[0]):
            continue
        r, b = got[g.block_of(n)], g.box(placed)
        r[0] += 1
        r[1] += g.area(placed[0])
        r[2] = b if r[2] is None else (min(r[2][0], b[0]), min(r[2][1], b[1]), max(r[2][2], b[2]), max(r[2][3], b[3]))
    return [{"path": b["path"], "title": b["title"], "module": b["module"], "cells": got[b["path"]][0], "area": round(got[b["path"]][1], 2), "box": [round(g.um(v), 2) for v in got[b["path"]][2] or ()]} for b in g.blocks]


WHY = (                                                                 # OpenROAD's code or words, and what they mean for whoever asked
    (r"GPL-0302|GPL-0301|GPL-0303|[Uu]tili[sz]ation.*(exceed|over|>)|DPL-0038|exceeds 100", "The cells don't fit: they need more room than the floorplan has"),
    (r"DPL-0036|DPL-0033|DPL-0044|[Dd]etailed placement failed|DPL", "The cells don't fit: OpenROAD found no legal place for each of them"),
    (r"PPL-0024|PPL-0072|number of (IO )?pins.*exceed|PPL", "The pins don't fit along the edge"),
    (r"GRT-0116|GRT-0118|GRT-0228|GRT-0119|[Cc]ongestion", "The wires don't fit: more of them are needed than there are tracks"),
    (r"PDN", "The power grid can't be made in this outline"), (r"CTS", "The clock tree can't be built"), (r"STA|ORD-2\d\d\d|not found|LinkDesign", "OpenROAD can't use the netlist as Gates wrote it"))


def why_failed(step, said) -> tuple[str, str]:
    """(what it means, what to try)."""
    means = next((w for p, w in WHY if re.search(p, said)), f"OpenROAD stopped while {step}")
    if "don't fit" in means:
        return means, "Lower utilisation, or make the design smaller." if "pins" not in means else "Lower utilisation, which makes the edge longer, or lay out a block with fewer ports."
    return means, "OpenROAD's own words are below, and openroad.log has all of them."
