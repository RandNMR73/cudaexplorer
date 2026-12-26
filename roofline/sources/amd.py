"""A point for a kernel run in AMD's emulator (amd/): what it does is counted, and there is no time, because the emulator has none.

  operations  simulated: each instruction's runs and the lanes that were on, from the emulator
  bytes       simulated at the first cache and in LDS; modelled below, by the cache simulator (amd/amdcache.py)
  time        not known. So the point has a place from left to right, and no height: the roof says what it could reach, not how far it is
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in ("cpu", "amd"):
    sys.path.append(str(ROOT / _p))
import amdcache  # noqa: E402
import amdemu  # noqa: E402
import amdtrace  # noqa: E402

TRACE = (400_000, 400_000)          # steps and addresses kept, for the caches
ONE = re.compile(r"v_(pk_)?(add|sub|subrev|mul|mul_legacy|max|min|max_num|min_num|maximum|minimum|fma|fmac|mad|mac|fmamk|fmaak|madmk|madak|rcp|rsq|sqrt|exp|log|sin|cos|rcp_iflag|div_fmas|fma_mix|fma_mixlo|fma_mixhi|mad_mix)_(f64|f32|f16|bf16)(?![a-z0-9])")
FUSED = ("fma", "fmac", "mad", "mac", "fmamk", "fmaak", "madmk", "madak", "div_fmas", "fma_mix", "fma_mixlo", "fma_mixhi", "mad_mix")
SPECIAL = ("rcp", "rsq", "sqrt", "exp", "log", "sin", "cos", "rcp_iflag")
MATRIX = re.compile(r"v_mfmac?_[a-z]+\d+_(4x4|8x8|16x16|32x32)x(\d+)(?:_(\d+)b)?_?(f32|xf32|bf16|f16|fp8|bf8|f8|i8)(?![a-z0-9]|_1k)")
BLOCKS = {"4x4": 4, "16x16": 1}                     # how many results of that size fill a wave's 64 lanes, when the name doesn't say
DOT = re.compile(r"v_dot(\d)c?_\w+?_(f16|bf16|i8|u8|iu8|i16)(?![a-z0-9])")
TYPES = {"xf32": "tf32", "bf8": "fp8", "f8": "fp8", "u8": "i8", "iu8": "i8"}


def ops(op):
    """[(type, form, how, operations a lane)] of a vector instruction; RDNA's v_dual_ holds two."""
    op = op.split("\t")[0]
    if op.startswith("v_dual_"):
        return []                                           # its halves are asked for one by one, in _halves
    m = MATRIX.match(op)
    if m:
        side, blocks = int(m[1].split("x")[0]), int(m[3] or 0) or BLOCKS.get(m[1])
        return [(TYPES.get(m[4], m[4]), "matrix", "matrix", 2 * side * side * int(m[2]) * blocks // 64)] if blocks else []
    m = DOT.match(op)
    if m:
        return [(TYPES.get(m[2], m[2]), "vector", "dot", 2 * int(m[1]))]
    m = ONE.match(op)
    if not m:
        return []
    twice = 2 if m[1] else 1
    how = "fma" if m[2] in FUSED else "special" if m[2] in SPECIAL else "add"
    return [(m[3], "vector", how, twice * (2 if how == "fma" else 1))]


def counted(text):
    out = []
    for half in text.split("::"):
        op = half.strip().split()[0] if half.strip() else ""
        out += ops(op.replace("v_dual_", "v_", 1))
    return out


def points(source, chip="gfx942", lang="cl", kernel=None, flags="-O3", inputs=None):
    got = amdemu.run(source, chip=chip, flags=flags, lang=lang, kernel=kernel, inputs=inputs, trace=TRACE)
    if got.get("problem") and not got.get("instructions"):
        raise amdemu.Refused(got["problem"]["text"])
    return shaped(got, chip)


def shaped(got, chip):
    rows, size = got["built"]["rows"], got["wave_size"]
    done, slots, box, unknown, notes = Counter(), Counter(), {}, set(), []
    for i, a in got["at"].items():
        text = rows[i]["text"]
        what = counted(text)
        if text.startswith("v_mfma") and not what:
            unknown.add(text.split("\t")[0].split()[0])
        for type_, form, how, n in what:
            key = f"{type_}.{form}.{how}"
            done[key] += (a["runs"] * size if form == "matrix" else a["lanes"]) * n       # a matrix instruction takes no notice of the lanes that are off
            slots[key] += a["runs"] * size * n
        if a["space"] and a["bytes"]:
            level = {"g": "l1", "f": "l1", "l": "shared"}.get(a["space"])
            if level:
                b = box.setdefault(level, {"read": 0, "written": 0, "source": "simulated"})
                how = a["how"] or "r"
                b["read"] += a["bytes"] if how != "w" else 0
                b["written"] += a["bytes"] if how != "r" else 0
    if "l1" in box:
        try:
            tr = amdtrace.simulated(got)
            levels = {x["id"]: x for x in amdcache.document(tr)["levels"]}
            chain = [k for k in ("vl1", "vl0") if k in levels]
            # what a level brings in came through the one below it. The run ends with written lines still in the caches: they count as going down once
            for level, above in (("l2", chain[0] if chain else None), ("l3", "l2"), ("mem", "l3" if "l3" in levels else "l2")):
                into = levels.get(above, {}).get("bytes_in")
                if into is not None and (level in levels or level == "mem"):
                    box[level] = {"read": into, "written": box["l1"]["written"], "source": "modelled"}
        except (amdtrace.Refused, KeyError, IndexError) as err:
            notes.append(f"The levels below the first cache aren't known for this run: {err}")
    if unknown:
        notes.append(f"Not counted, because what they do isn't known here: {', '.join(sorted(unknown))}.")
    notes.append(f"AMD's emulator ran {got['items']:,} work-items from empty caches. It says how often each instruction ran and never how long, so this point has no height.")
    point = {"id": "whole", "name": got["kernel"], "line": None, "seconds": None, "cycles": None, "time": "unknown", "ops": dict(done), "ops_source": "simulated", "bytes": box}
    if sum(slots.values()) > sum(done.values()):
        point["slots"] = dict(slots)
    return {"points": [point], "log": [], "chip": chip, "function": got["kernel"], "notes": notes, "source": None}
