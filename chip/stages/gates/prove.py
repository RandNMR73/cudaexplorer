"""Whether the gates do what the source says. Yosys compares each block's gates with the block as it was read, before anything was made simpler: registers and ports
are matched by name, and a solver shows that both give every one the same next value, from any state in which they agree.

Nothing of the design is run. What a block holds, and a memory left whole, is taken out of both sides and its pins compared; so blocks are proven one by one."""
from __future__ import annotations

import itertools
import json
import re

from . import flow
from .flow import quoted
from .version import zeros

LIMIT = 300                                                             # seconds for one block


def run(job, v) -> dict:
    out, found = v.out, []
    models = [f"read_liberty -overwrite -ignore_miss_func -ignore_miss_dir -ignore_miss_data_latch {quoted(f)}" for f in v.lib.unzipped(out)]
    todo = [m for m in v.after if v.copies[m]]
    index = {m: f"part{i}" for i, m in enumerate(todo)}                 # plain names: a parameter's value can be part of a module's own
    # The source once more, with its memories treated as the gates' were
    code, said = flow.yosys(job, "gold", [f"read_rtlil {quoted(out / 'source.il')}", "memory -nomap -nordff", f"write_rtlil -readable {quoted(out / 'gold.il')}"], LIMIT)
    if not code:
        (out / "gold.il").write_text(flow.marked((out / "gold.il").read_text(), v.built, v.kept))
        boxed = [f"chtype -set {flow.box_name(m)} */a:kept={i}" for i, m in enumerate(v.kept, 1)]
        code, said = flow.yosys(job, "gold2", [f"read_rtlil {quoted(out / 'gold.il')}", "memory_map */a:built", *boxed, f"write_json {quoted(out / 'gold.json')}"], LIMIT)
    if code:
        return {"status": "unknown", "answer": "The proof couldn't start.", "messages": [], "caveats": [said[-300:]], "blocks": []}
    gold, gates = (flow.modules(out / f"{x}.json") for x in ("gold", "gates"))
    boxes = {}
    past = set()
    for m in todo:
        zero = zeros(gold[m])
        turned(gold[m], gates[m], {c: v.held[m][c] for c in v.turned[m]}, v.lib.cells)
        for c in gold[m]["cells"].values():
            if c["type"] in {flow.box_name(x) for x in v.kept}:
                past |= in_step(c, gold[m], next(g for g in gates[m]["cells"].values() if g["type"] == c["type"]), gates[m], zero)
                boxes[c["type"]] = box(c["type"], c)
        for name, n in gates[m]["netnames"].items():                    # a register that Yosys made narrower: bits that it left out because they are always 0 are proven to be, with the rest
            more = gold[m]["netnames"].get(name, {"bits": []})["bits"][len(n["bits"]):]
            if more and not n.get("hide_name") and name not in gates[m]["ports"] and all(map(zero, more)):
                n["bits"] = [*n["bits"], *["0"] * len(more)]
    (out / "boxes.v").write_text("".join(boxes.values()))
    for name, mods in (("gold", gold), ("gates", gates)):
        for m in mods.values():
            for c in m["cells"].values():
                c["type"] = index.get(c["type"], c["type"])
    for m in todo:
        once(gold[m], gates[m], v.registers.get(m, {}))
    for name, mods in (("gold", gold), ("gates", gates)):
        (out / f"{name}.named.json").write_text(json.dumps({"modules": {index[m]: mods[m] for m in todo}}))
    for m in todo:
        job.say(f"Proving {v.title(m)}…")
        part = index[m]
        side = lambda name, more=(): [f"read_json {quoted(out / (name + '.named.json'))}", *([f"read_verilog -lib {quoted(out / 'boxes.v')}"] if v.kept else []), "delete */t:$scopeinfo", f"expose -evert {part}/t:part* {part}/t:memory_*",       # noqa: E731
                                      *(f"delete {p}" for p in index.values() if p != part), *([f"delete {flow.box_name(x)}" for x in v.kept]), *more, f"rename {part} {name}"]
        lines = [*side("gold", [f"opt_clean {part}"]), "design -stash gold", *side("gates", [*models, f"hierarchy -top {part}", "flatten", "opt_clean"]), "design -stash gates",
                 "design -copy-from gold gold", "design -copy-from gates gates", "async2sync", "equiv_make gold gates both", "hierarchy -top both", "opt_clean", "equiv_simple -undef -short", "equiv_simple -undef",
                 "equiv_induct -undef", "equiv_status"]
        try:
            code, said = flow.yosys(job, "prove", lines, LIMIT)
        except flow.Refused:
            code, said = None, ""
        got = re.findall(r"Found (\d+) \$equiv cells in both:\s*\n\s*Of those cells (\d+) are proven and (\d+) are unproven", said)
        row = {"block": v.title(m), "status": "not settled", "compared": 0, "open": []}
        if got:
            row["compared"], proven = int(got[-1][0]), int(got[-1][1])
            row["status"] = "proven" if proven == row["compared"] and proven else "not settled"
            row["open"] = sorted({x.replace("\\", "").replace("_gold", "") for x in re.findall(r"Unproven \$equiv \S+: (\S+(?: \[\d+\])?) ", said)})[:40]
        elif code is None:
            row["why"] = f"it took over {LIMIT // 60} minutes"
        else:
            row["why"] = next((x["text"] for x in flow.SAID.finditer(said) if x["level"] == "ERROR"), "Yosys stopped")[:300]
        found.append(row)
    good = [r for r in found if r["status"] == "proven"]
    open_ = [r for r in found if r["status"] != "proven"]
    messages = [{"level": "warning", "file": None, "line": None, "code": "UNPROVEN", "text": f"{r['block']} isn't proven equal to its source"
                 + (f": {', '.join(r['open'][:8])}{' and more' if len(r['open']) > 8 else ''} can differ in some state, which may be one the chip never gets into." if r["open"] else f": {r.get('why', 'no reason was given')}.")} for r in open_]
    n = sum(r["compared"] for r in good)
    return {"status": "unknown" if open_ else "pass", "blocks": found, "messages": messages,
            "answer": f"The gates are proven to do what the source says ({n:,} bits compared)." if not open_ else f"{len(good)} of {len(found)} blocks are proven to do what the source says.",
            "caveats": [*(f"The proof leaves out addresses past the end of {x}. There the source reads nothing certain and writes nothing, while the gates go round to the memory's start." for x in sorted(past)),
                        "The proof starts from a state in which the source and the gates agree, as after a reset. It takes the process's cells to do what their library says, and Yosys to have read the source rightly."]}


def turned(was, now, cells, library):
    """A register whose cell gives the opposite of its bit gets the bit itself back, under its name, so that both sides can be compared by it: the cell, an inverter, the named
    wire, a second inverter, and then what the cell drove. Two inverters change nothing."""
    new = itertools.count(1 + max((b for n in now["netnames"].values() for b in n["bits"] if isinstance(b, int)), default=1))
    for cell, (name, k) in cells.items():
        pins = now["cells"].get(cell, {}).get("connections", {})
        pin = next((p for p in pins if pins[p] and library[now["cells"][cell]["type"]].pins.get(p) == "output"), None)
        if pin is None or name not in was["netnames"] or name in now["ports"]:
            continue
        (old,), own, bit = pins[pin], next(new), next(new)
        pins[pin] = [own]
        for a, y, what in ((own, bit, "is"), (bit, old, "not")):
            now["cells"][f"$turned${cell}${what}"] = {"type": "$_NOT_", "port_directions": {"A": "input", "Y": "output"}, "connections": {"A": [a], "Y": [y]}, "parameters": {}, "attributes": {}}
        bits = now["netnames"].setdefault(name, {"hide_name": 0, "bits": [], "attributes": {}})["bits"]
        bits += [None] * (k + 1 - len(bits))
        bits[k] = bit


def once(was, now, registers):
    """Leave each wire one name to be compared by. Where the gates have one wire for two of the source's, Yosys would take each as the proof of the other, and get nowhere."""
    used = [set(), set()]
    for mod, bits in zip((was, now), used):
        bits.update(b for p in mod["ports"].values() for b in p["bits"])
        new = itertools.count(1 + max((b for n in mod["netnames"].values() for b in n["bits"] if isinstance(b, int)), default=1))
        for name, c in list(mod["cells"].items()):                      # what goes into a block or a memory gets a wire of its own, so that it is compared, and nothing else through it
            if c["type"].startswith(("part", "memory_")):
                for pin, x in c["connections"].items():
                    if c.get("port_directions", {}).get(pin) == "output" or pin == "RD_DATA" or not x:
                        continue
                    own = [next(new) for _ in x]
                    mod["cells"][f"own.{name}.{pin}"] = {"type": "$or", "port_directions": {"A": "input", "B": "input", "Y": "output"}, "connections": {"A": x, "B": ["0"], "Y": own},
                                                         "parameters": {k: f"{n:032b}" for k, n in (("A_SIGNED", 0), ("B_SIGNED", 0), ("A_WIDTH", len(x)), ("B_WIDTH", 1), ("Y_WIDTH", len(x)))}, "attributes": {}}
                    c["connections"][pin] = own
    names = [n for n in was["netnames"] if n in now["netnames"] and n not in was["ports"]]
    for name in sorted(names, key=lambda n: n not in registers):        # registers first
        pairs = list(zip(was["netnames"][name]["bits"], now["netnames"][name]["bits"]))
        free = [k for k, pair in enumerate(pairs) if None not in pair and not any(b in u for b, u in zip(pair, used))]
        if len(free) < len(pairs):                                      # the bits that nothing else speaks for get names of their own
            for mod, i in ((was, 0), (now, 1)):
                del mod["netnames"][name]
                mod["netnames"].update({f"{name}[{k}]": {"hide_name": 0, "bits": [pairs[k][i]], "attributes": {}} for k in free})
        for pair in pairs:
            for b, u in zip(pair, used):
                if isinstance(b, int):
                    u.add(b)


def in_step(old, was, new, now, zero) -> set:
    """Put a memory's reads in the order they have in the gates, found by the signals they feed. An address may have lost bits
    in the gates that no word of the memory needs. If those are always 0 in the source, nothing changes. If not, only addresses inside the memory are compared, and the memory's name is given back.
    What can't be matched stays as it is, and isn't proven then."""
    def fed(cell, mod, ports):
        at = {}
        for name, n in mod["netnames"].items():
            for k, b in enumerate(n["bits"]):
                at.setdefault(b, set()).add((name, k))
        data = cell["connections"]["RD_DATA"]
        width = len(data) // ports
        return [set().union(*(at.get(b, set()) for b in data[i * width:(i + 1) * width] if isinstance(b, int))) for i in range(ports)]
    n = len(new["connections"]["RD_EN"])
    if len(old["connections"]["RD_EN"]) != n:
        return set()
    a, b = fed(old, was, n), fed(new, now, n)
    order = [[i for i in range(n) if a[i] & want] for want in b]
    if any(len(x) != 1 for x in order) or len({x[0] for x in order}) != n:
        return set()
    past = set()
    for pin, bits in old["connections"].items():
        if pin.startswith("RD_"):
            each = len(bits) // n
            parts = [bits[i * each:(i + 1) * each] for (i,) in order]
        else:
            parts = [bits]
        old["connections"][pin] = [x for y in parts for x in y]
    for pin in ("RD_ADDR", "WR_ADDR"):
        ports = n if pin == "RD_ADDR" else len(new["connections"]["WR_CLK"])
        each, keep = len(old["connections"][pin]) // ports, len(new["connections"][pin]) // ports
        words = [old["connections"][pin][i * each:(i + 1) * each] for i in range(ports)]
        if not all(zero(b) for w in words for b in w[keep:]):
            past.add(old["type"])
        old["connections"][pin] = [b for w in words for b in w[:keep]]
    return past


def box(name, cell) -> str:
    """An empty module with the pins of a memory that was left whole."""
    pins = [f"{'output' if p == 'RD_DATA' else 'input'} [{len(bits) - 1}:0] {p}" for p, bits in cell["connections"].items() if bits]
    return f"module {name} ({', '.join(pins)}); endmodule\n"
