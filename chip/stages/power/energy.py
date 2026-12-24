"""What each change of each wire costs. The changes are written down as a SAIF file, the usual form for that, and OpenSTA works out every cell's power from it with the library's tables.

It is asked several times: for the whole stretch of the run; for a run in which only the clock moves, which tells the clock's share of each register; and for each moment of the run."""
from __future__ import annotations

import re

from .activity import ones

SCRIPT = r"""
proc total {} { set sum 0.0; foreach i $::insts { set sum [expr {$sum + [lindex [sta::instance_power $i $::scene] 3]}] }; return $sum }
set scene [sta::cmd_scene]
set insts [sta::network_leaf_instances]
proc cells {file} {
  set f [open $file w]
  foreach i $::insts { lassign [sta::instance_power $i $::scene] a b c d; puts $f "[get_full_name $i]\t$a\t$b\t$c\t$d" }
  close $f
}
"""


def volts(s) -> float:
    text = s.process.library.files[0]
    import gzip
    with (gzip.open(text, "rt") if str(text).endswith(".gz") else open(text)) as f:
        return float(re.search(r"nom_voltage\s*:\s*([\d.]+)", f.read())[1])


def token(name) -> str:
    return re.sub(r"([^A-Za-z0-9_])", r"\\\1", name)


def tree(flat, wires) -> dict:
    """{"pins": [(pin, net)], "in": {part of a name: the same again}} for each cell output and each input port whose wire is known."""
    root = {"pins": [], "in": {}}
    for port, (way, nets, low) in flat.ports.items():
        if way == "input":
            for k, n in enumerate(nets):
                if n in wires.value and n not in wires.clock_nets:
                    root["pins"].append((f"{port}[{k + low}]" if len(nets) > 1 else port, n))
    for name, (_, pins) in flat.cells.items():
        got = [(p if len(bits) == 1 else f"{p}[{k}]", n) for p, bits in pins.items() for k, n in enumerate(bits) if isinstance(n, int) and n in wires.value and n not in wires.clock_nets]
        if not got:
            continue
        at = root
        for part in name.split("/"):
            at = at["in"].setdefault(part, {"pins": [], "in": {}})
        at["pins"] += got
    return root


def saif(file, root, top, picoseconds, said):
    """`said(net)` gives (changes, part of the time at 1)."""
    out = [f'(SAIFILE (SAIFVERSION "2.0") (DIRECTION "backward") (DIVIDER / ) (TIMESCALE 1 ps) (DURATION {picoseconds})']
    known = {}

    def put(node, name):
        out.append(f"(INSTANCE {token(name)}")
        if node["pins"]:
            out.append("(NET")
            for pin, net in node["pins"]:
                if net not in known:
                    changes, high = said(net)
                    one = round(high * picoseconds)
                    known[net] = f"(T0 {picoseconds - one}) (T1 {one}) (TX 0) (TC {changes}) (IG 0))"
                out.append(f"({token(pin)} {known[net]}")
            out.append(")")
        for n, x in node["in"].items():
            put(x, n)
        out.append(")")
    put(root, top)
    out.append(")")
    file.write_text("\n".join(out) + "\n")


def ask(job, s, period, flat, wires, first, last, assumed, windows, most) -> dict:
    then, spans = SCRIPT, []
    ps = lambda cycles: max(1, round(cycles * period * 1000))           # noqa: E731
    if wires:
        root = tree(flat, wires)
        flips = {}

        def of(a, b):
            mask = (1 << b - a) - 1

            def said(net):
                if net not in flips:
                    flips[net] = wires.flips(net)
                f = flips[net]
                return (ones(f >> a & mask) if f else 0), ones(wires.value[net] >> a & mask) / (b - a)
            return said
        whole = of(first, last)
        saif(job.out / "run.saif", root, s.top, ps(last - first), whole)
        saif(job.out / "still.saif", root, s.top, ps(last - first), lambda n: (0, whole(n)[1]))
        n = max(1, min(windows, most // max(1, len(flat.cells)), (last - first) // 4))
        if n > 3:
            spans = [(first + (last - first) * i // n, first + (last - first) * (i + 1) // n) for i in range(n)]
        for i, (a, b) in enumerate(spans):
            saif(job.out / f"at{i}.saif", root, s.top, ps(b - a), of(a, b))
        q = f"-scope {s.top}"
        then += f"read_saif {q} run.saif\ncells run.tsv\nreport_activity_annotation\nputs \"@design [lindex [sta::design_power $scene] 3]\"\nread_saif {q} still.saif\ncells still.tsv\n"
        then += f'for {{set i 0}} {{$i < {len(spans)}}} {{incr i}} {{ read_saif {q} at$i.saif; puts "@at $i [total]" }}\n'
    else:
        then += (f"set_power_activity -input -activity {assumed:g} -duty 0.5\ncells run.tsv\nputs \"@design [lindex [sta::design_power $scene] 3]\"\n"
                 "set_power_activity -input -activity 0 -duty 0.5\nset_power_activity -global -activity 0 -duty 0.5\ncells still.tsv\n")
    said = s.run("power", period, then)
    now, still = table(job.out / "run.tsv"), table(job.out / "still.tsv")
    cells = {}
    for n, (internal, switching, leak) in now.items():
        clock = min(internal + switching, sum(still[n][:2]))
        cells[n] = (clock, internal + switching - clock, leak)
    for f in (*(p.name for p in job.out.glob("*.saif")), "run.tsv", "still.tsv"):
        (job.out / f).unlink(missing_ok=True)
    at = {int(i): float(w) for i, w in re.findall(r"^@at (\d+) (\S+)$", said, re.M)}
    m = re.search(r"^unannotated\s+(\d+)", said, re.M)
    return {"total": sum(sum(c) for c in cells.values()), "design": float(re.search(r"^@design (\S+)$", said, re.M)[1]), "cells": cells, "unannotated": int(m[1]) if m else 0,
            "windows": [{"first": a, "last": b, "watts": at[i]} for i, (a, b) in enumerate(spans)]}


def table(file) -> dict:
    out = {}
    for line in file.read_text().splitlines():
        name, a, b, c, _ = line.split("\t")
        out[name.replace("\\", "")] = (float(a), float(b), float(c))
    return out
