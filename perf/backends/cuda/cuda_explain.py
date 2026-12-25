"""Where a kernel's time went, from Nsight Compute's counters and warp samples. Arithmetic only: nothing here runs or asks anything.

The account, in shares of the kernel's elapsed cycles. Each step uses a number the card counted or sampled:

    elapsed = no SM had started or all had finished   launch          sm__cycles_elapsed - the busiest SM's active cycles
            + this SM was done, another was not       imbalance       the busiest SM's active cycles - the average SM's
            + a scheduler had no warp                 occupancy       SM active - SMSP active cycles
            + the scheduler issued                    compute         smsp__issue_active, less the lanes that sat out (divergence)
            + it had warps and issued nothing         by reason       the samples Nsight calls "not issued", which it takes only then

How often a scheduler issued nothing is known twice: from the counter, and from the part of the samples that are "not issued".
Only what both agree on is explained; the difference goes to `unexplained`, with the reasons that name no cause.
"""
from __future__ import annotations

import re

REASONS = {     # Nsight Compute's stall reasons (Kernel Profiling Guide 2026.4, "Warp Stall Reasons") -> what kind of wait
    "long_sb": "memory", "lg": "memory", "tex": "memory", "drain": "memory", "short_sb": "unit", "mio": "unit", "math": "unit",
    "wait": "dependency", "barrier": "sync", "membar": "sync", "sleep": "sync", "warpgroup_arrive": "sync", "branch_resolve": "branch",
    "branch_resolving": "branch", "no_inst": "frontend", "no_instruction": "frontend", "no_instructions": "frontend", "imc": "frontend",
    "imc_miss": "frontend", "long_scoreboard": "memory", "lg_throttle": "memory", "tex_throttle": "memory",
    "short_scoreboard": "unit", "mio_throttle": "unit", "math_pipe_throttle": "unit", "sleeping": "sync"}
WORDS = {"compute": "instructions issued", "memory": "device memory", "l1_miss": "L2 cache", "l2_miss": "device memory", "dependency": "fixed-latency wait",
         "sync": "atomics and barriers", "divide": "long operations", "divergence": "warp divergence", "imbalance": "uneven SMs",
         "occupancy": "too few warps", "launch": "kernel start and end", "frontend": "instruction or constant cache", "branch": "branch resolving"}
ATOMIC = re.compile(r"^(ATOM|RED|SUATOM|SURED)")
SLOW = re.compile(r"^(D(ADD|MUL|FMA|SETP|MNMX)|MUFU|RRO|F2F|F2I|I2F|FRND|POPC|FLO|BREV|IDIV)")
MEMORY = re.compile(r"^(LDG|STG|LD|ST|LDL|STL|TLD|TEX|TXD|SULD|SUST|CCTL)(\.|$)")
SHARED = re.compile(r"^(LDS|STS|LDSM)(\.|$)")
LATENCY = {"L1": 32, "L2": 250, "DRAM": 665}    # cycles on an L4: this repository's recorded pointer chase, case study 01-02
FULL = 0.60         # device memory this busy is limited by its bandwidth, not by how long one load takes


def opcode(text):
    m = re.match(r"\s*(?:@!?U?P\w+\s+)?([A-Z0-9_]+(?:\.[A-Z0-9_]+)*)", text or "")
    return m[1] if m else ""


def registers(text):
    """(written, read) general registers of one instruction, near enough to find who a wait is for."""
    body = re.sub(r"^\s*(?:@!?U?P\w+\s+)?[A-Z0-9_.]+\s*", "", text or "")
    parts = [p.strip() for p in body.split(",")]
    op, regs = opcode(text), lambda s: {int(r) for r in re.findall(r"(?<![UA-Z])R(\d+)", s)}
    if re.match(r"^(ST|RED|SUST|BRA|EXIT|BAR|NOP)", op):
        return set(), regs(body)
    first = regs(parts[0]) if parts else set()
    if not first and len(parts) > 1:
        first = regs(parts[1])
    wide = 4 if ".128" in op else 2 if re.search(r"\.64|^D|WIDE", op) else 1
    return {r + i for r in first for i in range(wide)}, regs(",".join(parts[1:]))


def producer(rows, at, wanted):
    """The instruction row `at` waits for: the nearest earlier one that `wanted` takes and whose result it reads, going round a loop once."""
    needs = set().union(*registers(rows[at]["text"]))
    order = list(range(at - 1, -1, -1)) + list(range(len(rows) - 1, at, -1))
    near = None
    for i in order:
        if wanted(opcode(rows[i]["text"])) and rows[i].get("executed"):
            if registers(rows[i]["text"])[0] & needs:
                return i
            near = i if near is None else near
    return near


def owner(rows, at, reason):
    """(row that caused the wait, kind) for one stall reason at one row."""
    kind = REASONS.get(reason)
    op = opcode(rows[at]["text"])
    if kind == "memory":
        if reason in ("lg", "tex", "lg_throttle", "tex_throttle") and (MEMORY.match(op) or ATOMIC.match(op)):
            return at, "atomic" if ATOMIC.match(op) else "memory"
        i = producer(rows, at, lambda o: bool(MEMORY.match(o) or ATOMIC.match(o)) and not o.startswith("ATOMS"))
        if i is None:
            return at, None
        return i, "atomic" if ATOMIC.match(opcode(rows[i]["text"])) else "memory"
    if kind == "unit":
        at_own = reason in ("math", "mio", "math_pipe_throttle", "mio_throttle")
        i = at if at_own else producer(rows, at, lambda o: bool(SLOW.match(o) or SHARED.match(o) or o.startswith("ATOMS")))
        got = opcode(rows[i]["text"]) if i is not None else ""
        if got.startswith("ATOMS"):
            return i, "atomic"
        if SLOW.match(got):
            return i, "slow"
        if SHARED.match(got):
            return i, "shared"
        return (at, "busy") if at_own else (at, None)
    return at, kind


def levels(m):
    """How a wait for memory splits between the L2 cache and device memory: {cause: part}, and the words for it."""
    if all(m.get(k) is None for k in ("dram_pct", "l1_hit_pct", "l2_hit_pct")):
        return {"memory": 1.0}, "which level it waited for isn't known: there are no cache counters here"
    full = (m.get("dram_pct") or 0) / 100
    l1, l2 = (m.get("l1_hit_pct") or 0) / 100, (m.get("l2_hit_pct") or 0) / 100
    if full >= FULL:
        return {"memory": 1.0}, f"device memory was busy {full:.0%} of what it can sustain"
    hit, near, far = l1 * LATENCY["L1"], (1 - l1) * l2 * LATENCY["L2"], (1 - l1) * (1 - l2) * LATENCY["DRAM"]
    total = hit + near + far or 1
    said = f"L1 hit rate {l1:.0%}, L2 hit rate {l2:.0%}, device memory {full:.0%} busy, weighed by the L4's recorded latencies"
    return {k: v / total for k, v in (("dependency", hit), ("l1_miss", near), ("memory", far)) if v}, said


def account(m, rows):
    """{causes: {id: share}, unexplained, by_row: [{id: share}], notes}. `m` is named counters, `rows` the per-instruction page."""
    elapsed = m["elapsed"]
    busiest, average, scheduler = (min(1.0, m[k] / elapsed) for k in ("sm_active_max", "sm_active", "smsp_active"))
    average, scheduler = min(average, busiest), min(scheduler, average, busiest)
    causes, unexplained, notes = {}, 0.0, []
    by_row = [{} for _ in rows]

    def add(cause, share, row=None):
        if share > 0:
            causes[cause] = causes.get(cause, 0.0) + share
            if row is not None:
                by_row[row][cause] = by_row[row].get(cause, 0.0) + share
    add("launch", 1 - busiest)
    add("occupancy" if m.get("blocks", 1 << 30) < m.get("sms", 0) else "imbalance", busiest - average)
    add("occupancy", average - scheduler)
    issued = min(1.0, max(0.0, m["issue"]))
    samples, idle = sum(r.get("samples") or 0 for r in rows), sum(r.get("not_issued") or 0 for r in rows)
    sampled_idle = idle / samples if samples else None
    agreed_idle = min(1 - issued, sampled_idle) if samples else 0.0
    agreed_busy = min(issued, 1 - sampled_idle) if samples else issued
    unexplained += scheduler * max(0.0, 1 - agreed_idle - agreed_busy)
    ran = sum(r.get("executed") or 0 for r in rows)
    for i, r in enumerate(rows):
        n = r.get("executed") or 0
        if not n:
            continue
        part, lanes = scheduler * agreed_busy * n / ran, min(1.0, (r.get("threads") or 0) / (32 * n))
        add("compute", part * lanes, i)
        add("divergence", part * (1 - lanes), i)
    if not ran:
        unexplained += scheduler * agreed_busy
    split, said = levels(m)
    for i, r in enumerate(rows):
        for reason, n in (r.get("stall_ni") or {}).items():
            part = scheduler * agreed_idle * n / idle
            at, kind = owner(rows, i, reason)
            lanes = min(1.0, (r.get("threads") or 0) / (32 * r["executed"])) if r.get("executed") else 1.0
            if kind == "memory":
                for cause, share in split.items():
                    add(cause, part * share, at)
            elif kind == "atomic":
                add("sync", part, at)
            elif kind == "slow":
                add("divide", part, at)
            elif kind == "busy":            # the unit takes no more: the machine's own limit, for the lanes that work
                add("compute", part * lanes, at)
                add("divergence", part * (1 - lanes), at)
            elif kind == "shared":
                add("dependency", part, at)
            elif kind in ("dependency", "sync", "branch", "frontend"):
                add(kind, part, at)
            else:
                unexplained += part
    named = sum(sum((r.get("stall_ni") or {}).values()) for r in rows)
    if idle and named < idle:
        unexplained += scheduler * agreed_idle * (idle - named) / idle
    return {"causes": causes, "unexplained": unexplained, "by_row": by_row, "memory": said, "samples": samples, "idle": idle,
            "issued": issued, "sampled_idle": sampled_idle, "busiest": busiest, "average": average, "scheduler": scheduler, "notes": notes}
