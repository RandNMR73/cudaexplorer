"""Gates: Yosys turns the design into the cells of a chip process. What is counted, estimated and followed back to a line is in version.py; this file asks for it and
puts it in words. docs/CHIP_GATES.md says how it works and how far each number can be trusted."""
from __future__ import annotations

import json
import re
from pathlib import Path

from chipsuite import Refused, asks, verilator
from chipsuite.folder import Folder
from chipsuite.stages import Tool, place, program

from . import cells, compare, drawing, findings, flow, prove
from .findings import count, rounded
from .version import KINDS, SMALL, Version

TITLE = "Gates"
ORDER = 50
TOOL = "Yosys and a chip process's cell files"
SHOWS = "The cells the design becomes, their count and area for each block, and the slowest path back to its source lines."
PROVES = "Yosys can turn this design into cells of this process, and these are the cells."
PROVES_NOT = ("The area is that of the cells alone, without the wires and the empty space between them, and the times leave out every wire. A finished layout is larger and slower. "
              "Unless prove is on, nothing here checks that the gates do what the source says.")
OPTIONS = {
    "process": {"label": "Process", "default": "", "values": ["", *cells.PROCESSES], "about": "the chip process: sky130hd, 130 nm, which is really made, or asap7, 7 nm, which is only for teaching. Empty: chip.json's, or sky130hd"},
    "top": {"label": "Block", "default": "", "about": "the block to turn into gates, when it isn't the design's top. A smaller version of one: grid (GRID=2)"},
    "aim": {"label": "Aim", "default": "speed", "values": ["speed", "area"], "about": "speed: stronger cells and buffers where the slowest paths need them. area: the smallest cells"},
    "flat": {"label": "One piece", "default": False, "about": "one piece instead of a block for each module: smaller, but no longer counted by block"},
    "memories": {"label": "Memories", "default": "auto", "values": ["auto", "registers", "whole"],
                 "about": f"auto: those of over {SMALL:,} bits stay whole and get no area. registers: all are built from registers. whole: none is"},
    "against": {"label": "Compare with", "default": "last", "about": "what to put beside it: last, the run before this one; NAME=VALUE,... for the same design with other parameters; the folder of another version; or none"},
    "prove": {"label": "Prove it too", "default": False, "about": "also prove that the gates do what the source says. It takes longer, and may not settle a large multiplier"},
    "reader": {"label": "Reader", "default": "auto", "values": ["auto", "yosys", "verilator"], "about": "who reads the Verilog: Yosys, and Verilator when Yosys can't"},
}


def tools():
    found = [n for n in cells.PROCESSES if cells.folder(n)]
    at = cells.folder(found[0]).parent if found else None
    get = f"the sky130hd or asap7 folder of OpenROAD-flow-scripts, from flow/platforms, put in {cells.places()[0]}"
    return [program("yosys", "brew install yosys"), Tool("cell files", str(at) if at else None, ", ".join(found), get), *(t for t in [verilator.tool()] if t.path)]


class Part:
    """A job on another version of the design, for a comparison."""

    def __init__(self, job, design):
        self.job, self.design = job, design

    def __getattr__(self, name):
        return getattr(self.job, name)


def run(job):
    d, o = job.design, job.options
    d.check()
    top = o["top"] or job.settings.get("top") or d.top
    if not top:
        raise Refused("Which module is the top? Name the block to turn into gates.", asks("top", always="top"))
    top, given = d.block(top)
    if not top:
        raise Refused(given, asks("top"))
    lib = cells.Library(o["process"] or d.process or "sky130hd")
    before = other(job, top, given, lib, o)
    try:
        v = Version(job, job.out, top, {**d.parameters, **given}, lib, o)
    except flow.Unreadable as err:
        return unreadable(err, top)
    proof = prove.run(job, v) if o["prove"] else None
    job.say("Writing it down…")
    got = told(job, v, before, proof)
    got["data"]["given"] = {k: x for k, x in given.items() if d.parameters.get(k) != x}
    if got["data"]["given"]:
        got["caveats"].append(f"This is {top} with {', '.join(f'{k}={x}' for k, x in given.items())}, as asked for here. The stages after Gates go on from this one.")
    return got


def alike(options) -> dict:
    return {k: options[k] for k in compare.ALIKE}


def other(job, top, given, lib, o):
    """The version to compare with, as (what to call it, its summary)."""
    text = o["against"].strip()
    if text in ("", "none"):
        return None
    if text == "last":
        try:
            got = json.loads((place(job.design, "gates") / "summary.json").read_text())
            return ("the run before", got) if (got["process"], got["top"], got["options"]) == (lib.process.name, top, alike(o)) else None
        except (OSError, ValueError, KeyError):
            return None
    folder = Path(text).expanduser()
    d, parameters, name = job.design, {**job.design.parameters, **given}, text
    if folder.is_absolute():
        d = Folder(folder)
        d.check()
        parameters, name = dict(d.parameters), str(d.path)
    else:
        for piece in text.split(","):
            m = re.fullmatch(r"\s*([A-Za-z_]\w*)\s*=\s*([\w .+-]*?)\s*", piece)
            if not m:
                raise Refused("against should be last, none, NAME=VALUE,... or a whole path to a folder.")
            if m[1] not in {p for f in d.files for x in d.modules[f] if x["name"] == top for p in x["params"]}:
                raise Refused(f"{top} has no parameter {m[1]}.")
            parameters[m[1]] = int(m[2]) if re.fullmatch(r"-?\d+", m[2]) else m[2]
    job.say(f"First {name}…")
    out = job.out / "against"
    try:
        got = Version(Part(job, d), out, top, parameters, lib, o).summary()
    except flow.Unreadable as err:
        said = next((m["text"] for m in flow.SAID.finditer(err.said) if m["level"] == "ERROR"), "no reason was given")
        raise Refused(f"The version to compare with, {name}, can't be read: {said}") from None
    for f in sorted(out.rglob("*"), reverse=True):
        f.rmdir() if f.is_dir() and not f.is_symlink() else f.unlink()
    out.rmdir()
    return name, got


def unreadable(err, top):
    """The design has a mistake in it, or uses something neither tool knows: their messages, at the lines of the source."""
    if err.by == "verilator":
        found = verilator.messages(err.said)
    else:
        found = []
        for m in flow.SAID.finditer(err.said):
            file, line = m["file"], int(m["line"]) if m["line"] else None
            if not line:
                at = re.search(r"\$([^\s$]+):(\d+)\$", m["text"])
                file, line = (at[1], int(at[2])) if at else (None, None)
            if err.by and line:
                at = err.by.origin(line, 1, line + 1, 1)
                file, line = at[:2] if at else (None, None)
            found.append({"level": "error" if m["level"] == "ERROR" else "warning", "file": file, "line": line, "text": m["text"][:1000]})
    errors = [m for m in found if m["level"] == "error"]
    return {"status": "fail", "answer": f"{top} can't be turned into gates: {errors[0]['text'] if errors else 'the tool stopped without naming a line.'}", "messages": found[:200],
            "printed": "" if errors else err.said[-4000:]}


def told(job, v, before, proof):
    lib = v.lib
    yosys = " ".join(next(t.version for t in job.stage.tools() if t.name == "yosys").split()[:2]).split("+")[0]
    basis, all_ = lib.basis(yosys), v.tree["all"]
    messages, caveats, own = findings.every(v), [], v.by_line()
    untold = own.get(None, {"area": 0.0})["area"]

    def est(name, value, unit, about=basis):
        return {"name": name, "value": value, "unit": unit, "source": "estimated", "basis": about}

    def counted(name, value):
        return {"name": name, "value": value, "unit": "", "source": "counted"}
    numbers = [counted("Cells", all_["cells"]), est("Area of the cells", rounded(v.area), "µm²")]
    numbers += [est(f"… {name}", rounded(all_[k]), "µm²") for k, name in zip(KINDS, ("logic", "registers", "memories built from registers")) if all_[k]]
    numbers.append(counted("Bits kept in registers", v.bits()))
    whole = sum(m["bits"] * v.copies[m["module"]] for m in v.kept)
    if whole:
        numbers.append(counted("Bits in memories left whole", whole))
        given = [findings.macro(job, m) for m in v.kept]
        if all(given):
            source = "; ".join(dict.fromkeys(source for _, source in given))
            numbers.append(est("Area of those, as chip.json gives it", rounded(sum(g[0] * v.copies[m["module"]] for g, m in zip(given, v.kept))), "µm²", source))
        else:
            caveats.append(f"The area is without {count(whole, 'bit')} of memory in {', '.join(dict.fromkeys(m['name'] for m in v.kept))}: such a memory is a block of its own, and no size for it is known here.")
    if untold:
        numbers.append(est("Area no single line can be given for", rounded(untold), "µm²"))
    if v.when:
        numbers += [counted("Most cells in a row", v.levels), est("Slowest path, without wires", rounded(v.slowest / 1000, 3), "ns", f"ABC in {basis}")]
    elif v.no_time:
        caveats.append(f"There are no times: {v.no_time}.")
    paths, period = v.paths(), v.d.period_ns
    if v.when and period and v.slowest > period * 1000:
        file, line = paths[0]["to_line"][0] if paths[0]["to_line"] else (None, None)
        messages.insert(0, {"level": "warning", "file": file, "line": line, "code": "SLOW", "text": f"The slowest path takes {v.slowest / 1000:.2f} ns before any wire is counted, "
                            f"and the clock's period is to be {period:g} ns. It ends at {paths[0]['to']}."})
    bad = [m for m in messages if m["level"] == "error"]
    if proof:
        messages += proof["messages"]
        caveats += proof["caveats"]
    without = f", without {count(whole, 'bit')} of memory" if whole else ""
    answer = bad[0]["text"] if bad else f"{all_['cells']:,} cells, {rounded(v.area):,} µm² in {lib.process.name}{without}."
    if paths and not bad:
        answer += f" The slowest path has {count(len(paths[0]['steps']), 'cell')} and takes {v.slowest / 1000:.2f} ns without wires."
    if proof:
        answer += " " + proof["answer"]
    now, tables = {**v.summary(), "options": alike(job.options)}, []
    if before:
        tables += compare.tables(*before, now, basis)
        answer += " " + compare.sentence(*before, now)
    history = compare.history(job, now)
    tables += [findings.blocks(v, basis), findings.lines(v, own, basis), *findings.slow(paths, basis), *findings.memories(v)]
    if len(history) > 1:
        tables.append(compare.earlier(history, basis))
    (job.out / "summary.json").write_text(json.dumps(now))
    (job.out / "history.json").write_text(json.dumps(history))
    outputs = [{"file": "gates.v", "about": f"The gates, as Verilog made of {lib.process.name} cells"}, {"file": "gates.json", "about": "The gates, as Yosys's JSON"},
               {"file": "summary.json", "about": "This run's numbers by block and line, for a later comparison"}, {"file": "history.json", "about": "The numbers of earlier runs"}, *drawing.write(job.out, v)]
    if v.read.plain:
        outputs.append({"file": "plain.v", "about": "The design as Verilator read it, in the plain Verilog that Yosys was given"})
        caveats.append(f"Yosys's own reader doesn't know all of this SystemVerilog ({v.read.why_plain}), so Verilator read it. Lines are followed through that." if v.read.why_plain else "Verilator read the Verilog, as asked.")
    if v.read.lost:
        caveats.append(f"{v.top} has no parameter {', '.join(v.read.lost)}, so what chip.json gives for it had no effect.")
    if v.when:
        caveats.append("The times are ABC's, from the process's own tables. They leave out all wires, the time a register itself takes, and how long before the clock its input must be steady. "
                       "For each cell ABC takes the slower of rising and falling, so with many XORs in a row they come out somewhat too long. "
                       f"Each path starts as if a {lib.process.driver} drove it. The Timing stage is the one to ask for a clock's limit.")
    if not lib.process.real:
        caveats.append(f"{lib.process.name} is a process for teaching: no factory makes it. Use it to compare versions, not to say what a chip would be.")
    if untold:
        caveats.append(f"{100 * untold / v.area:.0f}% of the area is in cells that several lines share, or whose line is lost. It is given as that, and not divided among lines.")
    keep_only(job.out, outputs)
    data = {"process": lib.process.name, "top": v.top, "paths": paths, "blocks": tree(v.tree), "untold": round(untold, 3), "area": round(v.area, 3), "proof": proof and proof["blocks"],
            "memories": [{**{k: m[k] for k in ("name", "words", "width", "bits", "reads", "writes", "clocked")}, "whole": m in v.kept, "module": v.title(m["module"]).split(" (")[0], "place": m["place"][0][:2] if m["place"] else None,
                          "least": round(v.least(m), 1)} for m in v.read.memories]}
    return {"status": "fail" if bad or proof and proof["status"] == "fail" else "pass", "answer": answer, "messages": messages, "numbers": numbers, "tables": tables, "outputs": outputs,
            "caveats": caveats, "data": data}


def keep_only(out, outputs):
    """The working files go: some hold copies of a process's cells, and all can be made again."""
    keep = {o["file"] for o in outputs}
    for f in out.iterdir():
        if f.name not in keep and (f.is_file() or f.is_symlink()):
            f.unlink()


def tree(b):
    flat = lambda x: {k: round(n, 3) for k, n in x.items()}             # noqa: E731
    return {**{k: b[k] for k in ("title", "module", "path")}, "own": flat(b["own"]), "all": flat(b["all"]), "inside": [tree(x) for x in b["inside"]]}
