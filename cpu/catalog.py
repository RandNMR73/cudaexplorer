"""The chips a kernel can be built for by name, from the data files in cpu/processors: what each one is, whose timing table LLVM uses for it, and
where its code can run on this Mac. ADDING.md there says how to add one without touching code.

core.py takes its TARGETS and MODELS from here, so a chip in a data file is at once on the page, in `bench`, in `lower` and in `across`.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

DATA = Path(__file__).resolve().parent / "processors"
FILES = ("amd", "intel", "arm", "riscv")


def _read(name):
    return json.loads((DATA / f"{name}.json").read_text())


WIDE = {"flags": ["-mprefer-vector-width=512"], "note": "Clang uses 256-bit vectors on this chip unless told otherwise, as here. Modelled without any drop in clock speed, which some of these chips have during 512-bit work."}


def _chips():
    """Every chip, and after each one marked `wide` the same chip built for its full vector width."""
    for f in FILES:
        for c in _read(f)["chips"]:
            yield c["id"], c
            if c.get("wide"):
                yield c["id"] + "-512", {**c, "id": c["id"] + "-512", "name": c["name"] + ", 512-bit", "flags": c["flags"] + WIDE["flags"], "note": WIDE["note"], "same_as": c["id"]}


CHIPS = dict(_chips())
RUNNERS = _read("runners")["runners"]
MADE = _read("tables")                      # tables.py wrote it from the installed LLVM
DOUBTS = {x["name"]: x["doubt"] for d in _read("names").values() if isinstance(d, dict) for x in d.values() if "doubt" in x}


def runner_path(ident):
    """The program behind a runner, or None when it isn't installed. Rosetta 2 is core's to look for."""
    tool = RUNNERS[ident].get("tool")
    return shutil.which(tool, path="/opt/homebrew/bin:/usr/local/bin:/usr/bin") if tool else ""


def table(arch, cpu, core=None):
    """{table, own, warn, doubt} for one of LLVM's names. Own: LLVM's authors wrote it for this chip, or for the core this chip is built from."""
    x = MADE["chips"].get(arch, {}).get(cpu)
    if x is None:
        return {"table": None, "own": None, "warn": f"Nobody has worked out which table LLVM uses for {cpu}. Run python3 cpu/processors/tables.py."}
    if not x["table"]:
        return {"table": None, "own": False, "warn": f"LLVM {MADE['llvm']} has no timing table for this chip, so there is nothing to model it with."}
    own = x["of"] in (cpu, core)
    return {"table": x["table"], "own": own,
            **({"doubt": DOUBTS[x["table"]]} if x["table"] in DOUBTS else {}), "warn": DOUBTS.get(x["table"], "") if own else f"Borrowed: LLVM {MADE['llvm']} has no table of this chip's own and uses the one for {x['table']}. The number describes that chip's ports."}


def targets():
    """The chips in the form core.TARGETS has. `runs` is whether something installed here can run it; `runs_in` says what."""
    out = {}
    for c in CHIPS.values():
        have = [r for r in c["runs_in"] if runner_path(r) is not None]
        out[c["id"]] = {"arch": c["arch"], "label": c["name"], "flags": c["flags"], "runs": bool(have), "runs_in": have, "chip": c["id"], "maker": c["maker"], "vector": c["vector"], "bits": c["bits"],
                        "sold_as": c.get("sold_as", ""), "note": c.get("note", ""), "same_as": c.get("same_as"), "cpu": c["cpu"], "places": [RUNNERS[r]["label"] for r in have], **table(c["arch"], c["cpu"], c.get("core"))}
        if not have:
            out[c["id"]]["why"] = "This Mac needs " + " or ".join(sorted({RUNNERS[r].get("tool", r) for r in c["runs_in"]})) + " to run this build: brew install " + ("bochs" if c["arch"] == "x86_64" else "qemu") + "."
    return out


def models(known):
    """`known` (core.MODELS) with every chip here that it doesn't name yet. What it already says stays."""
    for c in CHIPS.values():
        rows = known.setdefault(c["arch"], [])
        if all(m["id"] != c["cpu"] for m in rows):
            t = table(c["arch"], c["cpu"], c.get("core"))
            rows.append({"id": c["cpu"], "label": c["name"], "table": t["table"], **({"warn": t["warn"]} if t["warn"] else {})})
    return known


def older(version):
    """What to say when the tables were worked out for another LLVM than the one that answers now."""
    return f"The table names were worked out for LLVM {MADE['llvm']}, and LLVM {version} is installed. Run python3 cpu/processors/tables.py." if version and version != MADE["llvm"] else ""
