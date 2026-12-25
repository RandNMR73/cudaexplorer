"""From a recording to a record (perf/FORMAT.md). Each rule is written beside the evidence it uses.

Everything here is `untested`: no rule has been checked on a board. What a counter can't tell stays unexplained, even where a guess
would be easy, and the guess goes in the advice or the caveats.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import energy

from . import logs

UNCHECKED = "No cause for these boards has been checked on real hardware yet, so take this as a first reading."
MADE_UP = "This recording is made up, to test the reader. It says nothing about a real board."


def record(log, request):
    e = logs.engine()
    b = e.board(log.facts["board"])
    causes, extra = (_pi if log.facts["kind"] == "pi" else _mcu)(log, b, e)
    causes = _merged(causes)
    total = sum(c["share"] for c in causes)
    caveats = [UNCHECKED, *extra["caveats"]]
    if total > 1:
        if total > 1.02:
            caveats.append(f"The counters gave {total:.0%} of the time, since some cycles count twice. The shares are scaled to 100%.")
        for c in causes:
            c["share"] /= total
    causes = sorted((c for c in causes if c["share"] >= 0.005), key=lambda c: -c["share"])
    for c in causes:
        c["share"] = round(c["share"], 4)
    left = round(max(0.0, 1 - sum(c["share"] for c in causes)), 4)
    if not log.ended:
        caveats.append("The recording has no last line, so part of it may be missing.")
    fake = log.facts.get("made_up") == "yes"
    if fake:
        caveats.insert(0, MADE_UP)
    name = log.facts.get("function") or (log.facts.get("command") or "").split(" ")[0].rsplit("/", 1)[-1] or None
    causes_only = [{"id": c["id"], "share": c["share"]} for c in causes]
    used = {}
    if log.energy and log.energy[1] > 0:
        used = {"energy": energy.of(log.energy[0], log.energy[1], "measured", "recorded", log.energy[2])}
    return {**used, "format": 1, "backend": "embedded", "target": {"name": b["name"], "detail": f"{b['core']}, {log.facts.get('model') or b['maker']}"},
            "subject": {"file": log.facts.get("file") or str(log.path), "function": request.function or name, "digest": hashlib.sha256(log.path.read_bytes()).hexdigest()},
            "workload": {"inputs": {"n": int(log.facts["n"])} if log.facts.get("n", "").isdigit() else {}, "generated": False},
            "metric": extra["metric"], "limit": None, "causes": causes, "unexplained": left,
            "units": [{"id": "core", "kind": "core", "parent": None, "busy": 1.0, "share": 1.0, "causes": causes_only, "source": "recorded"}],
            "lines": extra["lines"], "advice": [_advice(c, b) for c in causes if c["id"] != "compute" and c["share"] >= 0.05][:3], "moves": [], "spans": [], "caveats": caveats,
            "answer": (MADE_UP + " " if fake else "") + _answer(causes, left, extra)}


def _cause(ident, share, detail, evidence):
    return {"id": ident, "share": max(0.0, min(1.0, share)), "source": "recorded", "detail": detail, "evidence": evidence}


def _merged(causes):
    """One row for each cause: two kinds of evidence for the same one are added up."""
    out = {}
    for c in sorted(causes, key=lambda c: -c["share"]):
        if c["id"] in out:
            was = out[c["id"]]
            was.update(share=was["share"] + c["share"], detail=was["detail"] + " and " + c["detail"], evidence=was["evidence"] + c["evidence"])
        else:
            out[c["id"]] = c
    return list(out.values())


def _metric(values):
    v = sorted(values)
    return {"name": "cycles", "unit": "cycles", "value": v[len(v) // 2], "low": v[0], "high": v[-1], "samples": len(v), "source": "recorded"}


def _answer(causes, left, extra):
    slow = next((c for c in causes if c["id"] != "compute"), None)
    top = causes[0] if causes else None
    if not top or left > top["share"]:
        text = f"This recording doesn't say why: {left:.0%} of the time is unexplained."
        return text + (f" It does show {slow['share']:.0%} going to {slow['detail']}." if slow and slow["share"] >= 0.05 else "")
    if top["id"] == "compute":
        text = f"{'Mostly useful work' if top['share'] >= 0.5 else 'The largest part is useful work'}: {top['share']:.0%} of the time is {top['detail']}."
        return text + (f" The rest is led by {slow['detail']}, {slow['share']:.0%}." if slow and slow["share"] >= 0.05 else "")
    return f"{top['share']:.0%} of the time goes to {top['detail']}." + (f" {left:.0%} is unexplained." if left >= 0.05 else "")


TRY = {"software floating point": ("Use fixed-point whole numbers, or float instead of double where the core has a float unit.", "Each operation is a call to a routine of dozens of instructions."),
       "divide": ("Divide by a constant, multiply by a reciprocal worked out once, or shift.", "Division takes many cycles on this core, and on a Cortex-M0+ it is a routine."),
       "64-bit maths": ("Keep sums and products in 32 bits where they fit, and widen once at the end.", "A 32-bit core needs several instructions, or a call, for each 64-bit one."),
       "unaligned data": ("Align the buffer, or copy it once into an aligned one.", "This core can't read a number at an odd address, so the compiler puts it together byte by byte."),
       "frontend": ("Put the function in RAM: __not_in_flash_func(name) on a Pico, a RAM section in the linker script on an STM32.", "Instructions that aren't in the cache wait for flash."),
       "l1_miss": ("Walk memory in order, and in blocks that fit the first cache.", "Loads miss the first cache and hit the second."),
       "memory": ("Walk memory in order, use smaller types, and work in blocks that fit the last cache.", "Loads go to main memory, which takes hundreds of cycles."),
       "dependency": ("Keep several independent sums, or let the compiler: -O3 -ffast-math when rounding may change.", "Each step waits for the last one's result."),
       "branch": ("Replace the branch with a choice that needs none, or sort the data first.", "The core guesses a branch wrong and starts again."),
       "tlb": ("Touch fewer pages at a time, or use huge pages.", "The core looks up where pages are.")}


def _advice(c, b):
    text, why = TRY.get(c["detail"]) or next((v for k, v in TRY.items() if k in c["detail"]), None) or TRY.get(c["id"]) or ("Look at the hottest lines first.", c["detail"])
    return {"cause": c["id"], "try": text, "predicted": None, "why": why + " How much it would save hasn't been worked out: that needs costs measured on a board."}


# ---------------------------------------------------------------- a microcontroller

ONE_AT_A_TIME = ("cortex-m0plus", "cortex-m4", "cortex-m33")      # one instruction a cycle at most, and no data cache on these boards


def _mcu(log, b, e):
    """Flash waits come from the same code timed in flash and in RAM; the rest from which routine the samples landed in."""
    warm, ram = log.runs.get(("flash", "warm")), log.runs.get(("ram", "warm"))
    timed = warm or ram
    if not timed:
        raise ValueError(f"{log.path.name} has no timed run." + (" Every run was too long for the 24-bit timer: use a smaller n." if log.too_long else ""))
    metric, caveats, causes, waits = _metric(timed), [], [], 0.0
    if log.too_long:
        caveats.append("Some runs were too long for the board's 24-bit timer and aren't counted.")
    if warm and ram:
        slow, fast = sorted(warm)[len(warm) // 2], sorted(ram)[len(ram) // 2]
        waits = max(0.0, (slow - fast) / slow)
        proof = [f"{slow:,} cycles from flash and {fast:,} from RAM, both after a first run"]
        if "flash" in log.cache:
            hit, asked = log.cache["flash"]
            proof.append(f"{asked - hit:,} of {asked:,} reads missed the flash cache")
        causes.append(_cause("frontend", waits, "waiting for code or constants from flash", proof))
    elif b["code"]["runs"] == "flash" and warm:
        caveats.append("The kernel was timed from flash only, so its waits aren't known. Time a copy in RAM as well (BOARDLOG_TIME(\"ram\", ...)).")
    cold = log.runs.get(("flash", "cold"))
    if cold and warm:
        caveats.append(f"The first run took {cold[0]:,} cycles and later ones {sorted(warm)[len(warm) // 2]:,}. The causes are for the later ones.")
    rows, note = _places(log, b, e)
    caveats += note
    total = sum(r["samples"] for r in rows)
    lines, sorts = {}, {}
    for r in rows:
        sort = r["sort"]
        if sort == "own" and b["core"] not in ONE_AT_A_TIME:
            sort = "unknown"
        sorts.setdefault(sort, []).append(r)
        if r["line"]:
            lines.setdefault((r["file"], r["line"]), []).append((sort, r["samples"]))
    own = 1 - waits
    names = {"float": ("overhead", "software floating point"), "long": ("overhead", "64-bit maths"), "unaligned": ("overhead", "unaligned data"), "copy": ("overhead", "copying memory"),
             "divide": ("divide", "divide"), "own": ("compute", "your own instructions")}
    for sort, got in sorts.items():
        if sort not in names:
            continue
        ident, detail = names[sort]
        n = sum(r["samples"] for r in got)
        busiest = {}
        for r in got:
            busiest[r["name"]] = busiest.get(r["name"], 0) + r["samples"]
        said = f"{n:,} of {total:,} samples in " + ", ".join(k for k, _ in sorted(busiest.items(), key=lambda x: -x[1])[:3])
        causes.append(_cause(ident, own * n / total, detail, [said]))
    if "unknown" in sorts and any(r["sort"] == "own" for r in sorts["unknown"]):
        caveats.append(f"The {b['core']} can start two instructions at once and has caches, and samples alone don't say which held your own code up. That part stays unexplained.")
    kinds = {k: v[0] for k, v in names.items()}
    out = []
    for (file, line), got in lines.items():
        n, parts = sum(x for _, x in got), {}
        for s, x in got:
            if s in kinds:
                parts[kinds[s]] = parts.get(kinds[s], 0) + x / n
        out.append({"file": file, "line": line, "share": round(n / total, 4), "causes": [{"id": k, "share": round(min(1.0, v), 4)} for k, v in parts.items()], "source": "recorded"})
    return causes, {"metric": metric, "caveats": caveats, "lines": sorted(out, key=lambda x: -x["share"])[:40]}


def _places(log, b, e):
    """Which function and line each sampled address is in, from the program's .elf beside the recording, and what sort of work it is."""
    if not log.pcs:
        return [], ["The recording has no samples, so only flash waits can be told apart." + ("" if b["build"]["arch"] == "thumb" else " Sampling isn't written for this core yet.")]
    elf = log.path.with_suffix(".elf")
    if not elf.is_file():
        return [], [f"The samples can't be read without the program they come from: put it beside the recording as {elf.name}."]
    return resolve(log.pcs, elf, b, e), []


def resolve(pcs, elf, b, e):
    code, text, err = e.core._call([*e.disassembler(b), "-l", "--no-show-raw-insn", str(elf)], str(Path(elf).parent), 60, 60_000_000)
    if code != 0:
        raise ValueError(f"llvm-objdump can't read {Path(elf).name}: {(err.strip().splitlines() or ['no reason given'])[0][:200]}")
    rows, name, file, line, out = [], None, None, None, []
    for t in text.splitlines():
        m = re.match(r"([0-9a-f]+) <(.+)>:$", t)
        if m:
            if not m[2].startswith("$"):
                name, file, line = m[2], None, None
            continue
        m = re.match(r"; (\S.*):(\d+)(?: \(discriminator \d+\))?$", t)
        if m:
            file, line = m[1], int(m[2]) or None
            continue
        m = re.match(r"\s*([0-9a-f]+):\s+(\S+)\s*(.*)$", t)
        if m:
            rows.append({"at": int(m[1], 16), "text": m[2] + "\t" + m[3].strip(), "op": m[2], "name": name, "file": file, "line": line})
    bytewise, index = e.by_bytes(rows), {r["at"]: i for i, r in enumerate(rows)}
    for at, n in pcs.items():
        i = index.get(at & ~1)
        r = rows[i] if i is not None else None
        got = e.helper(r["name"]) if r else None
        sort = "unknown" if not r else got[0] if got else "divide" if re.match(r"[us]div|divu?$|remu?$", r["op"]) else "unaligned" if i in bytewise else "own"
        out.append({"samples": n, "name": e.nice(r["name"]) if r else f"{at:#x}", "file": r["file"] if r and not got else None, "line": r["line"] if r and not got else None, "sort": sort})
    return out


# ---------------------------------------------------------------- a Raspberry Pi

NAMES = {"r01": "instruction cache misses", "r03": "first-level cache misses", "r17": "second-level cache misses", "r2a": "third-level cache misses", "r37": "loads that reached main memory", "r10": "wrong branch guesses"}


def _pi(log, b, e):
    """Counts from several runs, each as a share of its own run's cycles."""
    groups = [g for g in log.groups if g.get("cycles")]
    if not groups:
        raise ValueError(f"{log.path.name} has no cycle counts." + (" perf couldn't count: " + ", ".join(sorted(set(log.lost))[:6]) + "." if log.lost else ""))
    per = {k: v / g["cycles"] for g in groups for k, v in g.items() if re.fullmatch(r"r[0-9a-f]+", k)}
    ipc = sum(g.get("instructions", 0) / g["cycles"] for g in groups) / len(groups)
    caveats = []
    if log.lost:
        caveats.append(f"perf couldn't count these for the whole run, so they aren't used: {', '.join(sorted(set(log.lost)))}.")
    if any(x & 0xf for x in log.throttled):
        caveats.append("The Pi was slowed down while this ran, by heat or a weak power supply. Cycles still count, but the time was longer.")
    elif any(x & 0xf0000 for x in log.throttled):
        caveats.append("The Pi has been slowed down by heat or a weak power supply since it started.")
    causes = {"cortex-a53": _a53, "cortex-a76": _a76}.get(b["core"], _a72)(per, ipc, caveats)
    lines = [{"file": f, "line": n, "share": round(min(1.0, s), 4), "causes": [], "source": "recorded"} for s, _, f, n in log.report if f]
    return causes, {"metric": _metric([g["cycles"] for g in groups]), "caveats": caveats, "lines": sorted(lines, key=lambda x: -x["share"])[:40]}


def _work(ipc, width):
    return _cause("compute", ipc / width, "useful work", [f"{ipc:.2f} instructions a cycle; the core can start {width}"])


def _deeper(per):
    """Whether loads that miss the first cache mostly go past the second. Main memory takes roughly ten times as long, so one in ten is enough."""
    first, second = per.get("r03", 0), per.get("r17", 0)
    return "memory" if first and second / first > 0.1 else "l1_miss"


def _misses(per):
    return ", ".join(f"{per[k] * 1000:.2f} {NAMES[k]} per 1,000 cycles" for k in ("r03", "r17", "r2a", "r37") if k in per) or "no miss counts"


def _a53(per, ipc, caveats):
    """The Cortex-A53 counts the cycles it can't start an instruction, by what it waits for (Arm DDI 0500, events 0xE0 to 0xE8)."""
    out = [_work(ipc, 2)]
    if per.get("re7"):
        where = _deeper(per)
        out.append(_cause(where, per["re7"], "loads from main memory" if where == "memory" else "loads that miss the first cache", [f"{per['re7']:.0%} of cycles waited for a load that missed (event 0xE7)", _misses(per)]))
    wait = [(k, t) for k, t in (("re4", "an earlier result"), ("re5", "an address"), ("re6", "a floating-point or vector result")) if per.get(k)]
    if wait:
        out.append(_cause("dependency", sum(per[k] for k, _ in wait), "waiting for an earlier result", [f"{per[k]:.0%} of cycles waited for {t} (event 0x{k[1:].upper()})" for k, t in wait]))
    if per.get("re8"):
        out.append(_cause("memory", per["re8"], "stores that wait to reach memory", [f"{per['re8']:.0%} of cycles waited on a store (event 0xE8)"]))
    if per.get("re1"):
        out.append(_cause("frontend", per["re1"], "waiting for instructions", [f"{per['re1']:.0%} of cycles waited for the instruction cache (event 0xE1)"]))
    if per.get("re2"):
        out.append(_cause("tlb", per["re2"], "looking up where code is", [f"{per['re2']:.0%} of cycles (event 0xE2)"]))
    if per.get("re0"):
        if per.get("r10", 0) > 0.005:
            out.append(_cause("branch", per["re0"], "wrong branch guesses", [f"{per['re0']:.0%} of cycles had no instruction ready for another reason (event 0xE0)", f"{per['r10'] * 1000:.1f} wrong guesses per 1,000 cycles"]))
        else:
            caveats.append(f"{per['re0']:.0%} of cycles had no instruction ready, for a reason the counters don't give.")
    return out


def _a76(per, ipc, caveats):
    """The Cortex-A76 counts cycles in which its front end gave nothing or its back end took nothing (0x23, 0x24)."""
    out = [_work(ipc, 4)]
    if per.get("r23"):
        wrong = per.get("r10", 0) > 0.005
        out.append(_cause("branch" if wrong else "frontend", per["r23"], "wrong branch guesses" if wrong else "waiting for instructions",
                          [f"in {per['r23']:.0%} of cycles the front end gave nothing (event 0x23)", f"{per.get('r10', 0) * 1000:.1f} wrong guesses and {per.get('r14', 0) and per.get('r01', 0) * 1000:.1f} instruction cache misses per 1,000 cycles"]))
    if per.get("r24"):
        if per.get("r03", 0) > 0.01:
            far = per.get("r37", 0) > 0.1 * per["r03"] or per.get("r2a", 0) > 0.1 * per["r03"]
            where = "memory" if far else "l2_miss" if per.get("r17", 0) > 0.3 * per["r03"] else "l1_miss"
            out.append(_cause(where, per["r24"], {"memory": "loads from main memory", "l2_miss": "loads that miss the second cache", "l1_miss": "loads that miss the first cache"}[where],
                              [f"in {per['r24']:.0%} of cycles the back end took nothing (event 0x24)", _misses(per)]))
        else:
            caveats.append(f"In {per['r24']:.0%} of cycles the core's back end was full though few loads missed the caches. That is a chain of results, a divide or a busy unit; this counter can't say which, so it stays unexplained.")
    return out


def _a72(per, ipc, caveats):
    """The Cortex-A72 counts events but no stalled cycles, so nothing but the useful work can be given a share."""
    caveats.append("The Pi 4's core counts events, not the cycles it loses to them, so most of the time stays unexplained.")
    if per.get("r10", 0) > 0.005:
        caveats.append(f"Worth a look: {per['r10'] * 1000:.1f} wrong branch guesses per 1,000 cycles.")
    if per.get("r03", 0) > 0.01:
        caveats.append(f"Worth a look: {_misses(per)}.")
    return [_work(ipc, 3)]
