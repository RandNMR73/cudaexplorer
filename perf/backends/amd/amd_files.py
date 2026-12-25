"""Reads what AMD's rocprofv3 writes, into rows with one shape.

The layouts are from ROCm/rocm-systems at commit d116b53 (2026-12): projects/rocprofiler-sdk/source/docs/how-to/using-thread-trace.rst and
using-pc-sampling.rst. A thread trace is a stats_ui_output_agent_A_dispatch_D.csv, or code.json in the ui_output_ folder beside it.
PC samples are NAME_pc_sampling_stochastic.csv (MI300 and later, with the reason of each stall) or NAME_pc_sampling_host_trap.csv.
NAME_kernel_trace.csv has the times of each dispatch, and is read along with the samples when it is beside them.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import Counter
from pathlib import Path

TRACE = {"Vaddr", "Instruction", "Hitcount", "Latency", "Stall", "Idle", "Source"}
SAMPLE = {"Sample_Timestamp", "Dispatch_Id", "Instruction", "Instruction_Comment"}
KERNELS = {"Dispatch_Id", "Kernel_Name", "Start_Timestamp", "End_Timestamp"}
TAKES = "It takes a thread trace (stats_ui_output_….csv, or code.json in the ui_output_ folder), PC samples (…_pc_sampling_stochastic.csv or …_host_trap.csv) or …_kernel_trace.csv."


class BadFile(Exception):
    """A file this can't use. The text says why."""


def number(row, key, where):
    try:
        return int(float(row[key]))
    except (KeyError, TypeError, ValueError) as err:
        raise BadFile(f"{where}: {key} is {row.get(key)!r}, not a number.") from err


def place(text):
    """(file, line) in the person's code. Inlined calls are joined with ' -> ', and the last is where the kernel itself is."""
    m = re.match(r"(.+):(\d+)$", (text or "").split(" -> ")[-1].strip())
    return (m[1], int(m[2])) if m and int(m[2]) else None


def table(path):
    text = path.read_text(encoding="utf-8", errors="replace")
    rows = csv.DictReader(io.StringIO(text))
    if not rows.fieldnames:
        raise BadFile(f"{path.name} is empty.")
    return {x.strip() for x in rows.fieldnames}, [{(k or "").strip(): v for k, v in r.items()} for r in rows], hashlib.sha256(text.encode()).hexdigest()


def load(path) -> dict:
    """{what: trace | samples | dispatches, ...}. `what` decides which other keys there are."""
    path = Path(path)
    if path.suffix.lower() == ".json":
        return folder(path)
    if path.suffix.lower() != ".csv":
        raise BadFile(f"{path.name} isn't a file that rocprofv3 writes for this. {TAKES}")
    columns, rows, digest = table(path)
    got = {"path": path, "digest": digest}
    if TRACE <= columns:
        return {**got, "what": "trace", "waves": None, **trace(rows, path.name)}
    if SAMPLE <= columns:
        if not rows:
            raise BadFile(f"{path.name} has no samples. Sample more often, or run the kernel for longer.")
        reasons = "Stall_Reason" in columns
        kept = [{"text": r["Instruction"], "at": place(r["Instruction_Comment"]), "dispatch": number(r, "Dispatch_Id", path.name),
                 "issued": r["Wave_Issued_Instruction"] == "1" if reasons else None, "reason": r["Stall_Reason"].rpartition("REASON_")[2] if reasons else None,
                 "waves": number(r, "Wave_Count", path.name) if reasons else None, "lanes": bin(number(r, "Exec_Mask", path.name)).count("1")} for r in rows]
        beside = path.with_name(re.sub(r"pc_sampling_\w+\.csv$", "kernel_trace.csv", path.name))
        return {**got, "what": "samples", "rows": kept, "reasons": reasons, "dispatches": dispatches(table(beside)[1], beside.name) if beside != path and beside.is_file() else []}
    if "Counter_Name" in columns:
        raise BadFile(f"{path.name} holds counters. They say how much happened, and hardly what the time went to: python3 explorer.py why {path.name} --on trace shows them by kernel. For causes, record a thread trace or PC samples.")
    if KERNELS <= columns:
        return {**got, "what": "dispatches", "dispatches": dispatches(rows, path.name)}
    raise BadFile(f"{path.name} has none of the columns this knows. {TAKES}")


def short(name):
    """A kernel's name as a person says it: without the return type, template and parameters C++ adds."""
    return re.sub(r"<.*|\(.*", "", name).split()[-1] if re.search(r"[<(]", name) else name


def dispatches(rows, name):
    plain = Counter(short(k) for k in {r["Kernel_Name"] for r in rows})     # two kernels of one template keep their full names
    return [{"id": number(r, "Dispatch_Id", name), "kernel": short(r["Kernel_Name"]) if plain[short(r["Kernel_Name"])] == 1 else r["Kernel_Name"], "start": number(r, "Start_Timestamp", name), "end": number(r, "End_Timestamp", name),
             "vgprs": int(r["VGPR_Count"]) if (r.get("VGPR_Count") or "").isdigit() else None} for r in rows]


def trace(rows, name):
    out, kernel = [], None
    for r in rows:
        text = (r["Instruction"] or "").strip()
        if text.startswith(";"):
            kernel = text[1:].strip()                    # a line that only names the kernel below it
            continue
        out.append({"text": text, "at": place(r["Source"]), "kernel": kernel, **{k: number(r, c, name) for k, c in (("hits", "Hitcount"), ("latency", "Latency"), ("stall", "Stall"), ("idle", "Idle"))}})
    check(out, name)
    return {"rows": out}


def check(rows, name):
    if not any(r["hits"] for r in rows):
        raise BadFile(f"{name} has no instruction that ran. The trace may have missed the kernel: choose another compute unit or dispatch.")
    for r in rows:
        if min(r["hits"], r["latency"], r["stall"], r["idle"]) < 0 or r["stall"] > r["latency"]:
            raise BadFile(f"{name}: {r['text']!r} stalls for {r['stall']} of {r['latency']} cycles, which can't be.")


def folder(path):
    """A ui_output_ folder, by its code.json, with the traced waves beside it."""
    text = path.read_text(encoding="utf-8")
    try:
        doc = json.loads(text)
        head = [x.strip() for x in (doc["header"].split(",") if isinstance(doc["header"], str) else doc["header"])]
        at = {k: head.index(c) for k, c in (("text", "ISA"), ("source", "Source"), ("hits", "Hit"), ("latency", "Latency"), ("stall", "Stall"), ("idle", "Idle"))}
        number_at = head.index("LineNumber")
        code = doc["code"]
    except (ValueError, KeyError, TypeError, AttributeError) as err:
        raise BadFile(f"{path.name} isn't the code.json of a thread trace: {err}. {TAKES}") from err
    rows, kernel = [], None
    for r in code:
        if str(r[at["text"]]).startswith(";"):
            kernel = r[at["text"]][1:].strip()
            continue
        rows.append({"text": r[at["text"]], "at": place(r[at["source"]]), "kernel": kernel, "number": int(r[number_at]), **{k: int(r[at[k]]) for k in ("hits", "latency", "stall", "idle")}})
    check(rows, path.name)
    waves = []
    for f in sorted(path.parent.glob("se*_sm*_sl*_wv*.json")):
        m = re.match(r"se(\d+)_sm(\d+)_sl(\d+)_wv(\d+)", f.name)
        got = json.loads(f.read_text(encoding="utf-8")).get("wave", {}).get("instructions") or []
        if m and got:                                    # [time in shader clocks, category, stall, duration, LineNumber in code.json]: att-tool/wave.cpp in ROCm/rocm-systems
            waves.append({"se": int(m[1]), "simd": int(m[2]), "slot": int(m[3]), "wave": int(m[4]), "start": got[0][0], "end": max(x[0] + x[3] for x in got),
                          "issued": sum(x[3] - min(x[2], x[3]) for x in got), "steps": got})
    return {"path": path, "digest": hashlib.sha256(text.encode()).hexdigest(), "what": "trace", "rows": rows, "waves": waves or None}


def kernels(data) -> Counter:
    """How much of the recording each kernel has, by name, so the biggest can be chosen."""
    if data["what"] == "trace":
        out = Counter()
        for r in data["rows"]:
            out[r["kernel"] or "the traced kernel"] += r["latency"] + r["idle"]
        return out
    if data["what"] == "dispatches":
        out = Counter()
        for d in data["dispatches"]:
            out[d["kernel"]] += d["end"] - d["start"]
        return out
    names = {d["id"]: d["kernel"] for d in data["dispatches"]}
    return Counter(names.get(r["dispatch"], "every sampled kernel") for r in data["rows"])
