"""Reads counters that another tool saved, and says what limited each kernel: Nsight Compute's CSV export and rocprof's counter files.

Nsight Compute (CLI documentation 2025.1 to 2025.3, and public exports from 2021 to 2026): `--page details`, `raw` and `source`, each with `--csv`.
rocprof: `rocprofv3 --pmc ... --output-format csv` (one row for each counter) and the wide table of rocprof v1 and rocprof-compute (one column for each).
The formulas for AMD are those of rocprof-compute (ROCm/rocm-systems at a827996, analysis_configs/gfx942); each number keeps the names of the counters it came from.
Nothing runs here. A kernel's time is split only as far as the counters say; the rest is unexplained.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import record  # perf/record.py
from ml_run import short

SOURCE = "recorded"
SCALE = {"": 1, "k": 1e3, "m": 1e6, "g": 1e9, "t": 1e12, "p": 1e15}
TIME = {"ns": 1e-9, "nsecond": 1e-9, "us": 1e-6, "usecond": 1e-6, "ms": 1e-3, "msecond": 1e-3, "s": 1, "second": 1, "sec": 1}
WIDE = {"dispatch_id", "correlation_id", "kernel_name", "gpu_id", "agent_id", "queue_id", "process_id", "thread_id", "pid", "tid", "kernel_id", "grid_size", "workgroup_size", "lds_per_workgroup", "scratch_per_workitem", "arch_vgpr", "accum_vgpr",
        "sgpr", "vgpr_count", "accum_vgpr_count", "sgpr_count", "lds_block_size", "scratch_size", "wave_size", "obj", "node", "start_timestamp", "end_timestamp", "queue_index", "sig", "correlation_id_internal"}
# what this uses -> the names Nsight Compute gives it: (section or None, name). The first that is there wins
NSIGHT = {
    "time": [(None, "Duration"), (None, "gpu__time_duration.sum"), (None, "gpu__time_duration.avg"), (None, "gpu__time_duration.max")],
    "elapsed": [(None, "Elapsed Cycles"), (None, "sm__cycles_elapsed.max"), (None, "gpc__cycles_elapsed.max"), (None, "sm__cycles_elapsed.avg")],
    "active": [(None, "SM Active Cycles"), (None, "sm__cycles_active.avg")],
    "busiest": [(None, "sm__cycles_active.max")],
    "issue": [(None, "One or More Eligible"), (None, "smsp__issue_active.avg.pct_of_peak_sustained_active")],
    "lanes": [(None, "Avg. Not Predicated Off Threads Per Warp"), (None, "smsp__thread_inst_executed_pred_on_per_inst_executed.ratio"), (None, "Avg. Active Threads Per Warp"), (None, "smsp__thread_inst_executed_per_inst_executed.ratio")],
    "l1_hit": [(None, "L1/TEX Hit Rate"), (None, "l1tex__t_sector_hit_rate.pct")],
    "l2_hit": [(None, "L2 Hit Rate"), (None, "lts__t_sector_hit_rate.pct")],
    "dram": [(None, "DRAM Throughput"), (None, "SOL DRAM"), (None, "dram__throughput.avg.pct_of_peak_sustained_elapsed")],
    "traffic": [("Memory Workload Analysis", "Memory Throughput"), (None, "dram__bytes.sum.per_second")],
    "occupancy": [(None, "Achieved Occupancy"), (None, "sm__warps_active.avg.pct_of_peak_sustained_active")],
    "spill": [(None, "Local Memory Spilling Requests")]}
# what the reader sees: (key, name, unit, what 1 in the file's unit is)
SHOWN = [("l1_hit", "L1 hit rate", "%"), ("l2_hit", "L2 hit rate", "%"), ("traffic", "device memory traffic", "B/s"), ("dram", "device memory, of its peak", "%"), ("occupancy", "occupancy", "%"),
         ("issue", "cycles in which a scheduler issued", "%"), ("lanes", "lanes at work, of 32", "lanes"), ("spill", "requests from spilled registers", "")]
TRY = {"memory": "Move fewer bytes: smaller types, fewer passes over the data, or blocks that fit in the cache.", "l1_miss": "Keep data near: access it in order and reuse it while it is in L1.",
       "l2_miss": "Work on blocks that fit in L2.", "dependency": "Give each warp more independent work: unroll the loop, or split long chains of results that wait for each other.",
       "sync": "Wait less often at barriers and atomics: collect results per block first.", "divergence": "Let the lanes of a warp do the same: sort or group the work by its branch.",
       "launch": "Give each launch more work, or join small launches: the GPU's cores stood without work around it.", "imbalance": "Even out the work between blocks.", "branch": "Replace short branches with selects.",
       "frontend": "Make the kernel's code smaller, so that it stays in the instruction cache.", "compute": "The units are at work: fewer or cheaper instructions are what is left (lower precision, fused operations, a better algorithm)."}


# Nsight Compute's rule names the largest stall even when the table of all of them wasn't exported
RULE = re.compile(r"each warp of this \w+ spends ([\d.,]+) cycles being stalled (.+)")
SAID = [("fixed latency", "wait"), ("L1TEX", "long_scoreboard"), ("MIO (memory input/output) operation", "short_scoreboard"), ("scoreboard dependency on an MIO", "short_scoreboard"), ("local and global (LG)", "lg_throttle"), ("MIO instruction queue", "mio_throttle"),
        ("MIO (memory input/output) instruction queue", "mio_throttle"), ("sibling warps", "barrier"), ("synchronization barrier", "barrier"), ("instruction cache", "no_instructions"), ("branch target", "branch_resolving"), ("memory barrier", "membar"),
        ("execution interface", "math_pipe_throttle"), ("execution pipe", "math_pipe_throttle"), ("texture pipe", "tex_throttle"), ("TEX", "tex_throttle")]


class BadCounters(ValueError):
    pass


@dataclass
class Launch:
    kernel: str
    ident: str = ""
    seconds: float | None = None
    values: dict = field(default_factory=dict)      # (section, name) -> (value, unit)
    rules: list = field(default_factory=list)       # (name, text, most it could save or None)


@dataclass
class Counts:
    tool: str
    launches: list = field(default_factory=list)
    rows: list = field(default_factory=list)        # the source page: {kernel, file, line, text, samples, not_issued, stall_ni, executed, threads}
    left_out: int = 0


def is_one(data) -> bool:
    """Whether a file's bytes look like one of these tables. The line of names can come after what the tool printed first."""
    head = data[:20000].decode("utf-8", "replace")
    return any(m in head for m in ('"Section Name","', '"Warp Stall Sampling', '"# Samples"', "Counter_Name")) or bool(re.search(r'^"ID","Process ID","Process Name",', head, re.M)) \
        or bool(re.match(r'\ufeff?"?(Dispatch_ID|Index|KernelName|Kernel_Name)"?,', head, re.I) and re.search(r"\b(SQ|TCC|TCP|GRBM|TA|TD|SPI|CPC|CPF)_\w+", head.split("\n")[0]))


def decimals(cells) -> bool:
    """Whether the file writes 1,5 for one and a half: a comma with other than three digits after it says so."""
    return any(re.fullmatch(r"-?[\d.]*\d,(\d{1,2}|\d{4,})", c) for c in cells)


def number(text, comma=False):
    s = str(text or "").strip().replace("\u202f", "").replace("\xa0", "")
    s = s.replace(".", "").replace(",", ".") if comma and "," in s else s.replace(",", "")
    try:
        v = float(s)
    except ValueError:
        return None
    return v if v == v and abs(v) != float("inf") else None


def base(v, unit):
    """A value in its base unit: (value, unit)."""
    u = (unit or "").strip()
    if u.lower() in TIME:
        return v * TIME[u.lower()], "s"
    m = re.fullmatch(r"([KMGTP]?)(byte|B|cycle|hz|inst|warp|sector)(/second|/s|/nsecond)?", u, re.I)
    if m:
        per = {"/nsecond": 1e9}.get((m[3] or "").lower(), 1)
        what = {"byte": "B", "b": "B"}.get(m[2].lower(), m[2].lower())
        return v * SCALE[m[1].lower()] * per, what + ("/s" if m[3] else "")
    return v, u


def read(path, data) -> Counts:
    text = data.decode("utf-8-sig", "replace")
    try:
        rows = [r for r in csv.reader(io.StringIO(text)) if r]
    except csv.Error as err:
        raise BadCounters(f"{Path(path).name} isn't a table that can be read: {err}") from None
    if any("Counter_Name" in r for r in rows[:50]) or not any("Kernel Name" in r or "Warp Stall Sampling (All Samples)" in r or "# Samples" in r for r in rows):
        got = rocprof(rows)
    else:
        got = nsight(rows)
    if not got.launches and not got.rows:
        raise BadCounters(f"{Path(path).name} has the names of counters and no launch with a number.")
    return got


# ---------------------------------------------------------------- Nsight Compute

def nsight(rows) -> Counts:
    got, head, units, by = Counts("Nsight Compute"), None, None, {}
    comma = decimals(c for r in rows for c in r)
    file = kernel = None
    line = None
    for r in rows:
        if len(r) >= 2 and r[0] in ("File Path", "Function Name", "Kernel Name") and len(r) < 4:
            if r[0] == "File Path":
                file = re.split(r"[/\\]", r[1])[-1] or None
            else:
                kernel = r[1]
                if r[0] == "Kernel Name":
                    file = None
            line = None
            continue
        if "ID" in r and "Kernel Name" in r:
            head, units = r, None
            continue
        if ("Address" in r or "Line No" in r) and "# Samples" in r:
            head = r
            continue
        if head is None or len(r) < 4:
            continue
        if "# Samples" in head and "Kernel Name" not in head:
            line = source_row(got, head, r, kernel, file, line, comma)
            continue
        d = dict(zip(head, r))
        if not d.get("Kernel Name"):
            units = d
            continue
        key = d.get("Process ID"), d.get("ID"), d["Kernel Name"]
        w = by.get(key)
        if w is None:
            w = by[key] = Launch(d["Kernel Name"], d.get("ID", ""))
            got.launches.append(w)
        if "Metric Name" in head:
            v = number(d.get("Metric Value"), comma)
            if d.get("Metric Name") and v is not None:
                w.values.setdefault((d.get("Section Name", ""), d["Metric Name"]), base(v, d.get("Metric Unit")))
            if d.get("Rule Description") and d.get("Rule Type", "") in ("OPT", "", "Optimization"):
                most = number(d.get("Estimated Speedup"), comma)
                w.rules.append((d.get("Rule Name", ""), d["Rule Description"], most / 100 if most and d.get("Estimated Speedup Type") == "global" and most <= 100 else None))
        else:
            for name in head[head.index("Kernel Name") + 1:]:
                v = number(d.get(name), comma)
                if v is not None and "__" in name:
                    w.values["", name] = base(v, (units or {}).get(name))
    for w in got.launches:
        at = pick(w, "time")
        w.seconds = at[0] if at and at[2] == "s" and at[0] > 0 else None
    return got


def source_row(got, head, r, kernel, file, line, comma):
    """One row of the source page. A line of the program comes first and then the instructions it became, which hold the same samples again. Returns the line the next rows belong to."""
    d = {}
    for k, v in zip(head, r):               # both the line and the instruction have a column "Source"
        d.setdefault("Text" if k == "Source" and "Source" in d else k, v)
    no, at = d.get("Line No", ""), d.get("Address", "")
    if no.isdigit():
        line = int(no)
    if not no.isdigit() and not at.startswith("0x"):
        return line
    stalls = {m[1]: n for k, v in d.items() for m in [re.fullmatch(r"stall_(\w+) \(Not Issued\)", k)] if m for n in [number(v, comma) or 0] if n}
    got.rows.append({"kernel": kernel or "", "file": file, "line": line, "address": int(at, 16) if at.startswith("0x") else None, "text": d.get("Text") or d.get("Source") or "",
                     "samples": number(d.get("# Samples"), comma) or 0, "not_issued": number(d.get("Warp Stall Sampling (Not-issued Samples)"), comma) or 0, "stall_ni": stalls,
                     "executed": number(d.get("Instructions Executed"), comma) or 0, "threads": number(d.get("Predicated-On Thread Instructions Executed", d.get("Thread Instructions Executed")), comma) or 0})
    return line


def pick(w: Launch, key):
    """(value, the counter's name, its unit) of what this uses, or None."""
    for section, name in NSIGHT[key]:
        for (s, n), (v, unit) in w.values.items():
            if n == name and section in (None, s):
                return None if key in ("l1_hit", "l2_hit") and 0 < v <= 1 and unit == "%" else (v, n, unit)
    return None


def reasons(w: Launch) -> tuple[dict, str]:
    """(reason -> its part of the time in which nothing was issued, where that is from): the samples taken only then when they are there, else all of them, else Nsight Compute's own sentence about the largest."""
    kept, said = defaultdict(float), ""
    for pattern, what in ((r"smsp__pcsamp_warps_issue_stalled_(\w+)_not_issued", "smsp__pcsamp_warps_issue_stalled_*_not_issued"), (r"smsp__pcsamp_warps_issue_stalled_(\w+)", "smsp__pcsamp_warps_issue_stalled_*"), (r"Stall (.+)", "Warp State Statistics")):
        for (_, n), (v, _) in w.values.items():
            m = re.fullmatch(pattern, n)
            if m and v > 0 and (what.endswith("_not_issued") or not n.endswith("_not_issued")):
                r = m[1].lower().replace(" ", "_")
                if r not in ("not_selected", "selected"):
                    kept[r] += v
        if kept:
            total = sum(kept.values())
            return {k: v / total for k, v in kept.items()}, what
    whole = next((v for (_, n), (v, _) in w.values.items() if n in ("Warp Cycles Per Issued Instruction", "smsp__average_warp_latency_per_inst_issued.ratio")), None)
    for name, text, _ in w.rules:
        m = RULE.search(text)
        reason = m and next((r for words, r in SAID if words in m[2]), None)
        cycles = m and number(m[1].rstrip(".,"))
        if reason and whole and cycles:
            kept[reason], said = min(1.0, cycles / whole), f"Nsight Compute's rule {name}"
            break
    return dict(kept), said


def split(w: Launch):
    """({cause: share of the kernel's elapsed cycles}, {reason that names no cause: share}, {cause: words}). None when the counters can't say."""
    from backends.cuda import cuda_explain as cuda
    got = {k: pick(w, k) for k in NSIGHT}
    if not (got["elapsed"] and got["active"] and got["issue"] and got["elapsed"][0] > 0):
        return None
    elapsed = got["elapsed"][0]
    active, issue = min(1.0, got["active"][0] / elapsed), min(1.0, max(0.0, got["issue"][0] / 100))
    parts, unknown = Counter(), Counter()

    def add(cause, share, words):
        parts[cause, words] += share
    if got["busiest"]:
        busiest = min(1.0, max(active, got["busiest"][0] / elapsed))
        add("launch", 1 - busiest, f"no SM had work in {1 - busiest:.0%} of the elapsed cycles ({got['busiest'][1]} against {got['elapsed'][1]})")
        add("imbalance", busiest - active, f"the busiest SM worked {busiest:.0%} of the time and the average one {active:.0%} ({got['active'][1]})")
    else:
        unknown[f"SMs without work ({got['active'][1]} against {got['elapsed'][1]}): the launch is small, or its work is uneven"] += 1 - active
    lanes = min(1.0, got["lanes"][0] / 32) if got["lanes"] else 1.0
    issued = f"a scheduler issued in {issue:.0%} of the cycles in which its SM had work ({got['issue'][1]})"
    add("compute", active * issue * lanes, issued)
    if got["lanes"]:
        add("divergence", active * issue * (1 - lanes), f"{got['lanes'][0]:.3g} of 32 lanes worked in an instruction ({got['lanes'][1]})")
    waits, (by, where) = active * (1 - issue), reasons(w)
    levels, said = cuda.levels({"dram_pct": got["dram"] and got["dram"][0], "l1_hit_pct": got["l1_hit"] and got["l1_hit"][0], "l2_hit_pct": got["l2_hit"] and got["l2_hit"][0]})
    for reason, part in by.items():
        kind = cuda.REASONS.get(reason)
        if kind == "memory":
            for cause, share in levels.items():
                add(cause, waits * part * share, f"warps waited for memory ({where}); {said}")
        elif kind in ("dependency", "sync", "branch", "frontend"):
            add(kind, waits * part, f"warps stalled in {reason} ({where})")
        elif reason in ("math", "math_pipe_throttle"):
            add("compute", waits * part, f"warps stalled in {reason}, so an execution unit took no more ({where})")
        else:                       # a shared unit or memory: without the instruction there is no telling which
            unknown[f"warps stalled in {reason}, for a shared unit or shared memory"] += waits * part
    unknown["warps that waited, for reasons that aren't in the file"] += waits * max(0.0, 1 - sum(by.values()))
    causes, why = Counter(), defaultdict(list)
    for (cause, words), v in parts.most_common():
        if v > 1e-9:
            causes[cause] += v
            why[cause].append(words)
    return dict(causes), {k: v for k, v in unknown.items() if v > 1e-9}, {k: "; ".join(v[:2]) for k, v in why.items()}


# ---------------------------------------------------------------- rocprof

def rocprof(rows) -> Counts:
    at = next((i for i, r in enumerate(rows) if any(c.strip().lower() in ("kernel_name", "kernelname") for c in r)), None)
    if at is None:
        raise BadCounters("This table has no column for the kernel's name.")
    head = [c.strip() for c in rows[at]]
    low = [c.lower() for c in head]
    comma = False
    got, by = Counts("rocprof"), {}
    long = "counter_name" in low
    for r in rows[at + 1:]:
        if len(r) != len(head):
            got.left_out += 1
            continue
        d = dict(zip(low, r))
        kernel = d.get("kernel_name", d.get("kernelname", ""))
        key = d.get("process_id", d.get("pid")), d.get("agent_id", d.get("gpu_id")), d.get("dispatch_id", d.get("index")), kernel
        w = by.get(key)
        if w is None:
            w = by[key] = Launch(kernel, str(key[2] or ""))
            got.launches.append(w)
            a, b = (number(d.get(k, d.get(v)), comma) for k, v in (("start_timestamp", "beginns"), ("end_timestamp", "endns")))
            w.seconds = (b - a) * 1e-9 if a is not None and b is not None and b > a else None
        pairs = [(d["counter_name"], d.get("counter_value"))] if long else [(n, v) for n, k, v in zip(head, low, r) if re.sub(r"_\d+$", "", k) not in WIDE and k not in ("beginns", "endns", "dispatchns", "completens")]
        for name, v in pairs:
            v = number(v, comma)
            if v is not None:
                have = w.values.get(("", name))
                w.values["", name] = ((have[0] if have and long else 0) + v, "")       # one row for each part of the chip adds up
    return got


def amd(total: dict, seconds) -> list:
    """[(name, value, unit, counters)] of what rocprof-compute works out, from counters added up over a kernel's dispatches."""
    def c(name):
        return next((total[n] for n in (name, name.replace("_EA0_", "_EA_")) if n in total), None)

    def named(name):
        return next((n for n in (name, name.replace("_EA0_", "_EA_")) if n in total), name)
    out = []

    def add(name, unit, needs, f):
        v = [c(n) for n in needs]
        if None not in v:
            try:
                out.append((name, f(*v), unit, ", ".join(named(n) for n in needs)))
            except ZeroDivisionError:
                pass
    add("L1 hit rate", "%", ["TCP_TOTAL_CACHE_ACCESSES_sum", "TCP_TCC_READ_REQ_sum", "TCP_TCC_WRITE_REQ_sum", "TCP_TCC_ATOMIC_WITH_RET_REQ_sum", "TCP_TCC_ATOMIC_WITHOUT_RET_REQ_sum"], lambda a, r, w, x, y: max(0.0, 100 * (1 - (r + w + x + y) / a)))
    add("L2 hit rate", "%", ["TCC_HIT_sum", "TCC_MISS_sum"], lambda h, m: 100 * h / (h + m))
    if seconds:
        bubble = c("TCC_BUBBLE_sum") or 0
        add("device memory reads", "B/s", ["TCC_EA0_RDREQ_sum", "TCC_EA0_RDREQ_32B_sum"], lambda n, small: (128 * bubble + 64 * (n - bubble - small) + 32 * small) / seconds)
        add("device memory writes", "B/s", ["TCC_EA0_WRREQ_sum", "TCC_EA0_WRREQ_64B_sum"], lambda n, big: (64 * big + 32 * (n - big)) / seconds)
    add("LDS bank conflicts for each access", "", ["SQ_LDS_BANK_CONFLICT", "SQ_LDS_IDX_ACTIVE"], lambda x, a: x / (a - x))
    add("wave cycles waiting for a result, memory or a barrier", "%", ["SQ_WAIT_ANY", "SQ_WAVE_CYCLES"], lambda a, b: 100 * a / b)
    add("wave cycles ready, waiting to be issued", "%", ["SQ_WAIT_INST_ANY", "SQ_WAVE_CYCLES"], lambda a, b: 100 * a / b)
    add("wave cycles executing", "%", ["SQ_ACTIVE_INST_ANY", "SQ_WAVE_CYCLES"], lambda a, b: 100 * a / b)
    add("instructions for each wave", "", ["SQ_INSTS", "SQ_WAVES"], lambda a, b: a / b)
    return out


# ---------------------------------------------------------------- the answer

def names(kernels) -> dict:
    """A short name for each kernel; two that would look alike keep their full names."""
    count, out, used = Counter(short(k) for k in kernels), {}, Counter()
    for k in kernels:
        name = short(k) if count[short(k)] == 1 else k if len(k) <= 160 else short(k)
        used[name] += 1
        out[k] = name if used[name] == 1 else f"{name} ({used[name]})"
    return out


def explain(got: Counts, path) -> dict:
    path = Path(path)
    kernels = list(dict.fromkeys([w.kernel for w in got.launches] + [r["kernel"] for r in got.rows]))
    said, by = names(kernels), defaultdict(list)
    for w in got.launches:
        by[w.kernel].append(w)
    timed = bool(got.launches) and all(w.seconds for w in got.launches)
    cycles = {k: sum(w.values.get(("", "SQ_WAVE_CYCLES"), (0,))[0] for w in ws) for k, ws in by.items()}
    sampled = defaultdict(float)
    for r in got.rows:
        sampled[r["kernel"]] += r["samples"] if r["address"] is None else 0
    causes, why, left, counters, stages, advice, caveats = Counter(), {}, 0.0, [], [], [], []
    accounts, lines, unknown = {}, [], Counter()
    rows_by = defaultdict(list)
    for r in got.rows:
        rows_by[r["kernel"]].append(r)
    if got.rows:
        for k, rows in rows_by.items():
            accounts[k] = sampled_account(rows)
        sampled = {k: a[3] for k, a in accounts.items()}
    weigh = {k: sum(w.seconds for w in by[k]) for k in by} if timed else {k: v for k, v in sampled.items()} if got.rows else cycles if all(cycles.values()) and cycles else {k: len(ws) for k, ws in by.items()}
    whole = sum(weigh.values())
    if not whole:
        raise BadCounters(f"{path.name} has no samples and no time.")
    measured = []
    for k in kernels:
        share = weigh.get(k, 0) / whole
        parts, rest = Counter(), 1.0
        ws = by.get(k, [])
        if k in accounts and not any(split(w) for w in ws):
            parts, rest, words, _, _ = accounts[k]
            why.update({c: t for c, t in words.items() if c not in why})
        elif got.tool == "rocprof":
            total = Counter()
            for w in ws:
                total.update({n: v for (_, n), (v, _) in w.values.items()})
            seconds = sum(w.seconds for w in ws) if timed else None
            shown = amd(total, seconds)
            counters += [{"name": n, "of": said[k], "value": v, "unit": u, "said": c, "source": SOURCE} for n, v, u, c in shown]
            known = {n for _, _, _, c in shown for n in c.split(", ")}
            counters += [{"name": n, "of": said[k], "value": v, "unit": "", "said": n, "source": SOURCE} for n, v in total.items() if n not in known and v]
            busy = next((v / 100 for n, v, _, _ in shown if n == "wave cycles executing"), None)
            if busy is not None and busy <= 1:
                parts, rest = Counter(compute=busy), 1 - busy
                why.setdefault("compute", "waves were executing an instruction (SQ_ACTIVE_INST_ANY of SQ_WAVE_CYCLES)")
        else:
            weights = [w.seconds or 1 for w in ws]
            rest = 0.0
            for w, x in zip(ws, weights):
                one = split(w)
                part = x / sum(weights)
                if one is None:
                    rest += part
                    continue
                for c, v in one[0].items():
                    parts[c] += v * part
                rest += max(0.0, 1 - sum(one[0].values())) * part
                for t, v in one[1].items():
                    unknown[k, t] += v * part
                for c, t in one[2].items():
                    why.setdefault(c, f"{said[k]}: {t}" if len(kernels) > 1 else t)
            for key, name, unit in SHOWN:
                vs = [(pick(w, key), x) for w, x in zip(ws, weights) if pick(w, key)]
                if vs and not (key == "spill" and not any(v[0] for v, _ in vs)):
                    counters.append({"name": name, "of": said[k], "value": sum(v[0] * x for v, x in vs) / sum(x for _, x in vs), "unit": unit, "said": vs[0][0][1], "source": SOURCE})
            stalls = Counter()
            for w, x in zip(ws, weights):
                for r, v in reasons(w)[0].items():
                    stalls[r, reasons(w)[1]] += 100 * v * x / sum(weights)
            counters += [{"name": f"stalled: {r}", "of": said[k], "value": v, "unit": "%", "said": where, "source": SOURCE} for (r, where), v in stalls.most_common(8) if v >= 0.5]
            active = [(pick(w, "active"), pick(w, "elapsed"), x) for w, x in zip(ws, weights) if pick(w, "active") and pick(w, "elapsed") and pick(w, "elapsed")[0]]
            if active:
                counters.append({"name": "SMs active, on average", "of": said[k], "value": sum(100 * min(1, a[0] / e[0]) * x for a, e, x in active) / sum(x for *_, x in active), "unit": "%", "said": f"{active[0][0][1]}, {active[0][1][1]}", "source": SOURCE})
        for c, v in parts.items():
            causes[c] += v * share
        left += rest * share
        measured.append((k, share, parts, rest))
    for k, share, parts, rest in sorted(measured, key=lambda x: -x[1]):
        ws = by.get(k, [])
        t = sorted(w.seconds for w in ws) if timed and ws else []
        detail = ("once" if len(ws) == 1 else f"{len(ws):,} times" if ws else "") + (f", {long(t[0])}" + ("" if len(t) == 1 else f" to {long(t[-1])}, usually {long(t[len(t) // 2])}") if t else "")
        stages.append({"name": said[k], "parent": None, "share": min(1.0, share), "causes": [{"id": c, "share": min(1.0, v)} for c, v in parts.most_common() if v > 0], "limit": None, "bytes": None, "saves": None, "source": SOURCE, "detail": detail})
    out = [{"id": c, "share": v, "source": "modelled" if "latencies" in why.get(c, "") else SOURCE if not got.rows or got.launches else "sampled", "evidence": why.get(c, "from the counters")} for c, v in causes.most_common() if v > 0]
    top = max(measured, key=lambda x: x[1])
    lead = out[0]["id"] if out else None
    waits = [c for c in out if c["id"] != "compute" and c["share"] >= 0.02]
    for c in waits[:4]:
        if c["id"] == "dependency" and "waited for memory" in c["evidence"].split(";")[0]:
            advice.append({"cause": "dependency", "try": "Read and write memory less often: keep values in registers, and join narrow loads into wide ones. These waits are for data that is already in L1.", "predicted": None, "at_most": c["share"], "why": c["evidence"][0].upper() + c["evidence"][1:] + "."})
        elif c["id"] in TRY:
            advice.append({"cause": c["id"], "try": TRY[c["id"]], "predicted": None, **({"at_most": c["share"]} if got.launches else {}), "why": c["evidence"][0].upper() + c["evidence"][1:] + "."})
    if lead == "compute" and out[0]["share"] >= 0.5:
        advice.append({"cause": "compute", "try": TRY["compute"], "predicted": None, "why": out[0]["evidence"][0].upper() + out[0]["evidence"][1:] + "."})
    order = {said[k]: i for i, (k, *_) in enumerate(sorted(measured, key=lambda x: -x[1]))}
    counters.sort(key=lambda c: order[c["of"]])
    few = next((c for c in counters if c["name"] == "occupancy" and c["of"] == said[top[0]] and c["value"] < 25), None)
    if few and top[3] + sum(v for c, v in top[2].items() if c != "compute") > 0.5:
        advice.insert(0, {"cause": "occupancy", "try": "Give each SM more warps: larger or more blocks in one launch, and less shared memory and fewer registers for each, which set how many fit.", "predicted": None,
                          "why": f"Only {few['value']:.0f}% of the places for warps were in use in {few['of']} ({few['said']}). While one warp waits there is hardly another to run."})
    notes = [(most * weigh[w.kernel] / whole / max(1, len(by[w.kernel])), said[w.kernel], name, text) for w in got.launches for name, text, most in w.rules if most]
    if notes:
        most, k, name, text = max(notes)
        caveats.append(f"Nsight Compute's own largest estimate, for {k} ({name}): {text.split('. ')[0][:240].rstrip('.')}. It says up to {most:.0%} of all the kernels' time; that is its number, not this tool's.")
    if got.rows:
        for k, (_, _, _, n, found) in accounts.items():
            lines += [{"file": f, "line": ln, "share": v / n * weigh.get(k, 0) / whole, "source": "sampled", "causes": cs} for (f, ln), v, cs in found if f and ln and v]
        lines.sort(key=lambda r: -r["share"])
    value = whole * 1e3 if timed else whole
    if timed:
        metric = {"name": "time of the kernels, added up", "unit": "ms"}
    elif got.rows:
        metric = {"name": "warp samples", "unit": "samples"}
    else:
        metric = {"name": "wave cycles", "unit": "cycles"} if weigh is cycles else {"name": "launches", "unit": "launches"}
    caveats[:0] = [f"These counters were recorded earlier ({got.tool}). Nothing was run, and the file doesn't name the GPU.", "Only the kernels are here. What the program did between them, and whether the GPU stood idle, needs a timeline: PyTorch's profiler or Nsight Systems."]
    if got.tool == "rocprof":
        caveats.append("AMD's counters say how much of a wave's time went to executing and to waiting, not what it waited for. PC samples with stall reasons say that: docs/PERF_AMD.md.")
    elif got.launches and not all(split(w) for w in got.launches) and not got.rows:
        caveats.append("A kernel's time can be split only with Elapsed Cycles, SM Active Cycles and One or More Eligible. Export them with --page details --print-details all, or --page raw.")
    if any(len(ws) > 1 for ws in by.values()):
        caveats.append("Counters that don't fit in one run are collected in several, so numbers of one kernel can come from different runs of it.")
    if any(0 < v <= 1 and u == "%" and "Hit Rate" in n for w in got.launches for (_, n), (v, u) in w.values.items()):
        caveats.append("A hit rate of 1% or less is left out: exports from 2021 write a fraction there and call it a percentage, and nothing says which this is.")
    if got.left_out:
        caveats.append(f"{got.left_out:,} rows didn't have as many fields as the header and are left out.")
    if any(c["id"] == "l1_miss" for c in out):
        caveats.append("How waiting for memory splits between L1, L2 and device memory is modelled: hit rates, weighed by latencies recorded on an L4, which another GPU doesn't have exactly.")
    k, share, parts, rest = top
    of = "the kernels' time" if timed else "the " + metric["name"]
    first = f"{said[k]} takes {pct(share)} of {of}. " if len(kernels) > 1 else ""
    if lead:
        big = parts.most_common(1)[0] if parts else (lead, 0)
        first += f"In {said[k]}, {pct(big[1])} {'of the samples' if not got.launches else 'of the time'} went to {WORDS.get(big[0], big[0])}."
    else:
        first += f"The file has no counter that says what limited {said[k]}."
    mine = sorted(((v, t) for (kernel, t), v in unknown.items() if kernel == k and v >= 0.1), reverse=True)
    if mine:
        first += " No cause can be given for " + ", and for ".join(f"{v:.0%}: {t}" for v, t in mine[:2]) + "."
    elif rest >= 0.3 and lead:
        first += f" {rest:.0%} isn't explained by the counters in the file."
    if not lead:
        shown = [f"{c['name']} {counted(c)}" for c in counters if c["of"] == said[k] and c["name"] != c["said"]][:4]
        first += f" It says: {', '.join(shown)}." if shown else ""
    if advice and advice[0]["cause"] != "compute":
        first += f" Fix first: {advice[0]['try'][0].lower() + advice[0]['try'][1:]}"
    return {"format": 1, "backend": "trace", "target": {"name": "a GPU the file doesn't name", "detail": got.tool}, "subject": {"file": path.name, "function": said[k] if len(kernels) == 1 else "", "digest": hashlib.sha256(path.read_bytes()).hexdigest()},
            "workload": {"inputs": "whatever the recorded run used", "generated": False}, "metric": {**metric, "value": value, "low": value, "high": value, "samples": max(1, len(got.launches)), "source": SOURCE if got.launches else "sampled"},
            "limit": None, "causes": out, "unexplained": min(1.0, max(0.0, left)), "units": [], "moves": [], "spans": [], "stages": stages, "counters": counters, "lines": lines[:200], "advice": advice, "caveats": caveats, "answer": record.unsaid(left, of) + first}


WORDS = {"compute": "issuing instructions", "memory": "waiting for device memory", "l1_miss": "waiting for the L2 cache", "l2_miss": "waiting for device memory", "dependency": "waiting for earlier results", "sync": "barriers and atomics",
         "divergence": "lanes that sat out", "launch": "starting and ending the launch", "imbalance": "SMs that had finished", "branch": "branches", "frontend": "fetching instructions", "divide": "long operations", "occupancy": "schedulers without a warp"}


def pct(v):
    return "under 1%" if 0 < v < 0.005 else f"{v:.0%}"


def counted(c):
    return f"{c['value'] / 1e9:.3g} GB/s" if c["unit"] == "B/s" else f"{c['value']:.3g}{'%' if c['unit'] == '%' else ''}"


def long(s):
    return f"{s:.3g} s" if s >= 1 else f"{s * 1e3:.3g} ms" if s >= 1e-3 else f"{s * 1e6:.3g} us"


def sampled_account(rows):
    """(causes, unexplained, words, samples, [((file, line), samples, causes)]) of the source page of one kernel, in shares of its warp samples."""
    from backends.cuda import cuda_explain as cuda
    exact = {r["address"]: r for r in reversed(rows) if r["address"] is not None}           # an inlined instruction can stand under two lines: once is enough
    use = [exact[a] for a in sorted(exact)] or rows
    samples, idle = sum(r["samples"] for r in use), sum(r["not_issued"] for r in use)
    if not samples:
        return Counter(), 1.0, {}, 0.0, []
    if exact:
        got = cuda.account({"elapsed": 1, "sm_active_max": 1, "sm_active": 1, "smsp_active": 1, "issue": 1 - idle / samples}, use)
        causes, left, by_row = Counter(got["causes"]), got["unexplained"], got["by_row"]
    else:
        causes, left, by_row = Counter(), 0.0, [Counter() for _ in use]
        for r, mine in zip(use, by_row):
            mine["compute"] += (r["samples"] - r["not_issued"]) / samples
            for reason, n in r["stall_ni"].items():
                kind = cuda.REASONS.get(reason)
                if kind in ("memory", "dependency", "sync", "branch", "frontend"):
                    mine[kind] += n / samples
            causes.update(mine)
        left = max(0.0, 1 - sum(causes.values()))
    lines = defaultdict(lambda: [0.0, Counter()])
    for r, mine in zip(use, by_row):
        lines[r["file"], r["line"]][0] += r["samples"]
        lines[r["file"], r["line"]][1].update(mine)
    found = [(at, n, [{"id": c, "share": min(1.0, v * samples / n)} for c, v in cs.most_common() if v > 0]) for at, (n, cs) in lines.items() if n]
    reason = Counter()
    for r in use:
        reason.update(r["stall_ni"])
    words = {"compute": f"an instruction was issued in {1 - idle / samples:.0%} of the samples"}
    for c in causes:
        mine = [(n, k) for k, n in reason.items() if cuda.REASONS.get(k) == ("memory" if c in ("memory", "l1_miss") else c)]
        if mine and c not in words:
            words[c] = "warps stalled in " + ", ".join(f"{k} {pct(n / samples)}" for n, k in sorted(mine, reverse=True)[:3] if n / samples >= 0.005 or (n, k) == max(mine)) + " of the samples"
    words.setdefault("divide", "warps waited for long operations such as double precision, division or square roots")
    words.setdefault("divergence", "in some instructions not all 32 lanes worked (Predicated-On Thread Instructions Executed)")
    if "compute" in words and causes["compute"] > 1 - idle / samples + 0.005:
        words["compute"] += f", and in {causes['compute'] - 1 + idle / samples:.0%} a unit took no more"
    return causes, left, words, samples, sorted(found, key=lambda x: -x[1])
