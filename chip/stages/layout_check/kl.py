"""Reads KLayout's two reports and writes them as JSON into the file ANSWER: what a program prints is cut when it is long. Run by KLayout's own Python, never loaded by the explorer:

    python kl.py ANSWER rules REPORT.lyrdb LAYOUT.gds      each place that breaks a rule, in µm of the whole layout
    python kl.py ANSWER same REPORT.lvsdb                  what differs between the layout's circuit and the netlist's
    python kl.py ANSWER ports REPORT.lvsdb PORTS.json      the cells that each port of the layout is joined to
    python kl.py ANSWER metal LAYOUT.gds FROM TO           gives each port its metal: copies the shapes of datatype FROM, a marker, to datatype TO of the same layer
"""
import json
import sys

import klayout.db as db
import klayout.rdb as rdb

MOST = 20000                                                            # places


def shape(v):
    """The box of a reported shape."""
    for kind in ("polygon", "box", "edge", "edge_pair", "path", "text"):
        if getattr(v, f"is_{kind}")():
            return getattr(v, kind)().bbox()
    return None


def rules(report, gds):
    r = rdb.ReportDatabase("")
    r.load(report)
    layout = db.Layout()
    layout.read(gds)
    top = layout.top_cell()
    where = {}

    def placed(name):
        """Every place of a cell in the whole layout: KLayout gives a fault inside a cell once, in the cell's own terms."""
        if name not in where:
            cell = layout.cell(name)
            if cell is None or cell.cell_index() == top.cell_index():
                where[name] = [db.DCplxTrans()]
            else:
                it = db.RecursiveInstanceIterator(layout, top)
                it.targets = [cell.cell_index()]
                found = []
                while not it.at_end():
                    found.append(it.dtrans() * db.DCplxTrans(it.current_inst_element().specific_cplx_trans(), layout.dbu))
                    it.next()
                where[name] = found
        return where[name]
    names = {c.rdb_id(): (c.name(), c.description) for c in r.each_category()}
    out, count = [], 0
    for item in r.each_item():
        boxes = [b for b in (shape(v) for v in item.each_value()) if b is not None]
        cell = r.cell_by_id(item.cell_id()).name()
        box = boxes[0] if boxes else db.DBox()
        for b in boxes[1:]:
            box += b
        spots = placed(cell)
        count += len(spots)
        for t in spots[:max(0, MOST - len(out))]:
            b = box.transformed(t)
            out.append([names[item.category_id()][0], None if cell == top.name else cell, [round(x, 4) for x in (b.left, b.bottom, b.right, b.top)]])
    return {"rules": sorted(names.values()), "count": count, "found": out}


def place(sub):
    """Where a cell's own origin is, in µm, and how it is turned: two cells can share an origin, one the mirror of the other."""
    return [round(sub.trans.disp.x, 4), round(sub.trans.disp.y, 4), str(sub.trans.s_trans()).split()[0]]


def same(report):
    vs = db.LayoutVsSchematic()
    vs.read(report)
    x = vs.xref()
    circuits, differ = [], []
    top = next(iter(vs.netlist().each_circuit_top_down()), None)
    for pair in x.each_circuit_pair():
        a, b = pair.first(), pair.second()
        circuits.append([a.name if a else None, b.name if b else None, str(pair.status())])
        if not a or not top or a.name != top.name:
            continue
        for kind in ("net", "pin", "subcircuit"):
            for p in getattr(x, f"each_{kind}_pair")(pair):
                if str(p.status()) in ("Match", "MatchWithWarning"):
                    continue
                one, two = p.first(), p.second()
                got = {"kind": kind, "layout": one.expanded_name() if one else None, "netlist": two.expanded_name() if two else None}
                if kind == "subcircuit":
                    for side, s in (("layout_cell", one), ("netlist_cell", two)):
                        got[side] = s.circuit_ref().name if s else None
                    if one:
                        got["at"] = place(one)
                if kind == "net" and one:
                    box = db.DBox()
                    for layer in vs.layer_indexes():
                        to = db.Shapes()
                        vs.shapes_of_net(one, layer, True, to)
                        for s in to.each():
                            box += s.bbox().to_dtype(vs.internal_layout().dbu)
                    if not box.empty():
                        got["box"] = [round(v, 4) for v in (box.left, box.bottom, box.right, box.top)]
                differ.append(got)
    return {"circuits": circuits, "differ": differ}


def ports(report, wanted):
    """{"ports": {name: [wire or null]}, "wires": {wire: [its name, the places of its cells]}} for the ports, each as [name, layer/datatype, x, y] in µm. A wire is listed once however
    many ports it has: every output that is always 0 is the ground wire, which reaches every cell."""
    vs = db.LayoutVsSchematic()
    vs.read(report)
    index = {str(vs.layer_info(i)): i for i in vs.layer_indexes()}
    out, wires = {}, {}
    for name, layer, x, y in json.load(open(wanted)):
        net = vs.probe_net(vs.layer_by_index(index[layer]), db.DPoint(x, y)) if layer in index else None
        at = None if net is None else f"{net.circuit().name}/{net.cluster_id}"
        out.setdefault(name, []).append(at)
        if at and at not in wires:
            wires[at] = [net.expanded_name(), [place(p.subcircuit()) for p in net.each_subcircuit_pin()]]
    return {"ports": out, "wires": wires}


def metal(file, marker, real):
    layout = db.Layout()
    layout.read(file)
    top, n = layout.top_cell(), 0
    for info in layout.layer_infos():
        if info.datatype == int(marker):
            shapes = top.shapes(layout.layer(info))
            for s in shapes.each():
                if not s.is_text():
                    top.shapes(layout.layer(info.layer, int(real))).insert(s)
                    n += 1
    layout.write(file)
    return n


if __name__ == "__main__":
    answer = {"rules": rules, "same": same, "ports": ports, "metal": metal}[sys.argv[2]](*sys.argv[3:])
    with open(sys.argv[1], "w") as f:
        json.dump(answer, f)
