"""What the page draws and what an agent reads of a finished run: view.json with the names and the maps, a file for each step with the place of each cell, a file for each layer with
its wires, and the same facts as two plain tables, cells.csv and nets.csv."""
from __future__ import annotations

import csv
import json
from collections import defaultdict

from . import geometry
from .owners import owners

STEPS = (("floorplan", "Floorplan"), ("place", "After placement"), ("clock", "After the clock tree"), ("route", "After routing"))
TILES = 48                                                              # along the longer side of a map, at most


class Drawing:
    """A finished run, read back from its files. `d` is the final layout."""

    def __init__(self, job, record, process, gates):
        self.job, self.record, self.p, self.out = job, record, process, job.out
        kit = process.kit
        self.lef = geometry.lef(process.path(kit.tech), process.path(kit.cells))
        self.metals = [n for n in kit.layers if n in self.lef.layers]
        self.defs = {s: geometry.read(self.out / f"{s}.def", self.lef, s == "route") for s, _ in STEPS if (self.out / f"{s}.def").is_file()}
        self.d = self.defs["route"]
        self.owner, self.blocks, self.lost = owners(gates, record["top"])
        self.added = json.loads((self.out / "added.json").read_text())
        self.idle = {*kit.fill, kit.env["TAP_CELL_NAME"]}
        self.size = {k: (round(w * self.d.unit), round(h * self.d.unit)) for k, (w, h) in self.lef.cells.items()}
        self.sinks()

    def um(self, n) -> float:
        return n / self.d.unit

    def area(self, cell) -> float:
        w, h = self.lef.cells[cell]
        return w * h

    def is_idle(self, cell) -> bool:
        return cell in self.idle

    def kind(self, cell) -> str:
        if self.is_idle(cell):
            return "idle"
        c = self.p.library.cells.get(cell)
        return "state" if c and c.kind in ("register", "latch") else "logic"

    def box(self, placed):
        cell, x, y, turn = placed
        w, h = self.size[cell]
        return (x, y, x + h, y + w) if turn in (2, 3, 6, 7) else (x, y, x + w, y + h)

    def block_of(self, name) -> str:
        """A cell's block. One the layout added is in the deepest block whose name its own begins with, as OpenROAD names it."""
        o = self.owner.get(name)
        if o:
            return o.block
        paths = {b["path"] for b in self.blocks}
        while "/" in name:
            name = name.rsplit("/", 1)[0]
            if name in paths:
                return name
        return ""

    def sinks(self):
        """Each net's ends, the one that drives it first: {net: [(cell or None, pin)]}."""
        way = {k: c.pins for k, c in self.p.library.cells.items()}
        io = {p[0]: p[2] for p in self.d.pins}
        self.ends = {}
        for net, (ends, _) in self.d.nets.items():
            drives = lambda e: io.get(e[1]) == "INPUT" if e[0] == "PIN" else e[0] in self.d.cells and way.get(self.d.cells[e[0]][0], {}).get(e[1]) == "output"      # noqa: E731
            self.ends[net] = sorted(ends, key=lambda e: not drives(e))

    # --- maps

    def grid(self):
        x1, y1, x2, y2 = self.d.die
        row = min((h for _, h in self.size.values()), default=1)
        side = max(max(x2 - x1, y2 - y1) / TILES, 4 * row)
        nx, ny = max(1, round((x2 - x1) / side)), max(1, round((y2 - y1) / side))
        return nx, ny, (x2 - x1) / nx, (y2 - y1) / ny

    def maps(self) -> dict:
        """Counted from the finished layout, tile by tile. density: the part of the tile that cells other than fillers and taps cover. Wires: how much of the tracks' length is in use,
        for each layer and for all that signals may use, out of what the power grid leaves free."""
        nx, ny, tw, th = self.grid()
        x0, y0 = self.d.die[:2]

        def spread(box, put):
            """Call put(tile, width, height) for the part of a box that is in each tile."""
            a, b, c, e = box[0] - x0, box[1] - y0, box[2] - x0, box[3] - y0
            for j in range(max(0, int(b // th)), min(ny - 1, int(e // th)) + 1):
                h = min(e, (j + 1) * th) - max(b, j * th)
                for i in range(max(0, int(a // tw)), min(nx - 1, int(c // tw)) + 1):
                    put(j * nx + i, min(c, (i + 1) * tw) - max(a, i * tw), h)
        density = {}
        for step, made in self.defs.items():
            full = [0.0] * (nx * ny)

            def cover(t, w, h):
                full[t] += w * h                                        # noqa: B023  called before the next turn
            for placed in made.cells.values():
                if not self.is_idle(placed[0]):
                    spread(self.box(placed), cover)
            density[step] = [round(v / (tw * th), 3) for v in full]
        kit = self.p.kit
        low, high = (self.metals.index(n) for n in kit.signal)
        used, free = {}, {}
        for n in self.metals[low:high + 1]:
            flat = self.lef.layers[n][0] == "H"
            tracks = [first + k * step for axis, first, count, step in self.d.tracks.get(n, []) if (axis == "Y") == flat for k in range(count)]
            along = tw if flat else th
            many = [0] * (ny if flat else nx)
            for at in tracks:
                k = int((at - (y0 if flat else x0)) // (th if flat else tw))
                if 0 <= k < len(many):
                    many[k] += 1
            free[n] = [many[t // nx if flat else t % nx] * along for t in range(nx * ny)]
            used[n] = [0.0] * (nx * ny)
            wide = self.lef.layers[n][1] * self.d.unit
            lost = [0.0] * (nx * ny)
            for _, layer, *b in self.d.power:
                length, across = (b[2] - b[0], b[3] - b[1]) if flat else (b[3] - b[1], b[2] - b[0])
                if layer != n or length < 2 * across:
                    continue
                room = 1.5 * wide                                       # a wire's middle keeps half its width and a space of about its width from the grid
                hit = [at for at in tracks if (b[1] if flat else b[0]) - room < at < (b[3] if flat else b[2]) + room]
                for at in hit:
                    spread((b[0], at, b[2], at) if flat else (at, b[1], at, b[3]), lambda t, w, h: lost.__setitem__(t, lost[t] + (w if flat else h)))
            free[n] = [max(0.0, f - x) for f, x in zip(free[n], lost)]
        for _, layer, *b in self.d.wires:
            if layer in used:
                w, h = b[2] - b[0], b[3] - b[1]
                if w != h:                                              # without the half width that a wire reaches past each end
                    k = min(w, h) / 2
                    line = (b[0] + k, b[1] + k, b[2] - k, b[1] + k) if w > h else (b[0] + k, b[1] + k, b[0] + k, b[3] - k)
                    row = used[layer]
                    spread(line, lambda t, a, c: row.__setitem__(t, row[t] + a + c))
        share = lambda a, b: [round(x / y, 3) if y else None for x, y in zip(a, b)]                          # noqa: E731
        layers = {n: share(used[n], free[n]) for n in used}
        return {"nx": nx, "ny": ny, "w": tw, "h": th, "density": density["route"], "steps": density, "layers": layers,
                "wires": share([sum(v) for v in zip(*used.values())], [sum(v) for v in zip(*free.values())])}

    # --- files

    def write(self) -> list[dict]:
        d, names = self.d, {}
        for s in self.defs.values():
            for n, placed in s.cells.items():
                if not self.is_idle(placed[0]):
                    names.setdefault(n, len(names))
        masters = sorted({c[0] for s in self.defs.values() for c in s.cells.values()})
        which = {m: i for i, m in enumerate(masters)}
        block = {b["path"]: i for i, b in enumerate(self.blocks)}
        places, whys = {}, {}
        line, why, says = [], [], {}
        for n, i in names.items():
            o, a = self.owner.get(n), self.added["added"].get(n)
            line.append(places.setdefault((o.file, o.line), len(places)) if o and o.line else -1)
            why.append(whys.setdefault((a[2], a[1]), len(whys)) if a else -1)
            if o and o.says:
                says[i] = [o.says, 1] if o.shared else [o.says]
        nets = {n: i for i, n in enumerate(d.nets)}
        pins = {p[0]: i for i, p in reversed(list(enumerate(d.pins)))}
        ends = [[-1 - pins[p] if c == "PIN" else names[c] for c, p in self.ends[n] if c in names or c == "PIN" and p in pins] for n in d.nets]
        made = []

        def put(name, about, data):
            (self.out / name).write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False))
            made.append({"file": name, "about": about, "drawing": True})
        far, vias = defaultdict(int), defaultdict(int)
        for (n, _), v in d.length.items():
            far[n] += v
        for n, *_ in d.vias:
            vias[n] += 1
        steps = []
        for s, title in STEPS:
            if s not in self.defs:
                continue
            cells, idle = [], []
            for n, (cell, x, y, turn) in self.defs[s].cells.items():
                (idle.extend((which[cell], x, y, turn)) if n not in names else cells.extend((names[n], which[cell], x, y, turn)))
            put(f"draw.{s}.json", f"{title}: where each cell is, for the drawing", {"cells": cells, "idle": idle})
            steps.append({"id": s, "title": title, "cells": len(cells) // 5, "pins": [] if s == "floorplan" else None})
        layers = []
        for n in self.metals:
            mine, cuts = defaultdict(list), defaultdict(list)
            for net, layer, *b in d.wires:
                if layer == n:
                    mine[net].append(b)
            for net, via, x, y in d.vias:
                if next((q for q in self.metals if q in d.via_shapes[via]), None) == n:
                    cuts[net].append((via, x, y))
            if not mine and not cuts and not any(q[1] == n for q in d.power):
                continue
            boxes, counts, holes, at = [], [], [], (0, 0)
            for net, bs in mine.items():
                counts += [nets[net], len(bs)]
                for a, b, c, e in bs:
                    boxes += [a - at[0], b - at[1], c - a, e - b]
                    at = a, b
            kinds = sorted({v for vs in cuts.values() for v, _, _ in vs})
            for net, vs in cuts.items():
                for v, x, y in vs:
                    holes += [nets[net], kinds.index(v), x, y]
            cut = [next(([round(q) for q in bs[0]] for layer, bs in d.via_shapes[v].items() if layer not in self.metals), [0, 0, 0, 0]) for v in kinds]
            put(f"wires.{n}.json", f"The wires on {n} and the vias up from it, for the drawing", {"nets": counts, "boxes": boxes, "vias": holes, "cuts": cut, "power": [q for p in d.power if p[1] == n for q in p[2:]]})
            layers.append({"id": n, "way": self.lef.layers[n][0], "wires": len(boxes) // 4, "um": round(self.um(sum(v for (_, q), v in d.length.items() if q == n)), 1)})
        self.map = self.maps()
        put("view.json", "Names, blocks, lines, nets and maps, for the drawing", {
            "unit": d.unit, "die": d.die, "rows": self.core(), "steps": steps, "layers": layers, "masters": [[m, *self.size[m], self.kind(m)] for m in masters], "names": list(names),
            "block": [block[self.block_of(n)] for n in names], "line": line, "why": why, "says": says, "blocks": self.blocks, "places": [list(p) for p in places],
            "whys": [list(w) for w in whys], "nets": list(nets), "clock": [i for n, i in nets.items() if d.nets[n][1] == "CLOCK"], "ends": ends, "um": [round(self.um(far[n]), 2) for n in nets], "vias": [vias[n] for n in nets], "pins": [list(p) for p in d.pins], "map": self.map})
        self.tables(made)
        return made

    def core(self):
        r = self.d.rows
        if not r:
            return list(self.d.die)
        top = min((h for m, (_, h) in self.size.items() if m in self.idle), default=0)
        return [min(x for x, *_ in r), min(q[1] for q in r), max(q[0] + q[2] for q in r), max(q[1] for q in r) + top]

    def tables(self, made):
        turns = {v: k for k, v in geometry.TURN.items()}
        with open(self.out / "cells.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["name", "cell", "x_um", "y_um", "turn", "area_um2", "block", "file", "line", "register_or_lines", "added_because"])
            for n, (cell, x, y, turn) in self.d.cells.items():
                if not self.is_idle(cell):
                    o = self.owner.get(n)
                    w.writerow([n, cell, self.um(x), self.um(y), turns[turn], round(self.area(cell), 4), self.block_of(n), o and o.file or "", o and o.line or "", o.says if o else "", self.added["added"].get(n, ["", "", ""])[2]])
        vias, on = defaultdict(int), defaultdict(dict)
        for net, *_ in self.d.vias:
            vias[net] += 1
        for (net, layer), v in self.d.length.items():
            on[net][layer] = v
        with open(self.out / "nets.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["net", "use", "length_um", "vias", "from", "to", "to_first", "layers_um"])
            for n, ends in self.ends.items():
                said = [("port " if c == "PIN" else c + "/") + p for c, p in ends]
                w.writerow([n, self.d.nets[n][1].lower(), round(self.um(sum(on[n].values())), 3), vias[n], said[0] if said else "", max(0, len(said) - 1), " ".join(said[1:7]), " ".join(f"{k}:{round(self.um(v), 3)}" for k, v in on[n].items())])
        made += [{"file": "cells.csv", "about": "Every cell: its place, area, block and source line, and why the layout added it if it did"},
                 {"file": "nets.csv", "about": "Every wire: its length, vias, layers, and what it joins"}]
