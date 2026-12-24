"""Whether the gates do what the source says. Yosys compares each block's gates with the block as it was read, before anything was made simpler: registers and ports
are matched by name, and a solver shows that both give every one the same next value, from any state in which they agree.

Nothing of the design is run. What a block holds, and a memory left whole, is taken out of both sides and its pins compared; so blocks are proven one by one."""
from __future__ import annotations

import json
import re

from . import flow
from .flow import quoted

LIMIT = 300                                                             # seconds for one block


def run(job, v) -> dict:
    out, found = v.out, []
    (out / "boxes.v").write_text("".join(box(m, v) for m in v.kept))
    models = [f"read_liberty -overwrite -ignore_miss_func -ignore_miss_dir -ignore_miss_data_latch {quoted(f)}" for f in v.lib.unzipped(out)]
    todo = [m for m in v.after if v.copies[m]]
    index = {m: f"part{i}" for i, m in enumerate(todo)}
    # The source once more, with its memories treated as the gates' were. Names that a script would trip over are replaced first
    code, said = flow.yosys(job, "gold", [f"read_rtlil {quoted(out / 'source.il')}", "memory -nomap -nordff", f"write_rtlil -readable {quoted(out / 'gold.il')}"], LIMIT)
    if code:
        return {"status": "unknown", "answer": "The proof couldn't start.", "messages": [], "caveats": [said[-300:]], "blocks": []}
    (out / "gold.il").write_text(flow.marked((out / "gold.il").read_text(), v.built, v.kept))
    boxed = [f"chtype -set {flow.box_name(m)} */a:kept={i}" for i, m in enumerate(v.kept, 1)]
    flow.yosys(job, "gold2", [f"read_rtlil {quoted(out / 'gold.il')}", "memory_map */a:built", *boxed, f"write_rtlil -readable {quoted(out / 'gold.il')}"], LIMIT)
    for side in ("gold", "gates"):
        text = (out / f"{side}.il").read_text() if side == "gold" else readable(job, out)
        (out / f"{side}.named.il").write_text(renamed(text, index))
    for m in todo:
        job.say(f"Proving {v.title(m)}…")
        part = index[m]
        side = lambda name, more=(): [f"read_rtlil {quoted(out / (name + '.named.il'))}", *([f"read_verilog -lib {quoted(out / 'boxes.v')}"] if v.kept else []), "delete */t:$scopeinfo", f"expose -evert {part}/c:*",       # noqa: E731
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
            "caveats": ["The proof starts from a state in which the source and the gates agree, as after a reset. It takes the process's cells to do what their library says, and Yosys to have read the source rightly."]}


def readable(job, out) -> str:
    flow.yosys(job, "gates2", [f"read_rtlil {quoted(out / 'gates.il')}", f"write_rtlil -readable {quoted(out / 'gates2.il')}"], LIMIT)
    return (out / "gates2.il").read_text()


def renamed(text, index) -> str:
    """The same netlists with plain names for the modules."""
    out = []
    for line in text.splitlines():
        words = line.split(" ")
        if line.startswith("module ") and words[1].lstrip("\\") in index:
            line = "module \\" + index[words[1].lstrip("\\")]
        elif line.startswith("  cell ") and words[3].lstrip("\\") in index:
            words[3] = "\\" + index[words[3].lstrip("\\")]
            line = " ".join(words)
        out.append(line)
    return "\n".join(out) + "\n"


def box(m, v) -> str:
    """An empty module with the pins of a memory that was left whole."""
    cell = v.read.words[m["module"]]["cells"][m["cell"]]["connections"]
    pins = [f"{'output' if p == 'RD_DATA' else 'input'} [{len(bits) - 1}:0] {p}" for p, bits in cell.items() if bits]
    return f"module {flow.box_name(m)} ({', '.join(pins)}); endmodule\n"
