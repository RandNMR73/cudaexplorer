"""Puts a fault in a layout file, and reads areas back. Run by KLayout's own Python: plant.py thin|small|cut|short IN.gds OUT.gds, or plant.py xor IN.gds BOXES.json"""
import json
import sys

import klayout.db as db

what, source, other = sys.argv[1:]
layout = db.Layout()
layout.read(source)
top = layout.top_cell()
met1, met2 = layout.layer(68, 20), layout.layer(69, 20)
if what == "xor":                                                       # for each metal, the area that only one of the two has
    out = {}
    for name, number in (("met1", 68), ("met2", 69), ("met3", 70), ("met4", 71), ("met5", 72)):
        mine = db.Region([db.Box(*b) for b in json.load(open(other))[name]])
        its = db.Region()
        for cell in [top, *(layout.cell(i) for i in top.each_child_cell())]:
            if cell.name.startswith("sky130_"):
                continue
            shapes = db.Region(cell.shapes(layout.layer(number, 20)))
            if cell.cell_index() == top.cell_index():
                its += shapes
            else:
                for inst in top.each_inst():
                    if inst.cell_index == cell.cell_index():
                        for t in inst.cell_inst.each_cplx_trans():
                            its += shapes.transformed(t)
        out[name] = [(mine ^ its).area() / 1e6, its.merged().area() / 1e6]
    print(json.dumps(out))
    sys.exit()
wires = sorted(top.shapes(met2).each(), key=lambda s: -s.dbbox().height())
b = wires[0].dbbox()
if what == "thin":
    top.shapes(met1).insert(db.DBox(2, 2, 2.1, 3))
elif what == "small":
    top.shapes(met2).insert(db.DBox(2, 2, 2.2, 2.2))
elif what == "cut":
    y = (b.bottom + b.top) / 2
    left = db.Region(top.shapes(met2)) - db.Region(db.DBox(b.left - 0.01, y - 0.2, b.right + 0.01, y + 0.2).to_itype(layout.dbu))
    top.shapes(met2).clear()
    top.shapes(met2).insert(left)
elif what == "short":
    top.shapes(met2).insert(db.DBox(b.left, b.bottom + 1, b.left + 3, b.bottom + 1.3))
layout.write(other)
