"""The one run of OpenROAD that places and routes a design, and what it leaves behind. docs/CHIP_LAYOUT.md describes the files; other stages ask for them with routed()."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

from chipsuite import Refused, asks, stages

from .process import Process

HERE = Path(__file__).resolve().parent
IO_SHARE = 0.2                                                          # of the clock's period, kept free for what is outside each input and output
THREADS, LIMIT = max(1, (os.cpu_count() or 2) // 2), 3 * 3600          # half of the cores, so that the computer stays usable. The layout is the same with any number
STEPS = {"read": "Reading the gates", "floorplan": "Making the floorplan and its power grid", "place": "Placing the cells", "clock": "Building the clock tree",
         "global_route": "Planning the wires", "route": "Drawing the wires", "finish": "Filling the gaps between cells", "extract": "Working out each wire's resistance and capacitance"}
FILES = {"route.def": "The finished layout, as DEF: each cell's place and each wire", "route.odb": "The same as OpenROAD's own database", "route.v": "The netlist after routing, with the cells the layout added, without fillers and taps",
         "route.cdl": "The same netlist with power and fillers, as a circuit for the check of the layout", "route.sdc": "The constraints that were used, as OpenROAD writes them", "route.spef": "Each wire's resistance and capacitance, extracted from the routed wires",
         "floorplan.def": "After the floorplan: the outline, the rows, the taps and the power grid", "place.def": "After placement", "clock.def": "After the clock tree", "router.rpt": "What OpenROAD's router found wrong with its own wires",
         "antennas.rpt": "OpenROAD's check for antennas", "congestion.rpt": "Where the plan of the wires is over its capacity", "openroad.log": "All that OpenROAD said", "added.json": "Every cell the layout added, removed or changed, and at which step",
         "run.json": "This run: its inputs, steps, times and figures"}
KEPT = tuple(FILES)


WHY = [(re.compile(p), why) for p, why in (                               # OpenROAD's own beginnings of names
    (r"input\d", "drives what an input port feeds"), (r"output\d", "drives an output port"), (r"(clkbuf|clkinv|delaybuf)", "the clock tree"), (r"clkload", "evens out the load in the clock tree"),
    (r"hold", "slows a path that was too fast (hold)"), (r"ANTENNA|diode", "a diode that protects a gate from charge on a long wire (antenna)"),
    (r"(rebuffer|split|clone|move|buf_)", "speeds up a slow path (setup)"), (r"(fanout|load_slew|max_slew|max_cap|max_length|wire|slew|place)", "strengthens a long or heavily loaded wire"))]


class Failed(Exception):
    """OpenROAD stopped: at which step, its own words, and the run so far."""

    def __init__(self, step, said, record):
        super().__init__(said)
        self.step, self.said, self.record = step, said, record


def quoted(text) -> str:
    """A word of Tcl that stands for exactly this text."""
    return '"' + re.sub(r'([\\"$\[\]{};])', r"\\\1", str(text)).replace("\n", "\\n") + '"'


def words(items) -> str:
    return "[list " + " ".join(quoted(i) for i in items) + "]"


def hashed(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def stamp(path) -> list:
    s = Path(path).stat()
    return [Path(path).name, s.st_size, s.st_mtime_ns]


def constraints(clock, period, kit) -> str:
    """The clock, and what is assumed about the world outside. In ns and pF whatever the library's units are, which flow.tcl sees to."""
    out = [f"# Made by the Layout stage. Assumed, since the design doesn't say it: a {kit.driver[0]} drives each input, and each output drives {kit.load_pf:g} pF."]
    if clock:
        out += [f"create_clock -name {quoted(clock)} -period {period:g} [get_ports {quoted(clock)}]",
                f"# {IO_SHARE:.0%} of the period is left to what comes before each input, and as much to what follows each output",
                f"set_input_delay {period * IO_SHARE:g} -clock {quoted(clock)} [all_inputs -no_clocks]", f"set_output_delay {period * IO_SHARE:g} -clock {quoted(clock)} [all_outputs]"]
    out += [f"set_driving_cell -lib_cell {kit.driver[0]} -pin {kit.driver[1]} [all_inputs]", f"set_load {kit.load_pf:g} [all_outputs]"]
    return "\n".join(out) + "\n"


def lay_out(job, got, folder, clock, period, utilisation, first=lambda: "") -> dict:
    """Place and route what the Gates stage made (`got`, in `folder`), into job.out. Returns the record that is also in run.json. A finished run on the same netlist, with the same
    settings, tools and process files, is copied instead of made again. `first` is called when it has to be made: it may refuse, and what it returns is said beside each step."""
    p = Process(got["data"]["process"])
    kit, top = p.kit, got["data"]["top"]
    rcx, rcx_name = p.rules()
    version = next(t.version for t in job.stage.tools() if t.name == "openroad")
    sdc = constraints(clock, period, kit)
    netlist = hashed(folder / "gates.v")
    scripts = [p.path(f) for f in (kit.tracks, kit.tap, kit.power, kit.connect, kit.rc, *([kit.before] if kit.before else []))]
    same = hashlib.sha256(json.dumps([netlist, sdc, utilisation, top, repr(kit), hashed(HERE / "flow.tcl"), stamp(job.tool("openroad")), version,
                                      [stamp(f) for f in (p.path(kit.tech), p.path(kit.cells), *p.library.files, rcx, *scripts)]]).encode()).hexdigest()[:24]
    was = stages.place(job.design, job.stage.id)
    try:
        record = json.loads((was / "run.json").read_text())
        if record["identity"] == same and record["finished"] and all((was / f).is_file() for f in record["files"]):
            for f in record["files"]:
                shutil.copyfile(was / f, job.out / f)
            record["reused"] = True
            return record
    except (OSError, ValueError, KeyError):
        pass
    out, about = job.out, first()
    settings = {"before": p.path(kit.before) if kit.before else "", "tech": p.path(kit.tech), "cells": p.path(kit.cells), "netlist": folder / "gates.v", "top": top, "utilisation": f"{utilisation:g}",
                "least": kit.least_um, "margin": kit.margin_um, "site": kit.site, "tracks": p.path(kit.tracks), "connect": p.path(kit.connect), "tap": p.path(kit.tap), "power": p.path(kit.power), "rc": p.path(kit.rc),
                "signal": "-".join(kit.signal), "clocks": "-".join(kit.clock), "adjust": "0.2", "hor": kit.pins[0], "ver": kit.pins[1], "clock": clock or "", "threads": THREADS, "rcx": rcx,
                "cdl": p.path(kit.cdl) if kit.cdl and p.path(kit.cdl).is_file() else "", "tapcell": kit.env["TAP_CELL_NAME"]}
    lists = {"libs": p.library.files, "dont": p.library.process.dont, "clock_buffers": kit.clock_buffers, "fill": kit.fill, "env": [x for kv in kit.env.items() for x in kv]}
    (out / "constraints.sdc").write_text(sdc)
    (out / "settings.tcl").write_text("".join(f"set S({k}) {quoted(v)}\n" for k, v in settings.items()) + "".join(f"set S({k}) {words(v)}\n" for k, v in lists.items()))
    shutil.copyfile(HERE / "flow.tcl", out / "flow.tcl")
    began, over = time.time(), threading.Event()
    watch = threading.Thread(target=follow, args=(job, out / "steps.txt", over, about), daemon=True)
    watch.start()
    try:
        code, said = job.call([job.tool("openroad"), "-no_splash", "-exit", "flow.tcl"], LIMIT, cwd=out, env={"OMP_NUM_THREADS": str(THREADS)})
    finally:
        over.set()
        watch.join()
    (out / "openroad.log").write_text(said)
    steps, facts, broke = read_steps(out / "steps.txt")
    parts = re.split(r"^@step (\w+)$", said, flags=re.M)
    logs = dict(zip(parts[1::2], parts[2::2]))
    for s in steps:
        s["said"] = [x.strip()[:400] for x in re.findall(r"^\[(?:WARNING|ERROR)[^\n]*", logs.get(s["step"], ""), re.M)][:40]
    record = {"identity": same, "finished": code == 0 and "@done" in said, "process": kit.name, "real": kit.real, "corner": kit.corner, "tool": f"OpenROAD {version.strip()}", "top": top,
              "clock": {"port": clock, "period_ns": period, "propagated": True} if clock else None, "io_delay_ns": round(period * IO_SHARE, 6) if clock else None, "utilisation_asked": utilisation,
              "liberty": [f"{kit.name}/{f}" for f in p.library.process.libs], "lef": [f"{kit.name}/{f}" for f in (kit.tech, kit.cells)], "rc_rules": rcx_name, "spef": "extracted from the routed wires",
              "separator": "/", "netlist_leaves_out": [*kit.fill, kit.env["TAP_CELL_NAME"]], "gates": {"digest": got["digest"], "when": got["when"], "netlist_sha256": netlist, "options": got["options"]},
              "steps": steps, "facts": facts, "seconds": round(time.time() - began, 1), "threads": THREADS, "reused": False}
    if code is None:
        raise Refused(f"OpenROAD took over {LIMIT // 3600} hours and was stopped. Lay out a smaller block.", asks("top", stage="gates"))
    if not record["finished"]:
        raise Failed(broke[0] if broke else steps[-1]["step"] if steps else "read", broke[1] if broke else said.strip()[-1500:], record)
    return record


def census(out) -> dict:
    """What the layout did to the cells it was given: {"added": {name: [cell, step, why]}, "removed": {name: [cell, step]}, "changed": {name: [was, is, step]}}."""
    added, removed, changed, now = {}, {}, {}, None
    for step in ("read", "place", "clock", "global_route", "route"):
        file = out / f"cells.{step}.txt"
        if not file.is_file():
            continue
        was, now = now, dict(line.split("\t") for line in file.read_text().splitlines())
        if was is None:
            first = now
            continue
        for n in now.keys() - was.keys():
            if n in removed:
                del removed[n]
            elif not re.match(r"(.*/)?(TAP_|PHY_|FILLER)", n):
                added[n] = [now[n], step, next((why for p, why in WHY if p.match(n.rsplit("/", 1)[-1])), "not said by OpenROAD")]
        for n in was.keys() - now.keys():
            if n in added:
                del added[n]
            else:
                changed.pop(n, None)
                removed[n] = [was[n], step]
        for n in now.keys() & was.keys():
            if now[n] != was[n]:
                if n in added:
                    added[n][0] = now[n]
                elif first.get(n) == now[n]:
                    changed.pop(n, None)
                else:
                    changed[n] = [first.get(n, was[n]), now[n], step]
    return {k: dict(sorted(v.items())) for k, v in (("added", added), ("removed", removed), ("changed", changed))}


def finish(job, record):
    """Write run.json, with the list of files there are."""
    if not record["reused"]:
        (job.out / "added.json").write_text(json.dumps(census(job.out), separators=(",", ":")))
    for f in (*(p.name for p in job.out.glob("cells.*.txt")), "settings.tcl", "constraints.sdc", "flow.tcl", "steps.txt", "maze.log"):
        if (job.out / f).exists():
            (job.out / f).unlink()
    record["files"] = [f for f in FILES if (job.out / f).is_file() or f == "run.json"]
    (job.out / "run.json").write_text(json.dumps(record, indent=1))


def follow(job, file, over, about=""):
    """Say which step it is at, while OpenROAD runs."""
    while not over.wait(0.5):
        steps = read_steps(file)[0]
        if steps:
            job.say(f"{STEPS[steps[-1]['step']]}… (step {len(steps)} of {len(STEPS)}{about})")


def read_steps(file) -> tuple[list, dict, tuple | None]:
    steps, facts, broke = [], {}, None
    for line in file.read_text().splitlines() if file.is_file() else []:
        kind, *f = line.split("\t")
        if kind == "begin":
            steps.append({"step": f[0], "title": STEPS[f[0]]})
        elif kind in ("end", "failed"):
            steps[-1]["seconds"] = round(int(f[1]) / 1000, 2)
            broke = (f[0], f[2]) if kind == "failed" else None
        elif kind == "fact":
            try:
                facts[f[0]] = float(f[1])
            except ValueError:
                facts[f[0]] = f[1]
    return steps, facts, broke


def routed(job) -> tuple[dict, Path]:
    """For other stages: (run.json, its folder) of the finished run for this job's design. When nothing changed since, that is the run there is, and nothing runs. Otherwise the Layout
    stage runs now, with the options it had last, and is stopped if this job is. Refused when the layout can't be made."""
    d = job.design
    got = stages.kept(d, "layout")
    if not got or got["stale"] or got["status"] == "fail" or gates_changed(d, got):
        job.say("Placing and routing first…")
        link = {}

        def made(inner):
            link["job"] = inner
        over = threading.Event()

        def pass_on():
            while not over.wait(0.3):
                if "job" in link:
                    job.say(link["job"].said)
                    if job.stopped:
                        link["job"].stopped = True
        t = threading.Thread(target=pass_on, daemon=True)
        t.start()
        try:
            got = stages.run("layout", d, got["options"] if got else {}, made)
        except Refused as err:
            raise Refused(err.plain, for_layout(err.ask)) from None
        finally:
            over.set()
            t.join()
        if got["status"] == "fail":
            raise Refused(f"The layout failed, so there is nothing to go on from: {got['answer']}")
    folder = stages.place(d, "layout")
    return json.loads((folder / "run.json").read_text()), folder


def for_layout(ask):
    """What Layout asks for, as another stage has to say it: an option of Layout, and not of its own."""
    if not ask:
        return ask
    ask = {**ask, "other": for_layout(ask["other"])} if "other" in ask else ask
    return ask if "stage" in ask or "option" not in ask else {**ask, "stage": "layout"}


def gates_changed(design, got) -> bool:
    """Whether Gates has run again since, and made another netlist."""
    now = stages.place(design, "gates") / "gates.v"
    return now.is_file() and hashed(now) != got["data"]["run"]["gates"]["netlist_sha256"]
