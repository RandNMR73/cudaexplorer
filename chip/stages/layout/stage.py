"""Layout: OpenROAD places the cells of the Gates stage and routes the wires between them. run.py runs it, geometry.py and drawing.py read what it made, findings.py puts it in words.
docs/CHIP_LAYOUT.md says what a run leaves behind, for other stages, and how far to trust it."""
from __future__ import annotations

from collections import Counter

from chipsuite import Refused, asks
from chipsuite.stages import program

from . import findings
from . import run as runs
from .drawing import Drawing
from .findings import count, rounded
from .process import Process

routed = runs.routed                                                    # what other stages call: stages.find("layout").module.routed(job)

TITLE = "Layout"
ORDER = 70
TOOL = "OpenROAD"
SHOWS = "The floorplan, where each cell sits, the clock tree, the wires, and where they are crowded."
PROVES = "OpenROAD can place these cells and join them with wires in this area, and this is one way."
PROVES_NOT = ("It isn't a chip that could be made as it is: only the router's own rules were checked here, there are no pads around it, and times are estimates for one corner. "
              "Layout checks holds it to the process's rules, as far as they are at hand.")
LARGE = 5000                                                            # cells from which a person is asked first
MEASURED = ((890, 42), (3128, 137), (12722, 450))                       # cells and seconds, sky130hd, 4 threads of an 8-core Mac. 41,491 cells weren't done after ten minutes
OPTIONS = {
    "period_ns": {"label": "Clock period, ns", "default": 0.0, "about": "how long a clock cycle should last. 0: as chip.json says"},
    "utilisation": {"label": "Filled, percent", "default": 45.0, "about": "how much of the area the cells fill at first, in percent. Less leaves the wires more room. The process is the one Gates used"},
    "large": {"label": "Large block", "default": False, "about": f"lay out a block of over {LARGE:,} cells, which takes many minutes"},
}


def tools():
    return [program("openroad", "https://github.com/The-OpenROAD-Project/OpenROAD", ("-version",))]


def run(job):
    d, o = job.design, job.options
    d.check()
    got, folder = job.earlier("gates")
    if not 1 <= o["utilisation"] <= 100:
        raise Refused("The cells can fill 1 to 100 percent of the area.", asks("utilisation", 45))
    whole = [m["name"] for m in got["data"].get("memories", []) if m["whole"]]
    if whole:
        raise Refused(f"{', '.join(whole)}: a memory that Gates left whole is a block of its own, and there is no layout of one here. Lay out a block without it, or, if it is small, have Gates build it from registers.",
                      smaller(d, got["data"], *without_memories(got["data"])))
    period = o["period_ns"] or d.period_ns
    if d.clock and not period:
        slow = max((p["ps"] for p in got["data"].get("paths", []) if "ps" in p), default=None)
        raise Refused("Which clock period is it to aim for?" + (f" Without wires the slowest path takes {slow / 1000:.2f} ns, and wires add to that." if slow else ""),
                      asks("period_ns", float(f"{slow / 500:.2g}") if slow else None, "twice the slowest path" if slow else "", always="period_ns"))
    if d.clock and not 0.001 <= period <= 1e6:
        raise Refused("The clock period should be from 0.001 to a million ns.", asks("period_ns"))
    try:
        record = runs.lay_out(job, got, folder, d.clock, period, o["utilisation"], lambda: ready(d, got["data"], o["large"]))
    except runs.Failed as err:
        return failed(job, err)
    runs.finish(job, record)
    job.say("Following each cell to its line…")
    g = Drawing(job, record, Process(record["process"]), folder)
    return told(job, record, g, g.write())


def ready(d, data, large) -> str:
    """Before OpenROAD starts: what to say beside each step. A block that takes many minutes has to be asked for."""
    cells = data["blocks"]["all"]["cells"]
    if cells <= LARGE or large:
        return f"; {cells:,} cells, usually {lasts(cells)} in all"
    anyway = asks("large", True, do=f"Lay out all {cells:,} cells")
    way = smaller(d, data, *next(((n, c) for c, n in sorted(blocks(data), reverse=True) if c <= LARGE), (None, 0)))
    raise Refused(f"This block has {cells:,} cells, and laying it out takes {lasts(cells)}, with half of this computer's cores busy. It can be stopped at any time, but then nothing is kept.",
                  {**way, "other": anyway} if "value" in way else anyway)


def lasts(cells) -> str:
    """Roughly how long OpenROAD takes, from the runs that were timed."""
    most, took = MEASURED[-1]
    if cells > most:
        return f"over ten minutes, perhaps {round(cells * took / most / 60 / 5) * 5 or 5}"
    (a, s), (b, t) = next(((p, q) for p, q in zip(MEASURED, MEASURED[1:]) if cells <= q[0]))
    seconds = cells * s / a if cells < a else s + (cells - a) * (t - s) / (b - a)
    return "under a minute" if seconds < 50 else "about a minute" if seconds < 90 else f"about {round(seconds / 60)} minutes"


def smaller(d, data, name, cells) -> dict:
    """Gates on a smaller block: first the one that chip.json calls small, when this one isn't it or is no larger, and then `name`, a block found in the design."""
    name = name and (name if d.block(name)[0] else name.split(" (")[0])     # with the parameters it has in the design, when they can be given to it
    found = asks("top", name, f"the largest block that can be laid out, {cells:,} cells, {lasts(cells)}" if name else "", stage="gates")
    top, given = d.block(d.small) if d.small else (None, {})
    if not top or (top, given) == (data["top"], data.get("given") or {}) or name and cells <= LARGE:
        return found
    way = asks("top", d.small, "chip.json names it as the one to try first", stage="gates")
    return {**way, "other": found} if name else way


def blocks(data) -> list:
    """(cells, title) of every block below the top."""
    found, todo = [], list((data.get("blocks") or {}).get("inside", []))
    while todo:
        b = todo.pop()
        found.append((b["all"]["cells"], b["title"]))
        todo += b["inside"]
    return found


def without_memories(data) -> tuple:
    """(title, cells) of the largest block with no memory left whole in it or below it, or (None, 0)."""
    has, found = {m.get("module") for m in data["memories"] if m["whole"]}, []

    def walk(b) -> bool:
        name = b["title"].split(" (")[0]
        clean = not any([walk(x) for x in b["inside"]] + [name in has])
        if clean:
            found.append((b["all"]["cells"], b["title"]))
        return not clean
    if None not in has and data.get("blocks"):
        walk(data["blocks"])
    cells, name = max(found, default=(0, None))
    return name, cells


def failed(job, err):
    runs.finish(job, err.record)
    means, then = findings.why_failed(runs.STEPS[err.step][0].lower() + runs.STEPS[err.step][1:], err.said)
    f, more = err.record["facts"], ""
    if "cells_um2_in" in f and "core_um2" in f:
        more = f" The cells took {rounded(f['cells_um2_in']):,} µm² at the start, before buffers and the clock tree, and the floorplan has {rounded(f['core_um2']):,} µm² of rows."
    words = " ".join(x for s in err.record["steps"][-1:] for x in s["said"] if x.startswith("[ERROR")) or err.said
    return {"status": "fail", "answer": f"No layout. {means}.{more} {then}", "messages": [{"level": "error", "text": words[:900], "code": err.step}], "tables": [steps(err.record)],
            "outputs": [{"file": x, "about": runs.FILES[x]} for x in err.record["files"]], "data": {"run": err.record}}


def steps(record):
    basis = f"{record['tool']}, {record['threads']} threads, on this computer"
    slack = lambda s: [record["facts"].get(f"{k}_slack_ns.{s}", "") for k in ("setup", "hold")]              # noqa: E731
    rows = [[s["title"], s.get("seconds", "stopped"), *slack("route" if s["step"] == "extract" else "" if s["step"] == "route" else s["step"])] for s in record["steps"]]
    return {"title": "Step by step", "columns": ["Step", "Seconds", "Setup slack ns", "Hold slack ns"], "rows": rows, "source": "estimated", "basis": f"{basis}; slack for {record['process']}, {record['corner']}"}


def told(job, record, g, drawn):
    d, f = g.d, record["facts"]
    log, report = (job.out / "openroad.log").read_text(), (job.out / "router.rpt").read_text()
    basis = g.p.basis(record["tool"])
    marks, ant, blocks, busy = findings.marks(report), findings.antennas(log), findings.blocks(g), findings.busiest(g)
    broken = report.count("violation type:")
    est = lambda name, value, unit, about=basis: {"name": name, "value": value, "unit": unit, "source": "estimated", "basis": about}                # noqa: E731
    counted = lambda name, value: {"name": name, "value": value, "unit": "", "source": "counted"}                                                 # noqa: E731
    w, h = g.um(d.die[2] - d.die[0]), g.um(d.die[3] - d.die[1])
    core = g.core()
    room = g.um(core[2] - core[0]) * g.um(core[3] - core[1])
    area = sum(b["area"] for b in blocks)
    added = g.added["added"]
    length = g.um(sum(d.length.values()))
    placed = sum(not g.is_idle(c[0]) for c in d.cells.values())
    numbers = [counted("Cells placed", placed), counted("… added by the layout", len(added)), counted("Cells of the gates it took out", len(g.added["removed"])), est("Outline", f"{rounded(w)} × {rounded(h)}", "µm"), est("Area of the cells", rounded(area), "µm²"),
               est("… of the rows they stand in", round(100 * area / room, 1), "%"), est("Length of all wires", rounded(length), "µm"), counted("Vias", len(d.vias))]
    messages, caveats = [], []
    clock = record["clock"]
    if clock:
        real = f"OpenSTA in {basis}, resistance and capacitance extracted from the routed wires with {record['rc_rules']}"
        for kind, about in (("setup", "Slack at the clock asked for"), ("hold", "Slack of the fastest path (hold)")):
            if f"{kind}_slack_ns.route" in f:
                numbers.append(est(about, round(f[f"{kind}_slack_ns.route"], 3), "ns", real))
        if f.get("setup_slack_ns.route", 0) < 0:
            messages.append({"level": "warning", "code": "SLOW", "text": f"The clock is too fast for this layout: at {clock['period_ns']:g} ns the slowest path is {-f['setup_slack_ns.route']:.3f} ns late. Timing shows which one."})
        if f.get("hold_slack_ns.route", 0) < 0:
            messages.append({"level": "error", "code": "HOLD", "text": f"A signal arrives {-f['hold_slack_ns.route']:.3f} ns too early for the register it goes to (hold). No slower clock helps against that."})
    else:
        caveats.append("The design has no clock, so there is no clock tree and nothing was made faster or slower on purpose.")
    numbers.append(counted("Faults the router reports", broken))
    for m in marks[:100]:
        messages.append({"level": "error", "code": m["rule"], "text": f"{m['text']}, at {m['box'][0]:g}, {m['box'][1]:g} µm."})
    if ant:
        numbers.append(counted("Wires that break the antenna rule", ant[0]))
        if ant[0]:
            messages.append({"level": "error", "code": "ANTENNA", "text": f"{count(ant[0], 'wire')} may collect enough charge while the chip is made to harm a gate. antennas.rpt names them."})
    if f.get("asked_side_um", 1e9) < g.p.kit.least_um:
        caveats.append(f"The outline is larger than {record['utilisation_asked']:g}% asks for: with less than {g.p.kit.least_um:g} µm a side there is no room for this process's power grid.")
    caveats.append(f"Assumed, since the design doesn't say it: a {g.p.kit.driver[0]} drives each input, each output drives {g.p.kit.load_pf:g} pF"
                   + (f", and {runs.IO_SHARE:.0%} of the clock's period goes by outside, before each input and after each output." if clock else "."))
    if not record["real"]:
        caveats.append(f"{record['process']} is a process for teaching: no factory makes it. Use it to compare versions, not to say what a chip would be.")
    if g.lost:
        caveats.append(f"No source line is shown for some cells: {'; '.join(g.lost)}.")
    if record["reused"]:
        caveats.append(f"Nothing that matters to the layout has changed, so this is the run made before, which took {record['seconds']:g} s.")
    bad = [m for m in messages if m["level"] == "error"]
    title = {b["path"]: b["path"] or "the top" for b in g.blocks}
    tables = [steps(record), {"title": "By block", "columns": ["Block", "Module", "Cells", "Area µm²", "Share", "From x, y µm", "To x, y µm"], "source": "estimated", "basis": basis,
                              "rows": [[title[b["path"]], b["title"], b["cells"], b["area"], f"{100 * b['area'] / area:.1f}%", *(["{:g}, {:g}".format(*b["box"][i:i + 2]) for i in (0, 2)] if b["box"] else ["", ""])]
                                       for b in sorted(blocks, key=lambda b: -b["area"])[:200]]}]
    per = {n: g.um(sum(v for (_, q), v in d.length.items() if q == n)) for n in g.metals}
    tables.append({"title": "By layer", "columns": ["Layer", "Runs", "Wire µm", "Fullest tile"], "source": "estimated", "basis": basis,
                   "rows": [[n, {"H": "left to right", "V": "up and down"}[g.lef.layers[n][0]], rounded(per[n]), f"{100 * max((v for v in g.map['layers'].get(n, []) if v is not None), default=0):.0f}%" if n in g.map["layers"] else ""]
                            for n in g.metals if per[n] or n in g.map["layers"]]})
    tables.append({"title": "Where the wires are most crowded", "columns": ["Middle x, y µm", "Tracks in use", "Fullest layer", "Covered by cells", "Mostly"], "source": "estimated", "basis": basis,
                   "rows": [[f"{b['x_um']:g}, {b['y_um']:g}", f"{100 * b['wires']:.0f}%", f"{b['layer']} {100 * b['layer_wires']:.0f}%" if b["layer"] else "", f"{100 * b['density']:.0f}%", ", ".join(b["blocks"]) or "no cells"] for b in busy]})
    if added:
        tables.append({"title": "What the layout added", "columns": ["Why", "Step", "Cells", "Area µm²"], "source": "estimated", "basis": basis,
                       "rows": [[why, runs.STEPS[step], n, round(sum(g.area(c) for c, s, y in added.values() if (y, s) == (why, step)), 2)] for (why, step), n in Counter((y, s) for _, s, y in added.values()).most_common()]})
    answer = f"Placed and routed: {count(placed, 'cell')} in {rounded(w)} × {rounded(h)} µm of {record['process']}, joined by {rounded(length / 1000, 2)} mm of wire."
    answer = f"{bad[0]['text']} {answer}" if bad else answer + " The router reports no faults of its own."
    outputs = [{"file": x, "about": runs.FILES[x]} for x in record["files"]] + drawn
    return {"status": "fail" if bad else "pass", "answer": answer, "messages": messages, "numbers": numbers, "tables": tables, "outputs": outputs, "caveats": caveats,
            "data": {"run": record, "blocks": blocks, "busiest": busy, "marks": marks[:2000], "layers": {k: round(v, 1) for k, v in per.items()}}}
