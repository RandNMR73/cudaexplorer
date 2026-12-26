"""Points for a Tenstorrent performance report: one for each operation, in the order they ran.

  operations  worked out from the shapes of the operation's tensors: 2 x M x K x N for a matrix multiply, one an element for an element-by-element one
  bytes       worked out from the shapes: each tensor kept in DRAM is read, or written, once. A data mover that reads it again isn't seen
  time        measured: from the first core's start to the last one's end, in the device's own log
  its limit   the cores it ran on, at the fidelity it ran with: LoFi takes one pass of the matrix engine, HiFi2 two, HiFi3 three, HiFi4 four
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "perf"))
sys.path.append(str(ROOT))

PHASES = {"LOFI": 1, "HIFI2": 2, "HIFI3": 3, "HIFI4": 4}
TILE = {"BFLOAT16": 2048, "BFLOAT8_B": 1088, "BFLOAT4_B": 576, "FLOAT32": 4096, "UINT32": 4096, "INT32": 4096, "UINT16": 2048}       # bytes of 32 x 32 numbers, with their shared exponents
NUMBER = {"BFLOAT16": 2, "FLOAT32": 4, "UINT32": 4, "INT32": 4, "UINT16": 2, "UINT8": 1}
ELEMENT = re.compile(r"binary|unary|eltwise|ternary", re.I)


def logs_number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return 0


class Refused(Exception):
    """Something the person or agent can act on. The text says how."""


def _logs():
    from backends.tt import chips, logs
    return logs, chips


def _tensor(row, which):
    """(W, Z, Y, X), type, whether it lives in DRAM, its bytes; None when the report has no such tensor."""
    dims = []
    for axis in "WZYX":
        said = row.get(f"{which}_{axis}_PAD[LOGICAL]") or row.get(f"{which}_{axis}")
        m = re.match(r"\s*(\d+)", said or "")
        if not m:
            return None
        dims.append(int(m[1]))
    type_, layout = (row.get(f"{which}_DATATYPE") or "").upper(), row.get(f"{which}_LAYOUT") or "TILE"
    count = dims[0] * dims[1] * dims[2] * dims[3]
    size = None
    if layout == "TILE" and type_ in TILE:
        size = dims[0] * dims[1] * (-(-dims[2] // 32)) * (-(-dims[3] // 32)) * TILE[type_]
    elif type_ in NUMBER:
        size = count * NUMBER[type_]
    return {"dims": dims, "type": type_, "dram": "DRAM" in (row.get(f"{which}_MEMORY") or ""), "bytes": size, "count": count}


def work(op, row):
    """(operations, how, what was counted) of an operation, or (None, "", why not)."""
    a, b = _tensor(row, "INPUT_0"), _tensor(row, "INPUT_1")
    out = _tensor(row, "OUTPUT_0")
    if re.search("matmul", op, re.I) and a and b:
        w, z, m, k = a["dims"]
        if "'transpose_a': 'true'" in (row.get("ATTRIBUTES") or ""):
            m, k = k, m
        n = b["dims"][2] if "'transpose_b': 'true'" in (row.get("ATTRIBUTES") or "") else b["dims"][3]
        return 2 * w * z * m * k * n, "matrix", f"2 x {w * z * m:,} x {k:,} x {n:,}"
    if ELEMENT.search(op) and out:
        return out["count"], "add", "one an element of the result"
    return None, "", "the report doesn't say how much arithmetic this kind of operation does"


def points(path):
    logs, chips = _logs()
    try:
        log = logs.load(Path(path))
    except logs.BadLog as err:
        raise Refused(str(err)) from None
    return shaped(log, chips.find(log.arch))


def shaped(log, chip):
    if not chip:
        raise Refused(f"There are no numbers here for a chip called {log.arch}.")
    out, notes, begin = [], [], min((r.start for r in log.runs), default=0)
    ident = "wormhole" if chip.id.startswith("wormhole") else chip.id
    import json
    facts = json.loads((ROOT / "chips" / f"{ident}.json").read_text())["facts"]
    one = {}
    for how, unit, name in (("matrix", "matrix", "MVMUL at"), ("add", "matrix", "Element-wise multiply at")):
        f = next((f for f in facts if f["unit"] == unit and f["name"].startswith(name)), None)
        if f:
            ghz = float(re.search(r"at ([\d.]+) GHz", f["name"])[1])
            one[how] = f["value"] * 1e12 / (ghz * 1e9)       # operations a cycle in one Tensix, one pass
    for i, run in enumerate(log.runs):
        row, seen = run.row, len(run.cores)
        if not seen:
            continue
        cores = max(seen, int(logs_number(row.get("CORE COUNT"))))
        if cores > seen:
            notes.append(f"{run.op}: the log holds {seen} of its {cores} cores, so its time is from those, and a later core isn't seen.")
        seconds = (run.end - run.start) / log.clock
        n, how, said = work(run.op, row)
        phases = PHASES.get((row.get("MATH FIDELITY") or "").upper())
        ops = {f"block.matrix.{how}": n} if n else {}
        own, bytes_ = [], {}
        if n and how in one and phases:
            rate = one[how] / phases * cores * log.clock
            own.append({"id": "arithmetic", "what": f"the matrix engines of its {cores} cores, {phases} pass{'es' if phases > 1 else ''} each", "seconds": n / rate, "certain": False, "count": "modelled", "ceiling": [], "ceiling_source": ["modelled"], "rate": rate,
                        "notes": [f"{said} operations; {one[how]:,.0f} a cycle in a core and pass, at {log.clock / 1e9:.2f} GHz"]})
        read = [t for t in (_tensor(row, f"INPUT_{k}") for k in range(3)) if t and t["dram"]]
        wrote = [t for t in (_tensor(row, "OUTPUT_0"),) if t and t["dram"]]
        # an embedding picks a few rows of its table, so the table's size says nothing about what was read
        if all(t["bytes"] for t in read + wrote) and (read or wrote) and not re.search("embedding|slice|pad|gather|scatter", run.op, re.I):
            bytes_["mem"] = {"read": sum(t["bytes"] for t in read), "written": sum(t["bytes"] for t in wrote), "source": "modelled"}
        elif row:
            bytes_["mem"] = {"read": None, "written": None, "source": "unknown"}
        out.append({"id": f"op{i}", "name": run.op or f"program {run.label}", "line": run.calls[0][1] if run.calls else None, "seconds": seconds, "cycles": None, "time": "measured", "ops": ops, "ops_source": "modelled" if n else "unknown", "bytes": bytes_, "own": own,
                    "start": (run.start - begin) / log.clock, "cores": cores, "note": said})
    if not out:
        raise Refused("This report holds no operation that ran.")
    whole = sum(p["seconds"] for p in out)
    for p in out:
        p["share"] = p["seconds"] / whole if whole else None
    if any(not p["ops"] for p in out):
        notes.append("Operations whose arithmetic the report doesn't say have no place on the chart. They are in the list with their time.")
    notes.append("Operations and bytes are worked out from the tensors' shapes, not counted by the hardware.")
    notes += list(log.notes)
    timed = sorted((p for p in out if p["ops"] and p["bytes"].get("mem", {}).get("read") is not None), key=lambda p: p["start"])
    return {"points": out, "log": timed if len(timed) > 1 else [], "chip": ident, "function": None, "notes": notes, "source": None}
