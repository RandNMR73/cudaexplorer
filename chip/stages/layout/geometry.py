"""Reads what a layout is made of: LEF for the shapes of cells, layers and vias, DEF for where they are. Only what the drawing and the counts need. All lengths are whole numbers in the
DEF's own unit, `Def.unit` of them to a micrometre."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

TURN = {"N": 0, "S": 1, "E": 2, "W": 3, "FN": 4, "FS": 5, "FE": 6, "FW": 7}


@dataclass
class Lef:
    """`cells` is {name: (width, height)} in µm. `layers` has the metals in their order: {name: (its direction, H or V, and its width in µm)}. `vias` is {name: {layer: [box in µm]}}."""
    cells: dict = field(default_factory=dict)
    layers: dict = field(default_factory=dict)
    vias: dict = field(default_factory=dict)


def lef(*files) -> Lef:
    out = Lef()
    for file in files:
        at = kind = layer = None
        for line in lines(file):
            w = line.split("#")[0].split()
            if not w:
                continue
            if at is None:
                if w[0] in ("LAYER", "MACRO", "VIA") and len(w) > 1:
                    kind, at, layer = w[0], w[1], None
                    if kind == "LAYER":
                        found = {}
                    elif kind == "VIA":
                        out.vias[at] = {}
                elif w[0] in ("VIARULE", "SITE", "NONDEFAULTRULE", "PROPERTYDEFINITIONS", "SPACING", "UNITS") and w[-1] != ";":
                    kind, at = w[0], w[1] if w[0] in ("VIARULE", "SITE", "NONDEFAULTRULE") else w[0]
                continue
            if w[0] == "END" and len(w) > 1 and w[1] == at:
                if kind == "LAYER" and found.get("TYPE") == "ROUTING" and "WIDTH" in found:
                    out.layers[at] = (found.get("DIRECTION", "H")[0], float(found["WIDTH"]))
                at = None
            elif kind == "LAYER" and w[0] in ("TYPE", "DIRECTION", "WIDTH") and len(w) > 1:
                found.setdefault(w[0], w[1])
            elif kind == "MACRO" and w[0] == "SIZE":
                out.cells[at] = (float(w[1]), float(w[3]))
            elif kind == "VIA" and w[0] == "LAYER":
                layer = out.vias[at].setdefault(w[1], [])
            elif kind == "VIA" and w[0] == "RECT" and layer is not None:
                layer.append(tuple(float(x) for x in [x for x in w if re.fullmatch(r"-?[\d.]+", x)][:4]))
    return out


@dataclass
class Def:
    unit: int = 1000
    die: tuple = (0, 0, 0, 0)
    rows: list = field(default_factory=list)                            # (x, y, width of all its sites is x step times count, sites)
    tracks: dict = field(default_factory=lambda: defaultdict(list))     # layer: (X or Y, first, count, step)
    cells: dict = field(default_factory=dict)                           # name: (cell, x, y, turn)
    pins: list = field(default_factory=list)                            # (name, net, direction, layer, x1, y1, x2, y2)
    power: list = field(default_factory=list)                           # (net, layer, x1, y1, x2, y2)
    nets: dict = field(default_factory=dict)                            # name: ([(cell or PIN, pin)], use)
    wires: list = field(default_factory=list)                           # (net, layer, x1, y1, x2, y2): the metal, with its width
    vias: list = field(default_factory=list)                            # (net, via, x, y)
    length: dict = field(default_factory=lambda: defaultdict(int))      # (net, layer): along its middle


def lines(file):
    with open(file, errors="replace") as f:
        yield from f


def plain(name) -> str:
    return name.replace("\\", "")


def statements(file, wanted):
    """(section, statement) of the sections in `wanted`, and ("", statement) of those outside any. Each statement without its semicolon."""
    section, parts = "", []
    for line in lines(file):
        s = line.strip()
        if not s or s[0] == "#":
            continue
        if not parts:
            m = re.match(r"(VIAS|NONDEFAULTRULES|COMPONENTS|PINS|SPECIALNETS|NETS|BLOCKAGES|FILLS|GROUPS|REGIONS|SCANCHAINS|PROPERTYDEFINITIONS|PINPROPERTIES|SLOTS|STYLES)\b(?=\s+\d+\s*;|\s*$)", s)
            if m:
                section = m[1]
                continue
            if s.startswith("END "):
                section = ""
                continue
        if section and section not in wanted:
            continue
        parts.append(s)
        if s.endswith(";"):
            yield section, " ".join(parts)[:-1].strip()
            parts = []


def read(file, tech, wires=True) -> Def:
    """A DEF file. Without `wires`, the nets are read but not the routes of the signals."""
    d, w2 = Def(), {}
    vias = {}

    def scaled(boxes):
        return [tuple(round(v * d.unit) for v in b) for b in boxes]
    for section, s in statements(file, ("VIAS", "COMPONENTS", "PINS", "SPECIALNETS", "NETS")):
        w = s.split()
        if section == "COMPONENTS":
            m = re.search(r"(?:PLACED|FIXED|COVER) \( (-?\d+) (-?\d+) \) (\w+)", s)
            if m:
                d.cells[plain(w[1])] = (w[2], int(m[1]), int(m[2]), TURN[m[3]])
        elif section == "":
            if w[0] == "UNITS":
                d.unit = int(w[3])
                w2.update({k: round(v[1] * d.unit / 2) for k, v in tech.layers.items()})
                vias.update({k: {layer: scaled(b) for layer, b in v.items()} for k, v in tech.vias.items()})
            elif w[0] == "DIEAREA":
                n = [int(x) for x in re.findall(r"-?\d+", s)]
                d.die = (min(n[::2]), min(n[1::2]), max(n[::2]), max(n[1::2]))
            elif w[0] == "ROW":
                d.rows.append((int(w[3]), int(w[4]), int(w[7]) * int(w[11]), int(w[7])))
            elif w[0] == "TRACKS":
                d.tracks[w[8]].append((w[1], int(w[2]), int(w[4]), int(w[6])))
        elif section == "VIAS":
            vias[w[1]] = made(s)
        elif section == "PINS":
            net, way = re.search(r"\+ NET (\S+)", s), re.search(r"\+ DIRECTION (\w+)", s)
            shapes = re.findall(r"\+ LAYER (\S+) (?:MASK \d+ )?\( (-?\d+) (-?\d+) \) \( (-?\d+) (-?\d+) \)|\+ (?:PLACED|FIXED|COVER) \( (-?\d+) (-?\d+) \) (\w+)", s)
            waiting = []
            for layer, *box, x, y, turn in shapes:
                if layer:
                    waiting.append((layer, *map(int, box)))
                else:
                    for one, *b in waiting:
                        d.pins.append((plain(w[1]), plain(net[1]) if net else "", way[1] if way else "", one, *turned(b, int(x), int(y), TURN[turn])))
                    waiting = []
        elif section == "SPECIALNETS":
            routes(d, plain(w[1]), w, w2, vias, True)
        else:
            head = s.split(" + ", 1)[0]
            use = re.search(r"\+ USE (\w+)", s)
            d.nets[plain(w[1])] = ([(plain(a), b) for a, b in re.findall(r"\( (\S+) (\S+) \)", head)], use[1] if use else "SIGNAL")
            if wires:
                routes(d, plain(w[1]), w, w2, vias, False)
    d.via_shapes = vias
    return d


def turned(box, x, y, turn):
    x1, y1, x2, y2 = box
    f = {0: lambda a, b: (a, b), 1: lambda a, b: (-a, -b), 2: lambda a, b: (b, -a), 3: lambda a, b: (-b, a), 4: lambda a, b: (-a, b), 5: lambda a, b: (a, -b), 6: lambda a, b: (b, a), 7: lambda a, b: (-b, -a)}[turn]
    (a, b), (c, e) = f(x1, y1), f(x2, y2)
    return x + min(a, c), y + min(b, e), x + max(a, c), y + max(b, e)


def made(s) -> dict:
    """The boxes of a via that the DEF describes by its rule: rows and columns of cuts, and how far each metal reaches past them."""
    n = lambda key, count: [int(x) for x in re.search(rf"\+ {key} ((?:-?\d+ ?){{{count}}})", s)[1].split()]                    # noqa: E731
    if "+ CUTSIZE" not in s:
        out = defaultdict(list)
        for layer, *b in re.findall(r"\+ RECT (\S+) (?:\+ MASK \d+ )?\( (-?\d+) (-?\d+) \) \( (-?\d+) (-?\d+) \)", s):
            out[layer].append(tuple(map(int, b)))
        return dict(out)
    low, cut, high = re.search(r"\+ LAYERS (\S+) (\S+) (\S+)", s).groups()
    (cx, cy), (sx, sy), (ax, ay, bx, by) = n("CUTSIZE", 2), n("CUTSPACING", 2), n("ENCLOSURE", 4)
    rows, columns = n("ROWCOL", 2) if "+ ROWCOL" in s else (1, 1)
    w, h = columns * cx + (columns - 1) * sx, rows * cy + (rows - 1) * sy
    cuts = [(-w // 2 + i * (cx + sx), -h // 2 + j * (cy + sy)) for i in range(columns) for j in range(rows)]
    return {low: [(-w // 2 - ax, -h // 2 - ay, w // 2 + ax, h // 2 + ay)], cut: [(x, y, x + cx, y + cy) for x, y in cuts], high: [(-w // 2 - bx, -h // 2 - by, w // 2 + bx, h // 2 + by)]}


def routes(d, net, w, half, vias, special):
    """One net's metal: each piece of wire as the box it covers, each patch, each via."""
    i, layer, wide, x, y, ext = 0, None, None, None, None, 0
    while i < len(w) and w[i] not in ("ROUTED", "FIXED", "COVER"):
        i += 1
    add = (lambda *box: d.power.append((net, layer, *box))) if special else (lambda *box: d.wires.append((net, layer, *box)))
    while i < len(w):
        t = w[i]
        if t in ("ROUTED", "FIXED", "COVER", "NEW"):
            layer, x, y = w[i + 1], None, None
            i += 2
            if special:
                wide = int(w[i]) // 2
                i += 1
            else:
                wide = half.get(layer, 0)
        elif t == "(":
            end = w.index(")", i)
            px, py = w[i + 1], w[i + 2]
            nx, ny = x if px == "*" else int(px), y if py == "*" else int(py)
            e = int(w[i + 3]) if end - i == 4 else None
            if x is not None:
                # a wire reaches half its width past its ends, unless the DEF gives another length. The power grid's end where they are said to
                a, b = (0, 0) if special else (wide if ext is None else ext, wide if e is None else e)
                if y == ny:
                    lo, hi = ((x - a, nx + b) if x <= nx else (nx - b, x + a))
                    add(lo, y - wide, hi, y + wide)
                else:
                    lo, hi = ((y - a, ny + b) if y <= ny else (ny - b, y + a))
                    add(x - wide, lo, x + wide, hi)
                if not special:
                    d.length[net, layer] += abs(nx - x) + abs(ny - y)
            x, y, ext = nx, ny, e
            i = end + 1
        elif t == "RECT":
            end = w.index(")", i)
            r = [int(v) for v in w[i + 2:end]]
            add(x + r[0], y + r[1], x + r[2], y + r[3])
            i = end + 1
        elif t == "+":
            if w[i + 1] != "SHAPE":
                return
            i += 3
        elif t in ("TAPER", "VIRTUAL"):
            i += 1
        elif t in ("TAPERRULE", "STYLE", "MASK"):
            i += 2
        elif t in vias:
            if special:
                for one, boxes in vias[t].items():
                    d.power.extend((net, one, x + a, y + b, x + c, y + e) for a, b, c, e in boxes if one in half)
            else:
                d.vias.append((net, t, x, y))
            layer = next((one for one in vias[t] if one != layer and one in half), layer)
            wide, ext = (0 if special else half.get(layer, 0)), None
            i += 1
        else:
            raise ValueError(f"net {net}: the DEF has {t!r}, which isn't known here")
