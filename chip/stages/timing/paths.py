"""Every end of a path with its slack, and the slowest path to each line step by step, from OpenSTA. Times are ns."""
from __future__ import annotations

import json
import re

from .run_tcl import FASTEST, TCL

NS = 1e9


def fastest(s) -> float | None:
    """The shortest clock period between registers, in ns. None when no path limits it."""
    return float(re.search(r"@fastest (\S+)", s.run("fastest", 100.0, f"set routed {int(bool(s.layout))}\n" + FASTEST))[1]) or None


def find(job, s, period, given, flat, most) -> dict:
    names = s.names
    groups, ids = [], {}
    for name, c in names.cells.items():
        if name in names.states or c.kind == "added":
            key = names.end(name + "/D")["group"]
            groups.append(f"{name}\t{ids.setdefault(key, len(ids))}")
    (job.out / "groups.tsv").write_text("\n".join(groups) + "\n")
    virtual = "" if s.clock else f'create_clock -name outside -period {period:g}\nset_input_delay 0 -clock outside [all_inputs]\nset_output_delay 0 -clock outside [all_outputs]\n'
    free = "set_input_delay 0 -clock [get_clocks] [all_inputs -no_clocks]\nset_output_delay 0 -clock [get_clocks] [all_outputs]\n" if s.clock and not given else ""
    said = s.run("timing", period, virtual + free + f"set most {most}\nset clocked {int(bool(s.clock))}\nset routed {int(bool(s.layout))}\n" + TCL)
    out = {"ends": {}, "paths": {}}
    for way in ("max", "min"):
        rows = {"inside": [], "ports": []}
        for line in read(job, f"ends.{way}.tsv"):
            slack, start, end = line.split("\t")
            a, b = names.end(start), names.end(end)
            # what the path itself needs: the period less what is left over. Half a cycle is told by paths()
            rows["ports" if a["port"] or b["port"] else "inside"].append({"slack": round(float(slack), 5), "from": a, "to": b, "needs": round(period - float(slack), 5)})
        for r in rows.values():
            r.sort(key=lambda e: e["slack"])
        out["ends"][way] = rows
    driver, readers = flat.joined(lambda kind: outs_of(s, kind))
    outward = {b for way, bits, _ in flat.ports.values() if way != "input" for b in bits}
    loads = {f"{n}/{p}": len(readers.get(b, ())) + (b in outward) for b, (n, p, _) in driver.items()}
    for way in ("max", "min"):
        found = []
        for file in sorted(job.out.glob(f"path.{way}.*.json")):
            found += [one(names, c, period, loads, bool(s.layout)) for c in json.loads(file.read_text() or "{}").get("checks", [])]
            file.unlink()
        out["paths"][way] = sorted((p for p in found if p), key=lambda p: (p["from"]["port"] or p["to"]["port"], p["slack"]))        # those that limit the clock first
    for p in out["paths"]["max"]:
        if p["half"]:                                                   # its two edges are half a period apart, so it needs twice what it takes
            p["needs"] = round(2 * (period / 2 - p["slack"]), 5)
    half = {(p["from"]["text"], p["to"]["text"]): p["needs"] for p in out["paths"]["max"] if p["half"]}
    for e in out["ends"]["max"]["inside"]:
        e["needs"] = half.get((e["from"]["text"], e["to"]["text"]), e["needs"])
    ports = out["ends"]["max"]["ports"]
    for e in ports:
        into, after = (s.io_delay("input_delay_ns", period)[0], s.io_delay("output_delay_ns", period)[0]) if given and s.clock else (0, 0)
        e["delay"] = round(e["needs"] - into * e["from"]["port"] - after * e["to"]["port"], 5)
        if not given or not s.clock:
            e["needs"] = e["delay"]
    out["fastest"] = fastest(s) if s.clock else None
    out["pulse"] = 0.0
    m = re.search(r"@pulse\n(.*?)@", said, re.S)
    spare = [float(x) for x in re.findall(r"\((?:high|low)\)\s+[\d.]+\s+-?[\d.]+\s+(-?[\d.]+)", m[1])] if m else []
    if spare and s.clock:
        out["pulse"] = period - 2 * min(spare)                          # each half of the clock must last this long
    out["slews"], out["loads"] = (section(said, k) for k in ("slew", "capacitance"))
    checks = re.search(r"@checks\n(.*?)@", said, re.S)
    out["unclocked"], out["loops"] = [], []
    if checks:
        kind = None
        for line in checks[1].splitlines():
            if not line.startswith("  "):
                kind = "unclocked" if "unclocked" in line else "loops" if "loop" in line else None
            elif kind == "unclocked":
                c = names.of_pin(line.strip())[0]
                if c and c not in out["unclocked"]:
                    out["unclocked"].append(c)
            elif kind == "loops" and line.strip() and not line.strip().startswith("-"):
                out["loops"].append(line.strip())
    if not s.clock:
        out["unclocked"] = [c for c in names.states.values() if c.kind != "macro"]
    out["tree"] = tree(names, read(job, "clock.tsv")) if s.layout and s.clock else None
    for f in ("groups.tsv", "ends.max.tsv", "ends.min.tsv", "clock.tsv"):
        (job.out / f).unlink(missing_ok=True)
    return out


def outs_of(s, kind) -> set:
    cell = s.process.library.cells.get(kind)
    return {p for p, way in cell.pins.items() if way == "output"} if cell else set()


def read(job, name) -> list:
    f = job.out / name
    return f.read_text().splitlines() if f.is_file() else []


def section(said, what) -> list:
    """[(pin, limit, now)] of a kind of limit that is broken."""
    m = re.search(rf"@{what}\n(.*?)@", said, re.S)
    return [(a, float(b), float(c)) for a, b, c in re.findall(r"^(\S+)\s+([\d.]+)\s+([\d.]+)\s+-[\d.]+ \(VIOLATED\)", m[1], re.M)] if m else []


def one(names, c, period, loads, routed) -> dict | None:
    """A path as steps. Each is a cell with the wire that leads into it; the wire into the end stands apart."""
    points = c.get("source_path") or []
    if len(points) < 1 or "slack" not in c:
        return None
    clock = c.get("source_clock_path") or []
    a, b = names.end(points[0]["pin"]), names.end(points[-1]["pin"])
    begin = points[0]["arrival"]
    if clock and not a["port"]:                                         # before a layout the clock is ideal: OpenSTA shows a time at the pin, but counts from the edge itself
        begin = clock[-1]["arrival"] if routed else period / 2 / NS if c.get("source_clock_edge") == "fall" else 0.0
    was, wire, steps = begin, 0.0, []
    for i, p in enumerate(points):
        cell, pin = names.of_pin(p["pin"])
        took = p["arrival"] - was
        if cell and "capacitance" in p:                                 # an output: the cell before it is done
            steps.append({"cell": cell.type, "name": cell.name, "signal": names.wires.get(f"{cell.name}/{pin}", ""), "pin": pin, "block": cell.block, "label": cell.label, "at": list(cell.at) if cell.at else None, "lines": list(cell.lines), "why": cell.why, "wire_ns": round(wire * NS, 5),
                          "cell_ns": round(took * NS, 5), "at_ns": round((p["arrival"] - begin) * NS, 5), "loads": loads.get(cell.name + "/" + pin, 0), "load_fF": round(p["capacitance"] * 1e15, 3), "edge_ns": round(p["slew"] * NS, 5)})
            wire = 0.0
        else:
            wire = took
        was = p["arrival"]
    target = c.get("target_clock_path") or []
    slack = c["slack"] * NS
    capture = (c["required_time"] + (c["margin"] if c["path_type"] == "max" else -c["margin"]) - c.get("crpr", 0) * (1 if c["path_type"] == "max" else -1)) * NS
    return {"from": a, "to": b, "slack": round(slack, 5), "needs": round(period - slack, 5), "steps": steps, "last_wire_ns": round(wire * NS, 5), "check_ns": round(c["margin"] * NS, 5),
            "launch_ns": round(begin * NS, 5), "arrives_ns": round(points[-1]["arrival"] * NS, 5), "needed_ns": round(c["required_time"] * NS, 5), "capture_ns": round(capture, 5),
            "half": c.get("source_clock_edge") != c.get("target_clock_edge"), "clock_to_end_ns": round(target[-1]["arrival"] * NS, 5) if target and routed else None}


def tree(names, rows) -> dict | None:
    """When the clock's edge reaches each register, from the routed tree."""
    at = []
    for r in rows:
        pin, when = r.split("\t")
        cell = names.of_pin(pin)[0]
        if cell and when not in ("INF", "-INF", "NA", ""):
            at.append((float(when), cell))
    if not at:
        return None
    at.sort(key=lambda x: x[0])
    first, last = at[0], at[-1]
    n = 24
    step = (last[0] - first[0]) / n or 1e-6
    bins = [0] * n
    for t, _ in at:
        bins[min(n - 1, int((t - first[0]) / step))] += 1
    cells = [c for c in names.added.values() if c.kind == "clock"]
    return {"first": first[0], "last": last[0], "first_at": first[1].label or first[1].name, "last_at": last[1].label or last[1].name, "registers": len(at), "cells": len(cells), "bins": bins, "step": step}
