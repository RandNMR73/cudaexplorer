"""From a Linux recording to a record (perf/FORMAT.md). Every rule stands beside the evidence it uses; what a machine's counters can't tell stays unexplained.

The run is split in three steps. First by moments: was any thread running, or were they all waiting, and for what. Then the running time into waiting for
a free core, the kernel's own work, and the program's. Then the program's part by the processor's top-down counters, where it has them.

No recording from a real machine has been read yet: `UNCHECKED` says so in every answer.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import energy
from record import NO_CORE

UNCHECKED = "Nobody has checked this reader on a real Linux machine yet, so take the answer as a first reading."
UNTESTED = "Untested: Linux support has only read made-up recordings so far, so check this against another tool."
MADE_UP = "This recording is made up, to test the reader. It says nothing about a real machine."
FEW = 10                    # moments under which the waits aren't trusted: half a second

# The kernel function a thread sleeps in (/proc/PID/wchan) -> what it waits for. The order decides when several fit, and when threads wait for different
# things: a thread that waits for another one is behind whatever that one waits for.
WAITS = (
    ("storage", "a disk or a file", r"^D:|io_schedule|folio_wait|wait_on_page|blk_|submit_bio|jbd2|ext4|xfs_|btrfs|nfs|filemap|fsync"),
    ("network", "another machine or a socket", r"inet_|tcp_|udp_|sk_wait|skb_|unix_stream|sock_"),
    ("waiting", "a timer: the program sleeps", r"nanosleep|sleep|do_sigtimedwait"),
    ("waiting", "something it polls for: a socket, a pipe or a timer", r"poll|epoll|select|io_uring|io_cqring|aio_"),
    ("waiting", "another process, through a pipe", r"pipe|anon_"),
    ("waiting", "a person or a terminal", r"n_tty|tty_"),
    ("sync", "a lock, or another thread", r"futex|rwsem|mutex|sem_"),
    ("waiting", "a process it started", r"do_wait|wait4|kernel_wait"),
)
VENDORS = {"0x41": "Arm", "0x43": "Cavium", "0x46": "Fujitsu", "0x48": "HiSilicon", "0x4e": "NVIDIA", "0x50": "Applied Micro", "0x51": "Qualcomm", "0x61": "Apple", "0xc0": "Ampere"}
PARTS = {"0xd03": "Cortex-A53", "0xd05": "Cortex-A55", "0xd07": "Cortex-A57", "0xd08": "Cortex-A72", "0xd0b": "Cortex-A76", "0xd0c": "Neoverse N1", "0xd40": "Neoverse V1",
         "0xd49": "Neoverse N2", "0xd4f": "Neoverse V2", "0xd83": "Neoverse V3", "0xd8e": "Neoverse N3"}
TRY = {
    "storage": ("Read or write in larger pieces, read ahead in another thread, or keep the data in memory.", "Nothing ran while it waited."),
    "network": ("Send requests at the same time, keep connections open, or ask for more in one request.", "Nothing ran while it waited."),
    "waiting": ("See what the program waits for here, and whether it could work meanwhile.", "Nothing ran while it waited."),
    "sync": ("Hold the lock for less time, give each thread its own data, or split the lock.", "Every thread stood still behind another."),
    "system": ("Make fewer and larger system calls, reuse memory instead of asking for it again, and run no more threads than there are cores.", "This is the system's own work, or time without a core."),
    "memory": ("Walk memory in order, use smaller types, and work in blocks that fit the caches.", "The core waited for data."),
    "l1_miss": ("Work in blocks that fit the first cache.", "The core waited for its second cache."),
    "l2_miss": ("Work in blocks that fit the second cache.", "The core waited for its last cache."),
    "dependency": ("Look at the hottest line for a chain in which each step needs the last one's result, and for divisions.", "The core had work but couldn't start it."),
    "divide": ("Divide by a constant, or multiply by a reciprocal worked out once.", "Division holds its unit for many cycles."),
    "branch": ("Replace the branch with a choice that needs none, or sort the data first.", "The core guessed wrong and threw work away."),
    "frontend": ("Make the hot code smaller: less inlining and unrolling, and a profile-guided build.", "The core waited for instructions."),
}


def record(log, request, path) -> dict:
    wall = log.count("duration_time") or 1e3 * (log.number("wall") or 0)        # milliseconds
    if not wall:
        raise ValueError(f"{log.name} doesn't say how long the program ran" + (", and its end is missing" if not log.ended else ", or it ran for less than a hundredth of a second") + ". Record it again" + (" with more work." if log.ended else "."))
    caveats, fake = [UNCHECKED], log.facts.get("made_up") == "yes"
    parts, clues = _moments(log, wall, caveats)
    running = parts.pop("running")
    causes = [_cause(c, sum(s for s, _, _ in got), max(got)[1], "; ".join(e for _, _, e in sorted(got, reverse=True)[:3]), [(d, s) for s, d, _ in got]) for c, got in parts.items()]
    on_core = _running(log, running, causes, caveats)
    clues += _clues(log)
    causes = _tidy(causes)
    left = max(0.0, 1 - sum(c["share"] for c in causes))
    caveats += _notes(log, wall)
    if clues:
        caveats.append("Clues that can't be turned into time: " + "; ".join(clues) + ".")
    if fake:
        caveats.insert(0, MADE_UP)
    machine, detail = _machine(log)
    code = int(log.number("exit") or 0)
    code = code if code < 256 else 0                    # a shell knows no other
    lines = [{"file": f, "line": n, "share": min(1.0, s * on_core), "causes": [], "source": "recorded", "function": fn} for s, f, n, fn in sorted(log.lines, reverse=True)[:60]]
    rec = {"format": 1, "backend": "linux", "target": {"name": machine, "detail": detail},
           "subject": {"file": log.facts.get("program", log.name), "function": log.facts.get("program", ""), "digest": hashlib.sha256(Path(path).read_bytes()).hexdigest()},
           "workload": {"inputs": {}, "generated": False},
           "metric": {"name": "time of one run", "unit": "ms", "value": wall, "low": wall, "high": wall, "samples": 1, "source": "recorded"}, "limit": None,
           "causes": causes, "unexplained": left, "units": _units(log, wall), "moves": [], "spans": [], "stages": _stages(log, on_core), "lines": lines,
           "advice": [{"cause": c["id"], "try": TRY[c["id"]][0], "predicted": None, "at_most": c["share"], "why": TRY[c["id"]][1]} for c in causes if c["id"] in TRY and c["share"] >= 0.05][:3],
           "energy": _energy(log, wall / 1e3), "caveats": caveats, "answer": (MADE_UP if fake else UNTESTED) + " " + (f"The program failed: it ended with exit code {code}. " if code else "") + _answer(log, causes, left, clues),
           **({"failed": {"code": code, "said": ""}} if code else {})}
    return rec


def _cause(ident, share, detail, evidence, parts=()):
    c = {"id": ident, "share": share, "source": "recorded", "detail": detail, "evidence": evidence}
    if len(parts) > 1 or any(n == NO_CORE for n, _ in parts):
        c["parts"] = [{"name": n, "share": min(1.0, s), "source": "recorded", "file": None, "line": None} for n, s in sorted(parts, key=lambda p: -p[1])]
    return c


def _tidy(causes):
    total = sum(c["share"] for c in causes)
    if total > 1:                                       # rounding only: each step splits what the one before it left
        for c in causes:
            for x in (c, *c.get("parts", ())):
                x["share"] /= total
    return sorted((c for c in causes if c["share"] >= 0.002), key=lambda c: -c["share"])


def _wait(names):
    """(cause, in words) for a moment in which every thread waited, from the kernel functions they slept in."""
    for ident, said, pattern in WAITS:
        if any(re.search(pattern, n) for n in names):
            return ident, said
    return None, ""


def _moments(log, wall, caveats):
    """{"running": share, cause: [(share, in words, evidence)]}, and clues."""
    total = sum(log.moments.values())
    cpu = log.count("task-clock") or 1e3 * ((log.number("user") or 0) + (log.number("system") or 0))
    if total < FEW:
        if cpu <= 0:
            caveats.append("The run was too short to see what it waited for. Record one that takes at least a second.")
            return {"running": 0.0}, []
        run = min(1.0, cpu / wall)
        if run < 0.98:
            caveats.append(f"It was on a core for {cpu:,.0f} of {wall:,.0f} ms. What it waited for in the rest wasn't seen, because the run was too short or /proc couldn't be followed.")
        return {"running": run}, []
    out, unknown = {"running": log.moments.get("running", 0) / total}, 0.0
    for what, w in log.moments.items():
        if what == "running":
            continue
        names = what.split("+")
        ident, said = _wait(names)
        if not ident:
            unknown += w / total
            continue
        real = sorted({n.replace("D:", "") for n in names} - {"0"})[:3]
        out.setdefault(ident, []).append((w / total, said, f"in {w / total:.0%} of {total:,.0f} moments no thread ran" + (f"; they slept in {', '.join(real)}" if real else "")))
    for ident in [k for k in out if k != "running"]:    # the same words once
        by = {}
        for s, said, e in out[ident]:
            was = by.get(said, (0.0, "", ""))
            by[said] = (s + was[0], said, e if s > was[0] else was[2])
        out[ident] = list(by.values())
    if unknown >= 0.01:
        caveats.append(f"In {unknown:.0%} of the run every thread waited, and this kernel didn't say for what.")
    return out, []


def _add(causes, ident, share, detail, evidence):
    if share <= 0:
        return
    was = next((c for c in causes if c["id"] == ident), None)
    if not was:
        causes.append(_cause(ident, share, detail, evidence, [(detail, share)] if detail == NO_CORE else ()))
        return
    parts = [(p["name"], p["share"]) for p in was.get("parts") or [{"name": was["detail"], "share": was["share"]}]] + [(detail, share)]
    causes[causes.index(was)] = _cause(ident, was["share"] + share, detail if share > was["share"] else was["detail"], f"{was['evidence']}; {evidence}", parts)


def _running(log, running, causes, caveats):
    """Splits the running part among the causes, and returns the part of the run that was on a core."""
    ran, waited = sum(t["ran"] for t in log.threads), sum(t["waited"] for t in log.threads)
    ready = waited / (ran + waited) if ran + waited else 0.0
    if ready >= 0.01:
        _add(causes, "system", running * ready, NO_CORE, f"its threads ran for {ran / 1e9:.2f} s and stood in line for a core for {waited / 1e9:.2f} s (schedstat)")
    on = running * (1 - ready)
    user, system = log.number("user") or 0.0, log.number("system") or 0.0
    kernel = system / (user + system) if user + system else 0.0
    if kernel >= 0.01:
        faults = log.number("minor_faults") or 0
        _add(causes, "system", on * kernel, "the kernel's own work", f"{system:.2f} of {user + system:.2f} s on a core were in the kernel" + (f", with {faults:,.0f} page faults" if faults else ""))
    own = on * (1 - kernel)
    split, note = _topdown(log)
    caveats += note
    for ident, share, detail, evidence in split:
        _add(causes, ident, own * share, detail, evidence)
    return on


def _topdown(log):
    """[(cause, part of the program's own time, detail, evidence)] and what to say, from the processor's top-down counters or, without them, its count of stalled cycles."""
    m, note = log.metrics, []

    def has(*names):
        return next((m[n][0] for n in names if n in m), None)
    one = {k: has(*v) for k, v in {"work": ("retiring",), "front": ("frontend_bound",), "wrong": ("bad_speculation",), "back": ("backend_bound",)}.items()}
    smt = has("smt_contention") or 0.0
    if None in one.values():
        cycles, front, back = log.count("cycles", "cpu-cycles"), log.count("stalled-cycles-frontend"), log.count("stalled-cycles-backend")
        if not cycles or front is None and back is None:
            note.append("There are no counters that say what the core waited for, so the time on a core is unexplained." if log.counts else
                        "Without perf nothing says what the core did, so the time on a core is unexplained." + (f" ({log.facts['no_perf']}.)" if log.facts.get("no_perf") else ""))
            return [], note
        front = min(1.0, (front or 0) / cycles)
        if back is not None:
            note.append(f"In {min(1.0, back / cycles):.0%} of the cycles the core's back end stood still. This processor's counters don't say whether for memory, an earlier result or a busy unit, so that part is unexplained.")
        return ([("frontend", front, "waiting for instructions", f"in {front:.0%} of cycles the front end gave nothing (stalled-cycles-frontend)")] if front >= 0.01 else []), note
    total = sum(one.values()) + smt
    if not 0.85 <= total <= 1.15:
        note.append(f"The top-down counters add up to {total:.0%} instead of 100%, so they aren't used. Counters that take turns can do that in a short run: record a longer one.")
        return [], note
    one = {k: v / total for k, v in one.items()}
    least = min(m[n][1] for n in ("retiring", "frontend_bound", "bad_speculation", "backend_bound"))
    how = "top-down counters" + (f", counted for {least:.0%} of the run and scaled up" if least < 0.95 else "")
    out = [("compute", one["work"], "useful work", f"{one['work']:.0%} of the core's slots did work that counted ({how})"),
           ("frontend", one["front"], "waiting for instructions", f"{one['front']:.0%} of the slots had no instruction ready ({how})")]
    wrong, again = has("branch_mispredicts", "bad_speculation_mispredicts"), has("machine_clears", "bad_speculation_pipeline_restarts") or 0.0
    part = wrong / (wrong + again) if wrong is not None and wrong + again else 1.0
    out.append(("branch", one["wrong"] * part, "wrong branch guesses", f"{one['wrong']:.0%} of the slots did work that was thrown away" + (f", {part:.0%} of it after a wrong branch" if part < 1 else "") + f" ({how})"))
    if part < 0.95 and one["wrong"] > 0.02:
        note.append(f"{one['wrong'] * (1 - part):.0%} of the slots were lost because the core started over for a reason other than a branch, often a load that overlapped an earlier store.")
    if smt / total >= 0.01:
        note.append(f"{smt / total:.0%} of the slots went to the other program or thread on the same core.")
    memory, core = has("memory_bound", "backend_bound_memory"), has("core_bound", "backend_bound_cpu")
    if not memory and not core:
        if one["back"] >= 0.05:
            note.append(f"{one['back']:.0%} of the slots waited in the back end. This recording doesn't say whether for memory or for a result, so that part is unexplained.")
        return [x for x in out if x[1] >= 0.005], note
    memory, core = memory or 0.0, core or 0.0
    memory, core = (one["back"] * x / (memory + core) for x in (memory, core))
    deep = {k: has(k) or 0.0 for k in ("l1_bound", "l2_bound", "l3_bound", "dram_bound", "store_bound")}
    if sum(deep.values()) > 0:
        for k, ident, said in (("dram_bound", "memory", "loads from main memory"), ("store_bound", "memory", "stores that wait to reach memory"), ("l3_bound", "l2_miss", "loads that the last cache answered"),
                               ("l2_bound", "l1_miss", "loads that the second cache answered"), ("l1_bound", "dependency", "loads that hit the first cache, or were held up there")):
            out.append((ident, memory * deep[k] / sum(deep.values()), said, f"{k.replace('_', ' ')} in the {how}"))
    else:
        out.append(("memory", memory, "loads and stores; which cache answered isn't known", f"{memory:.0%} of the slots waited for memory ({how})"))
    out.append(("dependency", core, "earlier results or a busy unit", f"{core:.0%} of the slots waited in the core itself ({how})"))
    return [x for x in out if x[1] >= 0.005], note


def _clues(log):
    out, cycles, done = [], log.count("cycles", "cpu-cycles"), log.count("instructions")
    if cycles and done:
        out.append(f"{done / cycles:.2f} instructions a cycle")
    for event, said in (("branch-misses", "wrong branch guesses"), ("cache-misses", "last-cache misses, as perf names them on this chip"), ("dTLB-load-misses", "loads whose page had to be looked up")):
        if done and event in log.counts:
            out.append(f"{1000 * log.counts[event][0] / done:.2f} {said} per 1,000 instructions")
    if log.count("major-faults") or log.number("major_faults"):
        out.append(f"{log.count('major-faults') or log.number('major_faults'):,.0f} pages read from disk")
    return out


def _notes(log, wall):
    out = ["The program ran once, so how much two runs differ isn't known."]
    if log.moments:
        out.append(f"What the threads waited for comes from {sum(log.moments.values()):,.0f} looks, about 20 a second. Looking costs a little time on another core.")
    if log.sampled.startswith("cpu-clock"):
        out.append("The hot functions come from a timer, not from a cycle counter: this machine offers none, which is usual in a virtual machine.")
    if log.sampled.endswith(":u") or log.number("paranoid") is not None and log.number("paranoid") >= 2:
        out.append("The counters leave out the kernel, because this machine lets a user count only their own code (perf_event_paranoid).")
    if log.lost:
        out.append(f"perf couldn't count {', '.join(sorted(set(log.lost))[:6])}.")
    cores, load = log.number("cores"), log.number("load")
    if cores and load and load > cores * 0.7:
        out.append(f"The machine was busy before it began: a load of {load:g} on {cores:.0f} cores.")
    if log.limit and log.limit[1] / 1e3 >= 0.01 * wall:
        out.append(f"The container's own limit held the program back {log.limit[0]:,.0f} times, {log.limit[1] / 1e3:,.0f} ms in all. Those are in the time without a core. A higher CPU limit would help, not a change in the code.")
    if log.number("exit"):
        out.append(f"The program ended with exit code {log.number('exit'):.0f}, so it may not have done all its work.")
    if log.number("more_threads"):
        out.append(f"{log.number('more_threads'):,.0f} more threads did less work and are left out.")
    if not log.ended:
        out.append("The recording has no last line, so part of it is missing.")
    return out


def _machine(log):
    c, arch = log.cpu, log.facts.get("arch", "")
    name = next((c[k] for k in ("model name", "Model Name", "cpu model", "uarch", "cpu", "machine") if c.get(k)), "")
    maker, part = c.get("CPU implementer", "").lower(), c.get("CPU part", "").lower()
    if maker and not name:
        name = (PARTS.get(part) if maker == "0x41" else None) or f"{VENDORS.get(maker, f'maker {maker}')} core {part}"
    if arch == "s390x" and name == c.get("machine"):
        name = f"IBM Z, machine type {name}"
    cores = log.number("cores")
    return name or f"a Linux machine ({arch or 'processor not named'})", ", ".join(x for x in (arch, f"{cores:.0f} cores" if cores else "", f"Linux {log.facts['kernel']}" if log.facts.get("kernel") else "") if x)


def _units(log, wall):
    out, used, all_ = [], {}, sum(t["ran"] for t in log.threads) or sum(t["running"] for t in log.threads) or 1.0
    total, by_time = sum(log.moments.values()) or 1.0, any(t["ran"] for t in log.threads)
    for t in log.threads:
        used[t["name"]] = used.get(t["name"], 0) + 1
        ran = t["ran"] if by_time else t["running"]
        on, line = t["running"] / t["seen"], t["waited"] / (t["ran"] + t["waited"]) if t["ran"] + t["waited"] else 0.0
        out.append({"id": t["name"] + (f" {used[t['name']]}" if used[t["name"]] > 1 else ""), "kind": "thread", "parent": None, "causes": [], "source": "recorded",
                    "busy": min(1.0, ran / 1e6 / wall if by_time else t["running"] / total), "share": min(1.0, ran / all_),
                    "states": {"running": on * (1 - line), "ready": on * line, "blocked": 1 - on, "source": "recorded"}})
    seen = set()
    for u in out:                                       # a thread may be called what another one was numbered
        while u["id"] in seen:
            u["id"] += "'"
        seen.add(u["id"])
    return out


def _stages(log, on_core):
    """The hot functions: named parts of the run, by samples. One in two libraries or programs is two."""
    rows, out = {}, []
    for share, _, lib, fn in log.functions:
        rows[f"{fn} ({lib})"] = rows.get(f"{fn} ({lib})", 0.0) + share
    much = max(1.0, sum(rows.values()))
    for name, share in sorted(rows.items(), key=lambda r: -r[1])[:40]:
        out.append({"name": name, "parent": None, "share": share / much * on_core, "causes": [], "limit": None, "bytes": None, "saves": None, "source": "recorded"})
    return out


def _energy(log, seconds):
    packages = [e for e in log.energy if re.match(r"package", e[1])]
    if not packages:
        state = log.facts.get("energy_state")
        return energy.unknown("the machine's energy counters (RAPL) to be readable: only its administrator can allow that, and nothing here asks for it" if state == "refused"
                              else "a power meter, or a processor whose energy counters Linux shows (Intel and AMD, in /sys/class/powercap); this machine shows none")
    if seconds < 0.05:
        return energy.unknown("a longer run: this one was too short for the counters")
    joules = 0.0
    for _, _, a, b, size in packages:
        if size and seconds * 500 > size / 1e6:         # at 500 W it could have gone round more than once
            return energy.unknown("a shorter run: the counter may have started over more than once in this one")
        if b < a and not size:
            return energy.unknown("another run: a counter started over in this one")
        joules += (b - a if b >= a else b + size - a) / 1e6
    if joules / seconds > 2000 * len(packages):
        return energy.unknown("another recording: the counters in this one can't be right")
    maker = log.cpu.get("vendor id", "") + log.cpu.get("model name", "")
    n = len(packages)
    return energy.of(joules, seconds, kind="measured" if "Intel" in maker else "estimate", source="recorded",
                     covers=f"{'the whole processor' if n == 1 else f'all {n} processors'} from RAPL counters, idle power and every other program that ran at the time included; memory is only in it when the chip counts it so",
                     notes=["Nothing here can say how much of it was this program's."])


def _answer(log, causes, left, clues):
    hot = max(log.functions, default=None)
    where = f" The hottest function is {hot[3]}, with {hot[0]:.0%} of the time on a core." if hot and hot[0] >= 0.05 else ""
    top = causes[0] if causes else None
    if not top or left > top["share"]:
        led = next((c for c in causes if c["id"] != "compute" and c["share"] >= 0.05), None)
        return f"This recording can't say why most of the time went: {left:.0%} is unexplained." + (f" It does show {led['share']:.0%} going to {led['detail']}." if led else "") + where
    if top["id"] == "compute":
        slow = next((c for c in causes[1:] if c["share"] >= 0.05), None)
        return f"Mostly useful work: {top['share']:.0%} of the time." + (f" After that comes {slow['detail']}, {slow['share']:.0%}." if slow else "") + where
    return f"{top['share']:.0%} of the time went to {'waiting for a free core' if top['detail'] == NO_CORE else top['detail']}" + ({"network": " (waiting for it)", "storage": " (waiting for it)"}.get(top["id"], "")) + "." + (f" {left:.0%} is unexplained." if left >= 0.05 else "") + where
