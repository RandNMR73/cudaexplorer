"""Layout checks: the routed layout as the file a factory would get (GDS), held to the process's rules, and its wiring compared with the netlist. KLayout does the work, run as a program
of its own with the process's own rule files, which are neither loaded nor copied here. docs/CHIP_LAYOUT.md says what each check covers and what it doesn't."""
from __future__ import annotations

import csv
import importlib
import json
import os
import re
import shutil
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from chipsuite import Refused, asks
from chipsuite.stages import OWN, Tool, find

from . import logic
from .words import plain, wires_of

TITLE = "Layout checks"
ORDER = 80
TOOL = "KLayout's Python package"
SHOWS = "Each place where the layout breaks a rule of the process, and whether its wiring is the same circuit as the gates."
PROVES = "The final layout file keeps the rules that were run, and the transistors and wires in it are the circuit of the netlist after routing."
PROVES_NOT = ("This is no sign-off, and it doesn't make the design ready for a factory. The rules here are a public translation of a part of the process's own. Not checked: how evenly metal is spread over the chip (density), "
              "charge on long wires (antennas: see Layout), voltage drop, wear, pads and the seal ring, and other corners.")
OPTIONS = {"transistors": {"label": "Transistor layers", "default": False, "about": "also run the rules of the transistor layers, which the rule file leaves out unless it is asked. They look inside the library's cells, which their maker has checked, "
                                                       "and take much longer"}}
PORTS = {"sky130hd": (16, 20), "asap7": (251, 0)}                       # in the layout file, a layer's kinds of shape: the marker of a port, and metal
METAL = {"sky130hd": {"li1": 67, "met1": 68, "met2": 69, "met3": 70, "met4": 71, "met5": 72}}
TURNS = {0: "r0", 1: "r180", 4: "m90", 5: "m0"}                         # as geometry.py and KLayout call them. Cells in rows have no others
LIMIT = 2 * 3600
SCRIPTS = ("def2stream.py", "klayout_drc.py", "klayout_lvs.py")
SHOWN = 300                                                             # rules with a message of their own; violations.csv has every place


def tools():
    here = next(iter((OWN / "klayout").glob("lib/python*/site-packages/klayout")), None)          # with a Python of its own: OWN/klayout/bin/python
    version = next(iter(re.findall(r"klayout-([\d.]+)\.dist-info", " ".join(p.name for p in here.parent.iterdir()))), "") if here else ""
    scripts = OWN / "lib/orfs-util"
    return [Tool("klayout", str(here) if here else None, f"KLayout {version}" if version else "", "pip install klayout, into a Python environment at ~/.local/share/chip-tools/klayout"),
            Tool("klayout scripts", str(scripts) if all((scripts / s).is_file() for s in SCRIPTS) else None, "", f"{', '.join(SCRIPTS)} of OpenROAD-flow-scripts (flow/util), in ~/.local/share/chip-tools/lib/orfs-util"),
            next((t for t in find("gates").tools() if t.name == "yosys"), Tool("yosys", None, "", "brew install yosys"))]


def of_layout(name):
    stage = find("layout")
    if stage.fault:
        raise Refused(stage.fault)
    return importlib.import_module(f"chip_stage_layout.{name}")


def run(job):
    job.design.check()
    _, layout = job.earlier("layout")
    if not (layout / "route.def").is_file():
        raise Refused("There is no finished layout of these files. Run Layout first.", asks(stage="layout"))
    return check(job, layout, job.earlier("gates")[1])


def check(job, layout, gates) -> dict:
    """Every check of the layout in this folder. The tests plant faults in a copy of one and call this."""
    record = json.loads((layout / "run.json").read_text())
    p = of_layout("process").Process(record["process"])
    p.yosys = job.tool("yosys")
    kit, out, top = p.kit, job.out, record["top"]
    python, scripts = OWN / "klayout/bin/python", Path(job.tool("klayout scripts"))
    tmp = Path(tempfile.mkdtemp(prefix="layout-check-"))
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}

    def klayout(script, *args, what):
        code, said = job.call([str(python), str(script), *map(str, args)], seconds=LIMIT, cwd=str(tmp), env=env)
        if code is None:
            raise Refused(f"{what} took over {LIMIT // 3600} hours and was stopped.")
        if code:
            raise Refused(f"{what} stopped: {' '.join(said.strip().splitlines()[-3:])[-500:]}")
        return said
    try:
        job.say("Writing the layout file…")
        gds = layout / "route.gds"                                      # only where a test put one
        if gds.is_file():
            shutil.copy(gds, out / "route.gds")
        else:
            klayout(scripts / "def2stream.py", "--design-name", top, "--in-def", layout / "route.def", "--in-files", p.path(kit.gds), "--out-file", out / "route.gds", "--tech-file", technology(p, tmp), what="Writing the layout file")
            # The last piece of a port's wire comes out as a marker only, which no factory makes into metal
            read(klayout, tmp, "metal", out / "route.gds", *PORTS[kit.name], what="Writing the ports")
        found = rules(job, p, klayout, scripts, tmp)
        job.say("Reading the layout's own names…")
        m = Map(p, layout)
        wiring = same(job, p, klayout, scripts, layout, top, m, tmp) if kit.lvs else None
        job.say("Comparing the logic with the gates…")
        logical = logic.compare(job, layout, gates, p, record, of_layout("process").gates("flow"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return told(job, record, p, layout, found, wiring, logical, m)


def read(klayout, tmp, *args, what):
    """What kl.py answers. Through a file, since what a program prints is cut when it is long, and a large layout's answer is."""
    klayout(Path(__file__).with_name("kl.py"), tmp / "answer.json", *args, what=what)
    return json.loads((tmp / "answer.json").read_text())


def technology(p, tmp) -> Path:
    """KLayout's description of the process, with the layer files where they are here: the one that comes with it names a file that only a whole run of ORFS makes, and without it the vias are lost."""
    text = p.path(p.kit.lyt).read_text()
    text = re.sub(r"\s*<lef-files>.*?</lef-files>", "", text, flags=re.S)
    escape = lambda x: str(x).replace("&", "&amp;").replace("<", "&lt;")                                    # noqa: E731
    text = text.replace("</lefdef>", "".join(f"<lef-files>{escape(p.path(f))}</lef-files>\n" for f in (p.kit.tech, p.kit.cells)) + "</lefdef>", 1)
    text = re.sub(r"<base-path>.*?</base-path>", "<base-path/>", text, flags=re.S)
    (tmp / "process.lyt").write_text(text)
    return tmp / "process.lyt"


def rules(job, p, klayout, scripts, tmp) -> dict:
    deck, all_ = p.path(p.kit.drc), job.options["transistors"]
    text = deck.read_text()
    switch = re.search(r"^FEOL = (True|False)\b", text, re.M)
    if all_ and switch and switch[1] == "False":                        # its own switch, in a copy that is deleted after the run
        deck = tmp / "deck.py"
        deck.write_text(text[:switch.start(1)] + "True" + text[switch.end(1):])
    job.say("Holding the layout to the process's rules…")
    said = klayout(scripts / "klayout_drc.py", "--deck", deck, "--in-gds", job.out / "route.gds", "--report-file", job.out / "rules.lyrdb", what="The check of the rules")
    if "Total violations" not in said:
        raise Refused(f"The check of the rules ended without a result: {said.strip()[-300:]}")
    got = read(klayout, tmp, "rules", job.out / "rules.lyrdb", job.out / "route.gds", what="Reading the report")
    got["left_out"] = bool(switch and switch[1] == "False" and not all_)
    return got


def same(job, p, klayout, scripts, layout, top, m, tmp) -> dict:
    job.say("Comparing the layout's wiring with the netlist…")
    netlist = job.out / "netlist.cdl"                                    # the routed netlist has only the cells' names: what is in each comes from the library
    routed = (layout / "route.cdl").read_text()
    if m.other:
        routed = re.sub(r"(?<!\S)\S+", lambda q: m.other.get(q[0], q[0]), routed)
    netlist.write_text(routed + "\n" + p.path(p.kit.cdl).read_text(errors="replace"))
    said = klayout(scripts / "klayout_lvs.py", "--deck", p.path(p.kit.lvs), "--in-gds", job.out / "route.gds", "--cdl-file", netlist, "--top-cell", top, "--report-file", job.out / "wiring.lvsdb", what="The comparison of the wiring")
    netlist.unlink()
    if not re.search("Netlists match|Netlists don't match", said):
        raise Refused(f"The comparison of the wiring ended without a result: {said.strip()[-300:]}")
    got = read(klayout, tmp, "same", job.out / "wiring.lvsdb", what="Reading the comparison")
    # KLayout's comparison takes no notice of the block's own ports: a wire cut between a port and its first cell would pass. So each port is asked which cells its wire reaches
    pins = [q for q in m.d.pins if q[2] != "INOUT" and q[3] in METAL[p.kit.name]]
    (tmp / "ports.json").write_text(json.dumps([[q[0], f"{METAL[p.kit.name][q[3]]}/{PORTS[p.kit.name][1]}", (q[4] + q[6]) / 2 / m.u, (q[5] + q[7]) / 2 / m.u] for q in pins]))
    reached = read(klayout, tmp, "ports", job.out / "wiring.lvsdb", tmp / "ports.json", what="Reading the ports")
    # A cell with nothing in it in the library's circuits, such as the diode against charge, is dropped by KLayout on both sides: no wire to it is compared, and the result says so
    kinds = {c[0].lower() for c in got["circuits"] if c[0]}
    idle = {*p.kit.fill, p.kit.env["TAP_CELL_NAME"]}
    empty = {n for n, c in m.d.cells.items() if c[0].lower() not in kinds and c[0] not in idle}
    lost = []
    for q in pins:
        want = {c for c, _ in m.d.nets.get(q[1], ([],))[0] if c in m.d.cells} - empty
        # A cell without inputs gives a constant: inside it, its output is power or ground itself
        constant = any("input" not in p.library.cells[m.d.cells[c][0]].pins.values() for c in want if m.d.cells[c][0] in p.library.cells)
        for name, cells in (reached["wires"].get(x, ["", []]) for x in reached["ports"].get(q[0], [None])):
            have = {m.cell(at) for at in cells}
            if have != want and not (constant and re.search(r"\b(VSS|VDD|VGND|VPWR)\b", name)):
                lost.append({"port": q[0], "net": q[1], "box": [v / m.u for v in q[4:]], "missing": sorted(want - have), "extra": sorted(str(c) for c in have - want)})
    return {**got, "match": "Netlists match" in said and not lost, "ports": len({q[0] for q in pins}), "lost": lost, "empty": len(empty), "empty_kinds": sorted({m.d.cells[n][0] for n in empty})}


def apart(names) -> dict:
    """KLayout reads a netlist without telling A from a. New spellings for the names that would become one."""
    seen, out = {n.lower() for n in names}, {}
    had = set()
    for n in names:
        if n.lower() in had:
            k = next(k for k in range(2, 10 ** 9) if f"{n}_case{k}".lower() not in seen)
            out[n] = f"{n}_case{k}"
            seen.add(out[n].lower())
        had.add(n.lower())
    return out


class Map:
    """What is at a place: the layout's own names, from the DEF."""

    def __init__(self, p, layout):
        geometry = of_layout("geometry")
        lef = geometry.lef(p.path(p.kit.tech), p.path(p.kit.cells))
        self.d = d = geometry.read(layout / "route.def", lef)
        self.u, self.at, self.boxes = d.unit, {}, {}
        for name, (cell, x, y, turn) in d.cells.items():
            w, h = (round(v * d.unit) for v in lef.cells[cell])
            self.at[x + (w if turn in (1, 4) else 0), y + (h if turn in (1, 5) else 0), TURNS.get(turn)] = name
            self.boxes[name] = (x / d.unit, y / d.unit, (x + w) / d.unit, (y + h) / d.unit)
        self.library, self.routed = set(lef.cells), {v for _, v, *_ in d.vias}
        self.other = {**apart(d.nets), **{"X" + k: "X" + v for k, v in apart(d.cells).items()}}
        self.net = {self.other.get(n, n).lower(): n for n in d.nets}

    def whose(self, cell) -> str:
        """Whose drawing a fault is in. KLayout puts "via_" before a via's name."""
        if not cell:
            return "the wires"
        return "the library's cells" if cell in self.library else "the wires" if re.sub("^via_", "", cell, flags=re.I) in {v.lower() for v in self.routed} | self.routed else "the power grid's vias"

    def cell(self, at) -> str | None:
        x, y = (round(v * self.u) for v in at[:2])
        return next((self.at[q] for q in ((x + i, y + j, at[2]) for i in (0, 1, -1) for j in (0, 1, -1)) if q in self.at), None)

    def wire(self, net) -> list | None:
        """The box around a net's wires, in µm."""
        got = [b for n, _, *b in self.d.wires if n == net]
        return [f(b[i] for b in got) / self.u for i, f in enumerate((min, min, max, max))] if got else None

    def touching(self, marks):
        """The nets whose wires touch each mark, on the layer that its rule is about."""
        side, tiles = 10 * self.u, defaultdict(list)
        for m in marks:
            b = m["at"] = [v * self.u for v in m["box"]]
            m["nets"] = []
            for i in range(int(b[0] // side), int(b[2] // side) + 1):
                for j in range(int(b[1] // side), int(b[3] // side) + 1):
                    tiles[i, j].append(m)
        for net, layer, *w in (self.d.wires if marks else ()):
            for i in range(int(w[0] // side), int(w[2] // side) + 1):
                for j in range(int(w[1] // side), int(w[3] // side) + 1):
                    for m in tiles.get((i, j), ()):
                        b = m["at"]
                        if m["layer"] in ("", layer) and w[0] <= b[2] and w[2] >= b[0] and w[1] <= b[3] and w[3] >= b[1] and net not in m["nets"]:
                            m["nets"].append(net)
        for m in marks:
            del m["at"]


def short(cell) -> str:
    return re.sub(r"^sky130_fd_sc_hd__|_ASAP7_75t_\w+$", "", cell or "", flags=re.I).lower()


def differences(wiring, m) -> list[dict]:
    """Each difference between the layout's circuit and the netlist's, as a mark: the cells first, since one wrong wire makes every net at that cell differ."""
    out = [{"rule": "PORT", "text": f"The port {x['port']} isn't joined to the cells that the netlist names" + (f": {', '.join(x['missing'][:4])} missing" if x["missing"] else "") + (f": {', '.join(x['extra'][:4])} too many" if x["extra"] else "") + ".",
            "box": x["box"], "nets": [x["net"]]} for x in wiring["lost"]]
    for d in sorted(wiring["differ"], key=lambda d: ("subcircuit", "net", "pin").index(d["kind"])):
        real = m.net.get((d["netlist"] or "").lower(), d["netlist"])
        if d["kind"] == "subcircuit":
            name = m.cell(d["at"]) if "at" in d else None
            box = m.boxes.get(name) or ([*d["at"][:2], d["at"][0] + 0.5, d["at"][1] + 0.5] if "at" in d else None)
            if d["layout"] and d["netlist"]:
                kinds = short(d["layout_cell"]) != short(d["netlist_cell"])
                text = f"{name or d['netlist']} is a {short(d['layout_cell'])} in the layout" + (f" and a {short(d['netlist_cell'])} in the netlist" if kinds else ", and isn't joined to the wires that the netlist names")
            elif d["layout"]:
                text = f"{name or 'A cell'}, a {short(d['layout_cell'])}, is in the layout, and the netlist has no such cell with those wires"
            else:
                text = f"{d['netlist'].lower()}, a {short(d['netlist_cell'])} of the netlist, isn't in the layout with those wires"
            out.append({"rule": "CELL", "text": text + ".", "box": box, "nets": []})
        elif d["kind"] == "net":
            box = d.get("box") or (m.wire(real) if real else None)
            text = (f"The wire {real} doesn't join the same things in the layout and in the netlist." if d["layout"] and d["netlist"] else
                    "A piece of wire in the layout has no counterpart in the netlist: a wire may be cut in two." if d["layout"] else f"The wire {real} of the netlist isn't in the layout as a wire of its own: it may touch another, or a cell on it differs.")
            out.append({"rule": "WIRE", "text": text, "box": box, "nets": [real] if real else []})
        else:
            out.append({"rule": "PORT", "text": f"The port {real or d['layout']} differs between the layout and the netlist.", "box": None, "nets": []})
    return out


def told(job, record, p, layout, found, wiring, logical, m) -> dict:
    out, kit = job.out, p.kit
    about = dict(found["rules"])
    kl = next((t.version for t in tools() if t.name == "klayout"), "KLayout")
    marks = [{"rule": r, "text": plain(r, about[r])[0] + ".", "box": b, "layer": wires_of(r), "cell": c} for r, c, b in found["found"]]
    whose = {c: m.whose(c) for c in {x["cell"] for x in marks}}
    for x in marks:
        x["whose"] = whose[x["cell"]]
    m.touching(marks)
    for x in marks:
        if not x["cell"] and not x["nets"]:
            x["whose"] = "the space between cells"
    differ = differences(wiring, m) if wiring and not wiring["match"] else []
    if wiring and not wiring["match"] and not differ:
        differ = [{"rule": "CIRCUIT", "text": "The layout's circuit isn't the netlist's. KLayout doesn't name a single place: wiring.lvsdb has all it says.", "box": None, "nets": []}]
    n = found["count"]
    per = Counter(r for r, *_ in found["found"])
    place = lambda b: f" At {b[0]:g}, {b[1]:g} µm" if b else ""                                                # noqa: E731
    messages = [{"level": "error", "code": x["rule"], "text": x["text"] + place(x["box"]) + ("." if x["box"] else ""), **({"more": f"In the layout around {', '.join(x['nets'][:4])}."} if x["nets"] else {})} for x in differ[:100]]
    first = {}
    for x in marks:
        first.setdefault(x["rule"], x)
    for r, c in per.most_common(SHOWN):
        x = first[r]
        inside = f", in {x['whose']}" if x["cell"] else ""
        messages.append({"level": "error", "code": r, "text": f"{x['text']}{place(x['box'])}{inside}" + (f", and in {c - 1:,} more {'place' if c == 2 else 'places'}." if c > 1 else "."),
                         **({"more": f"The wires there: {', '.join(x['nets'][:4])}."} if x["nets"] else {})})
    if logical["status"] == "fail":
        some = ", ".join(logical["open"][:6])
        messages.insert(0, {"level": "error", "code": "LOGIC", "text": f"The routed netlist isn't shown to compute what the gates did: {len(logical['open'])} of {logical['compared']} signals can differ, such as {some}. Nothing in a layout should change the logic."})
    ran = len(found["rules"])
    basis = f"{kit.name}'s rule file in OpenROAD-flow-scripts, {kl}"
    numbers = [{"name": "Rules checked", "value": ran, "unit": "", "source": "counted"}, {"name": "Places that break one", "value": n, "unit": "", "source": "counted"}]
    if wiring:
        numbers += [{"name": "Kinds of cell compared, transistor by transistor", "value": sum(c[0] != record["top"] for c in wiring["circuits"]), "unit": "", "source": "counted"},
                    {"name": "Ports followed to their cells", "value": wiring["ports"], "unit": "", "source": "counted"},
                    {"name": "Differences from the netlist", "value": len(differ), "unit": "", "source": "counted"}]
    if logical["compared"]:
        numbers.append({"name": "Signals with the same logic as the gates", "value": logical["compared"] - len(logical["open"]) if logical["status"] == "fail" else logical["compared"], "unit": f"of {logical['compared']:,}", "source": "proven"})
    row = lambda name, result, what, leaves: [name, result, what, leaves]                                        # noqa: E731
    tables = [{"title": "What was checked", "columns": ["Check", "Result", "What it covers", "What it leaves out"], "source": "counted", "rows": [
        row("Rules of the process", f"{n:,} broken" if n else "None broken", f"{ran} rules on widths, distances, areas and overlaps" + (" of metal and vias, and the drawing grid" if found["left_out"] else ""),
            ("The transistor layers: the rule file skips them unless Transistor layers is on (transistors=true). " if found["left_out"] else "") + "Density, antennas, pads, seal ring"),
        row("Layout against netlist", ("The same circuit" if wiring["match"] else "Not the same") if wiring else "Not run", "Transistors and wires read back from the shapes, against the netlist after routing and the library's own circuits, and every port's wire" if wiring else
            f"Nothing: there are no files for it for {kit.name}", "Where power comes in, resistance and capacitance, and whether a wire is thick enough"),
        row("Logic after routing", {"pass": "The same as the gates", "fail": "Not shown to be the same", "unknown": "Not settled"}[logical["status"]], "Every register's and output's next value, by proof", "Which clock each register gets, and all timing")]}]
    if per:
        tables.append({"title": "By rule", "columns": ["Rule", "In plain words", "Places", "In"], "source": "counted",
                       "rows": [[r, plain(r, about[r])[0], c, ", ".join(dict.fromkeys(x["whose"] for x in marks if x["rule"] == r))] for r, c in per.most_common()]})
    with open(out / "violations.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["check", "rule", "text", "x1_um", "y1_um", "x2_um", "y2_um", "inside_cell", "nets"])
        for kind, items in (("wiring", differ), ("rules", marks)):
            for x in items:
                w.writerow([kind, x["rule"], x["text"], *(x["box"] or [""] * 4), x.get("cell") or "", " ".join(x["nets"])])
    caveats = []
    if wiring and wiring["empty"]:
        caveats.append(f"The wires to {wiring['empty']:,} cells weren't compared, since the library's circuits have nothing in them: {', '.join(map(short, wiring['empty_kinds']))}.")
    if n > len(marks):
        caveats.append(f"Only the first {len(marks):,} places are listed.")
    if not wiring:
        caveats.append(f"Whether the layout's wiring is the netlist's circuit wasn't checked: OpenROAD-flow-scripts has no files for that for {kit.name}. So this isn't a pass, whatever the rules say.")
    if not record["real"]:
        caveats.append(f"{kit.name} is a process for teaching: no factory makes it.")
    if logical["status"] == "unknown":
        caveats.append(f"Whether the routed netlist still has the gates' logic isn't settled: {logical['why']}.")
    by = Counter(x["whose"] for x in marks)
    if set(by) & {"the library's cells", "the power grid's vias"}:
        caveats.append(f"Of these places, {', '.join(f'{c:,} are in {w}' for w, c in by.most_common())}. The library's cells and the power grid's pattern come with the process's files, so another layout of this design would have the same kinds of fault. "
                       "They count all the same.")
    drawn = [o for o in json.loads((layout / "result.json").read_text())["outputs"] if re.fullmatch(r"view\.json|(draw|wires)\.\w+\.json", o["file"])] if (layout / "result.json").is_file() else []
    for o in drawn:
        if (layout / o["file"]).is_file():
            shutil.copy(layout / o["file"], out / o["file"])
    outputs = [{"file": "route.gds", "about": "The final layout: every shape on every layer, cells included"}, {"file": "rules.lyrdb", "about": "KLayout's report on the rules, which KLayout can open"},
               *([{"file": "wiring.lvsdb", "about": "KLayout's comparison with the netlist, which KLayout can open"}] if wiring else []), {"file": "violations.csv", "about": "Every fault: its rule, its place, and the wires there"}, *drawn]
    bad = n or differ or logical["status"] == "fail"
    parts = [f"{n:,} {'place breaks' if n == 1 else 'places break'} a rule of {kit.name}" if n else f"No place breaks any of the {ran} rules that were run",
             "" if not wiring else "the wiring is the netlist's circuit" if wiring["match"] else "the wiring isn't the netlist's circuit", {"pass": "the logic is still that of the gates", "fail": "the logic isn't shown to be that of the gates", "unknown": ""}[logical["status"]]]
    parts = [x for x in parts if x]
    answer = (", ".join(parts[:-1]) + ", and " + parts[-1] if len(parts) > 1 else parts[0]) + "." + (" The transistor layers weren't checked." if found["left_out"] else "")
    every = [{k: x[k] for k in ("rule", "text", "box", "nets")} for x in [*differ, *marks] if x["box"]]
    return {"status": "fail" if bad else "pass" if wiring and logical["status"] == "pass" else "unknown", "answer": answer, "messages": messages, "numbers": numbers, "tables": tables, "outputs": outputs, "caveats": caveats,
            "data": {"marks": every[:3000], "rules": {r: plain(r, a)[0] for r, a in found["rules"]}, "by_rule": dict(per), "by_owner": dict(by), "wiring": wiring and {"match": wiring["match"], "ports": wiring["ports"], "not_compared": wiring["empty"], "differ": differ[:1000]}, "logic": logical,
                     "process": record["process"], "corner": record["corner"], "basis": basis, "transistors": not found["left_out"], "layout": record["identity"]}}
