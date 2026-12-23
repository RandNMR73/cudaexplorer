"""Why a JAX program is slow on a Google TPU, from an XProf capture of it (made by tpu/colab.ipynb, or by jax.profiler).

A TPU's compiler schedules everything ahead of time, so a capture lists every operation each chip ran, back to back, with the arithmetic
it did and the bytes it read from main memory (HBM). The time is split over those operations; time with no program on the chip is
matched to what the host was doing.
"""
from __future__ import annotations

import collections
import hashlib
import importlib.util
import json
import os
import re
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [p for p in (str(HERE.parents[1]),) if p not in sys.path]
import backends  # noqa: E402

_spec = importlib.util.spec_from_file_location("perf_tpu_xplane", HERE / "xplane.py")
xplane = importlib.util.module_from_spec(_spec)
sys.modules["perf_tpu_xplane"] = xplane
_spec.loader.exec_module(xplane)

TITLE = "Google TPU"
SUFFIXES = (".pb", ".zip", ".py")
# A capture holds what the compiler (XLA) made, so the language it came from doesn't matter to the reader. JAX is the only one tried.
LANGUAGES = [{"name": n, "state": "untested", "note": "Any program XProf can record is read the same way."} for n in ("JAX", "PyTorch/XLA", "TensorFlow")]
CAPTURES = Path(os.environ.get("TPU_CAPTURES") or Path.home() / ".cache" / "kernel-explorer" / "tpu")
WINDOW = "kernel_explorer_window"
MOST = 1 << 30                  # bytes of one file in a zip: more than any capture, less than would fill the memory

# Not calibrated yet: these come from no measurement. They are to be set from the tuned programs' captures (planted/cases.json).
MEMORY_BOUND = 0.5              # an operation is waiting for memory when HBM's best speed alone explains this much of its time
GOOD_MATRIX = 0.35              # a matrix operation at this part of the chip's peak is doing what it can
CALIBRATED = False

LINKS = ("all-gather", "all-reduce", "all-to-all", "collective-permute", "collective-broadcast", "reduce-scatter")
HOST = ("infeed", "outfeed", "send", "recv")
LOADS = ("copy-start", "copy-done", "async-start", "async-done", "data formatting", "dynamic-slice", "dynamic-update-slice")
HOW = "Run tpu/colab.ipynb on a TPU in Colab or Kaggle and pass the zip it makes."

TRY = {
    "compute": "The matrix unit is busy. Do less arithmetic, or use bfloat16 if the values allow it.",
    "memory": "Put steps that read the same arrays into one jitted function, so each array is read from main memory once.",
    "occupancy": "Make the matrix sizes multiples of the matrix unit's side (128 on v5e, 256 on v6e), or batch small ones together.",
    "scalar": "Replace the loop over rows with one batched operation (jax.vmap, or a larger batch_size in jax.lax.map).",
    "transfer": "Keep the data on the chip that uses it: load it before the loop, or split the arrays along another dimension.",
    "launch": "Put the loop inside one jitted function with jax.lax.scan or fori_loop, so the host starts one program.",
    "overhead": "Keep the shapes the same between calls (pad to a fixed size), so the program is compiled once.",
}


def ready():
    return backends.Ready(True)


def targets():
    return [{"id": "capture", "name": "The TPU the capture came from", "source": "recorded"}]


@dataclass
class Op:
    name: str
    kind: str
    start: float
    seconds: float
    own: float                  # without the operations inside it
    flops: float
    hbm: float                  # bytes read from and written to main memory
    source: str
    inside: bool                # part of a loop
    text: str


def _accessed(raw):
    """Bytes in main memory from an operation's breakdown: XProf's MemoryAccessed is {operation, space, bytes}, and space 1 is HBM."""
    total = 0
    for _, kind, span in xplane.fields(raw):
        if kind == 2:
            got = {n: v for n, _, v in xplane.fields(raw, *span)}
            total += got.get(3, 0) if got.get(2) == 1 else 0
    return total


def _ops(line):
    """Every operation on a chip with its own time. A loop's numbers are its parts' numbers added up, so a parent keeps only its time."""
    events = sorted(line.events, key=lambda e: (e.start, -e.seconds))
    own, parents, stack, depth = [e.seconds for e in events], set(), [], []
    for i, e in enumerate(events):
        while stack and events[stack[-1]].start + events[stack[-1]].seconds <= e.start + 1e-12:
            stack.pop()
        depth.append(any(events[j].stats.get("hlo_category") == "while" for j in stack))
        if stack:
            own[stack[-1]] -= e.seconds
            parents.add(stack[-1])
        stack.append(i)
    out = []
    for i, e in enumerate(events):
        s = e.stats
        whole = i not in parents
        out.append(Op(str(s.get("shown") or e.name)[:80], str(s.get("hlo_category") or ""), e.start, e.seconds, max(0.0, own[i]),
                      float(s.get("flops") or 0) if whole else 0.0, _accessed(s.get("memory_access_breakdown") or b"") if whole else 0,
                      str(s.get("source") or ""), depth[i], e.name))
    return out


def _dims(text):
    m = re.search(r"\w+\[([\d,]*)\]", text)
    return [int(x) for x in m[1].split(",") if x] if m else []


def judge(op, peak, bandwidth):
    """An operation's time as {cause: seconds}. What nothing explains is under None."""
    t, k = op.own, op.kind
    if k.startswith(LINKS) or k.startswith(HOST):
        return {"transfer": t}
    if k == "while":
        return {"scalar": t}
    if k in LOADS:
        return {"memory": t}
    arithmetic, loading = op.flops / peak, op.hbm / bandwidth
    if loading >= MEMORY_BOUND * t and loading > arithmetic:
        return {"memory": t}
    if "convolution" in k or "dot" in k:
        useful = min(t, arithmetic / GOOD_MATRIX)
        out, lost = {"compute": useful}, t - useful
        if lost > 0.1 * t:
            thin = min(_dims(op.text) or [1]) == 1
            cause = "scalar" if op.inside and thin else "occupancy"
            return {**out, cause: lost}
        return {"compute": t}
    if op.flops:
        return {"compute": t}
    return {None: t}


def _idle(chip, start, end):
    """The times between `start` and `end` when no program was on the chip."""
    at, out = start, []
    for m in sorted(chip.line("XLA Modules").events, key=lambda e: e.start):
        if m.start > at:
            out.append((at, min(m.start, end)))
        at = max(at, m.start + m.seconds)
    if at < end:
        out.append((at, end))
    return [(a, b) for a, b in out if b > a]


def _union(spans):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _overlap(gaps, spans):
    """Seconds of the gaps covered by the spans, and the parts left. Both are sorted and don't overlap themselves."""
    got, left, spans, i = 0.0, [], _union(spans), 0
    for a, b in gaps:
        while i < len(spans) and spans[i][1] <= a:
            i += 1
        j = i
        while j < len(spans) and spans[j][0] < b:
            x, y = max(a, spans[j][0]), min(b, spans[j][1])
            if x > a:
                left.append((a, x))
            got, a, j = got + (y - x), y, j + 1
        if a < b:
            left.append((a, b))
    return got, left


def explain(planes, name, source, run=None):
    chips = [p for p in planes if re.fullmatch(r"/device:TPU:\d+", p.name) and p.line("XLA Modules") and p.line("XLA Modules").events]
    if not chips:
        there = ", ".join(p.name for p in planes if p.name.startswith("/device")) or "none"
        raise ValueError(f"This capture has no program on a TPU (devices in it: {there}). {HOW}")
    host = [e for p in planes if p.name == "/host:CPU" for line in p.lines for e in line.events]
    window = next((e for e in host if e.name == WINDOW), None)
    mods = [e for c in chips for e in c.line("XLA Modules").events]
    start = window.start if window else min(e.start for e in mods)
    end = max(e.start + e.seconds for e in mods)
    span = end - start
    if span <= 0:
        raise ValueError("The capture's clock runs backwards, so it can't be read.")

    def spans(*words):
        return [(e.start, e.start + e.seconds) for e in host if any(w in e.name for w in words)]
    building, sending = spans("Compile", "compile"), spans("TransferToDevice", "TransferFromDevice", "TransferLiteral", "BufferFromHost", "CopyToHost")
    total, evidence = collections.Counter(), collections.defaultdict(collections.Counter)
    lines, line_causes = collections.Counter(), collections.defaultdict(collections.Counter)
    units, moves, timeline, floor = [], [], [], 0.0
    units.append({"id": "host", "kind": "host", "parent": None, "busy": 0.0, "share": 0.0, "causes": [], "source": "recorded"})
    for c in chips:
        peak, bandwidth = (float(c.stats.get(k) or 0) * by for k, by in (("peak_teraflops_per_second", 1e12), ("peak_hbm_bw_gigabytes_per_second", 1e9)))
        if not peak or not bandwidth:
            raise ValueError("The capture doesn't say how fast this chip can be, so its time can't be judged.")
        cid, mine, seen = "chip " + c.name.rsplit(":", 1)[1], collections.Counter(), 0.0
        ops = _ops(c.line("XLA Ops")) if c.line("XLA Ops") else []
        hbm = linked = 0.0
        for op in ops:
            if op.start < start - 1e-9:
                continue
            seen += op.own
            hbm += op.hbm
            floor += max(op.flops / peak, op.hbm / bandwidth) / len(chips)
            for cause, t in judge(op, peak, bandwidth).items():
                mine[cause] += t
                if cause:
                    evidence[cause][op.kind or "operations"] += t
                    if op.source:
                        line_causes[op.source][cause] += t
            linked += op.own if op.kind.startswith(LINKS) else 0
            if op.source:
                lines[op.source] += op.own
        gaps = _idle(c, start, end)
        idle = sum(b - a for a, b in gaps)
        built, rest = _overlap(gaps, building)
        sent, rest = _overlap(rest, sending)
        runs = sum(1 for m in c.line("XLA Modules").events if m.start >= start - 1e-9)
        left = sum(b - a for a, b in rest)
        for cause, t, word in (("overhead", built, "compiling on the host"), ("transfer", sent, "copying between host and chip"),
                               ("launch", left, f"the chip waiting for the next of {runs} programs")):
            if t > 0:
                mine[cause] += t
                evidence[cause][word] += t
        mine[None] += max(0.0, span - idle - seen)
        for cause, t in mine.items():
            total[cause] += t / len(chips)
        shares = [{"id": k, "share": min(1.0, t / span)} for k, t in mine.most_common() if k and t / span > 0.001]
        units.append({"id": cid, "kind": "chip", "parent": None, "busy": min(1.0, max(0.0, 1 - idle / span)), "share": 1 / len(chips), "causes": shares, "source": "recorded"})
        units.append({"id": cid + " HBM", "kind": "memory", "parent": cid, "busy": min(1.0, hbm / bandwidth / span), "share": 0.0, "causes": [], "source": "recorded"})
        moves.append({"from": cid + " HBM", "to": cid, "bytes": hbm, "busy": min(1.0, hbm / bandwidth / span), "limit": bandwidth, "source": "recorded"})
        for m in sorted(c.line("XLA Modules").events, key=lambda e: e.start)[:400]:
            if m.start >= start - 1e-9:
                timeline.append({"unit": cid, "name": m.name.split("(")[0], "start": m.start - start, "end": m.start - start + m.seconds, "cause": None, "source": "recorded"})
    whole = sum(total.values())
    shares = {k: t / whole for k, t in total.items()}
    say = {"compute": "arithmetic on the chip", "memory": "reading and writing main memory (HBM)", "occupancy": "matrix work that doesn't fill the matrix unit",
           "scalar": "a loop that handles a little at a time", "transfer": "moving data between chips, or between host and chip",
           "launch": "the chip waiting for the host to start the next program", "overhead": "compiling while the program runs"}
    causes = [{"id": k, "share": s, "source": "recorded", "detail": say[k],
               "evidence": "; ".join(f"{w} {t / len(chips) / span:.0%} of the time" for w, t in evidence[k].most_common(3))}
              for k, s in sorted(shares.items(), key=lambda x: -x[1]) if k and s > 0.0005]
    unexplained = max(0.0, 1 - sum(c["share"] for c in causes))
    steps = (run or {}).get("trace", {}).get("calls")
    per = span / steps if steps else span
    first = causes[0] if causes else None
    chip = str(chips[0].stats.get("device_type_string") or "TPU")
    notes = ["The numbers were recorded on the TPU the capture came from; nothing ran now.",
             f"Recorded once, so the spread of the {'step' if steps else 'run'} isn't known."]
    if not CALIBRATED:
        notes.insert(0, "Not calibrated yet: the cut-offs between memory, compute and occupancy haven't been checked against programs with a known cause.")
    if any(m["bytes"] == 0 for m in moves):
        notes.append("Some chips report no bytes from main memory.")
    advice = []
    if first and first["id"] in TRY:
        s = first["share"]
        advice.append({"cause": first["id"], "try": TRY[first["id"]], "predicted": None, "why": f"{first['detail'].capitalize()} takes {s:.0%} of the time."})
    where = []
    for src, t in lines.most_common(40):
        file, _, number = src.rpartition(":")
        if number.isdigit():
            where.append({"file": file, "line": int(number), "share": min(1.0, t / len(chips) / span), "source": "recorded",
                          "causes": [{"id": k, "share": min(1.0, x / t)} for k, x in line_causes[src].most_common(4)]})
    return {"format": 1, "backend": "tpu", "target": {"name": chip, "detail": f"{len(chips)} chip{'s' if len(chips) > 1 else ''}, recorded with XProf"},
            "subject": {"file": name, "function": "step" if run else "", "digest": hashlib.sha256(source).hexdigest()[:16]},
            "workload": {"inputs": {"calls": steps} if steps else {}, "generated": False},
            "metric": {"name": "time for one step" if steps else "recorded time", "unit": "s", "value": per, "low": per, "high": per, "samples": 1, "source": "recorded"},
            "limit": {"value": floor / (steps or 1), "unit": "s", "source": "modelled",
                      "reason": "each operation at the chip's peak arithmetic or peak HBM speed, whichever is slower, with nothing waiting"},
            "causes": causes, "unexplained": unexplained, "units": units, "lines": where, "moves": moves, "spans": timeline, "advice": advice, "caveats": notes,
            "answer": f"{first['share']:.0%} of the time is {first['detail']}." if first else "Nothing in this capture explains the time."}


def _part(z, name):
    info = z.getinfo(name)
    if info.file_size > MOST:
        raise ValueError(f"{name} in this zip is too large to read safely.")
    return z.read(info)


def _open(path, program=None):
    """(planes, name, source, run) of one program in a notebook's zip. Nothing is unpacked to disk."""
    with zipfile.ZipFile(path) as z:
        found = {n.split("/")[-2]: n for n in z.namelist() if n.endswith("/trace.xplane.pb")}
        if not found:
            raise ValueError(f"{Path(path).name} has no TPU capture in it. {HOW}")
        if program is None and len(found) > 1:
            raise LookupError(f"This zip has {len(found)} programs. Choose one with --function: {', '.join(sorted(found))}.")
        program = program or next(iter(found))
        if program not in found:
            raise LookupError(f"This zip has no program called {program}. It has: {', '.join(sorted(found))}.")
        folder = found[program].rsplit("/", 1)[0]
        return xplane.read(_part(z, found[program])), program, _part(z, folder + "/source.py"), json.loads(_part(z, folder + "/run.json"))


def why(request):
    path = Path(request.path)
    if path.suffix == ".pb":
        data = path.read_bytes()
        return explain(xplane.read(data), path.name, data)
    if path.suffix == ".zip":
        return explain(*_open(path, request.function))
    text = path.read_bytes()
    for z in sorted(CAPTURES.glob("*.zip"), key=lambda p: -p.stat().st_mtime) if CAPTURES.is_dir() else ():
        try:
            got = _open(z, path.stem)
        except LookupError:
            continue
        if got[2].strip() == text.strip():
            return explain(*got)
    raise RuntimeError(f"No saved TPU capture matches {path.name} as it is now. {HOW}")
