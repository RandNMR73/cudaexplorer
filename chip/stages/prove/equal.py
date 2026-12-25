"""Two versions of a block side by side: the same inputs go into both, and every output must be the same in every cycle."""
from __future__ import annotations

from chipsuite import Refused

from .net import FF, HIDDEN, Net
from .proof import Item

SIDES = ("first", "second")


def pair(a, b) -> tuple:
    """(one net with both in it, the output names, notes). The inputs keep their names; everything else is first.NAME or second.NAME."""
    notes, inputs = [], {n: p["bits"] for n, p in a.ports.items() if p["direction"] == "input"}
    theirs = {n: p["bits"] for n, p in b.ports.items() if p["direction"] == "input"}
    if any(p["direction"] == "inout" for x in (a, b) for p in x.ports.values()):
        raise Refused("Blocks with inout ports can't be compared here.")
    for n in sorted(set(inputs) | set(theirs)):
        if n not in inputs or n not in theirs:
            raise Refused(f"Only the {'second' if n in theirs else 'first'} version has the input {n}. Both need the same inputs.")
        if len(inputs[n]) != len(theirs[n]):
            raise Refused(f"The input {n} has {len(inputs[n])} bits in the first version and {len(theirs[n])} in the second.")
    outs = {n: [p["bits"] for p in (a.ports[n], b.ports[n])] for n, p in a.ports.items() if p["direction"] == "output" and n in b.ports}
    for x, y, who in ((a, b, "first"), (b, a, "second")):
        only = [n for n, p in x.ports.items() if p["direction"] == "output" and n not in y.ports]
        if only:
            notes.append(f"Only the {who} version has the output {', '.join(only)}, so that wasn't compared.")
    for n, (x, y) in outs.items():
        if len(x) != len(y):
            raise Refused(f"The output {n} has {len(x)} bits in the first version and {len(y)} in the second.")
    if not outs:
        raise Refused("The two versions have no output of the same name.")
    same = {t: m for n in inputs for t, m in zip(theirs[n], inputs[n])}
    moved = lambda w: [b_ if isinstance(b_, str) else same.get(b_, b_ + a.last) for b_ in w]       # noqa: E731
    cells, names = {}, {n: {"hide_name": 0, "bits": w, "attributes": {}} for n, w in inputs.items()}
    for net, side, to in ((a, "first", list), (b, "second", moved)):
        for n, c in net.cells.items():
            p = dict(c["parameters"])
            if "MEMID" in p:
                p["MEMID"] = f"\\{side}.{p['MEMID'].lstrip(chr(92))}"
            cells[f"{side}.{n}"] = {**c, "parameters": p, "connections": {k: to(w) for k, w in c["connections"].items()}}
        for n, w in net.names.items():
            if n not in inputs:
                names[f"{side}.{n}"] = {**w, "bits": to(w["bits"])}
    ports = {n: {"direction": "input", "bits": w} for n, w in inputs.items()}
    both = Net({"modules": {"pair": {"attributes": {"top": 1}, "ports": ports, "cells": cells, "netnames": names}}}, "pair")
    return both, {n: [x, moved(y)] for n, (x, y) in outs.items()}, notes


def twins(net) -> dict:
    """Name -> (its bits in the first, in the second, is it a register in both), for every signal inside that has the same name and size in both."""
    held = {b for c in net.cells.values() if FF.match(c["type"]) for b in c["connections"].get("Q", ())}
    out = {}
    for n, w in net.names.items():
        o = net.names.get("second." + n[6:]) if n.startswith("first.") and not HIDDEN.search(n) else None
        if o and len(o["bits"]) == len(w["bits"]) and w["bits"] != o["bits"]:
            out[n[6:]] = (w, o, set(w["bits"]) <= held and set(o["bits"]) <= held)
    return out


def items(net, outs, live, first) -> tuple:
    """(what to check, what to assume at the start). `first` is 1 in the very first cycle only."""
    checks, begin = [], []
    for k, (n, (x, y)) in enumerate(outs.items()):
        checks.append(Item(f"kx_out{k}", "assert", f"{n} is the same in both", net.gate("$eq", x, y), live, "equal", n))
    for k, (n, (x, y, held)) in enumerate(twins(net).items()):
        if n in outs or k > 400:
            continue
        same = net.gate("$eq", x["bits"], y["bits"])
        checks.append(Item(f"kx_same{k}", "assert", f"{n} is the same in both", same, live, "helper", n))
        if held and "init" not in x["attributes"] and "init" not in y["attributes"]:
            begin.append(Item(f"kx_begin{k}", "assume", f"{n} starts the same in both", same, first, "start", n))
    return checks, begin
