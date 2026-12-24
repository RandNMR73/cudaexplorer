"""Ask the chip: a few instructions and a size to sweep go in, a repeated measurement with its spread comes out. It runs on this Mac.

What the instructions find: x0 = the place to go on from, x1 = the memory, x2 = its size less 1, x3 = its size. The memory is a ring: at every
`step` bytes stands the distance from x1 of the next place, in random order, so `ldr x0, [x1, x0]` goes from place to place and never lets the
hardware guess the next one. x4-x15, x17 and x19-x28 hold 1, and v0-v31 hold 1.0 twice. x16 counts the passes, so it is taken, as are x18, x29 and sp.
A loop stands around the instructions; its own two (sub, cbnz) are inside the times. Any {name} in the text is replaced by the number swept.
"""
from __future__ import annotations

import contextlib
import datetime
import fcntl
import importlib.util
import os
import re
import shlex
import statistics
import subprocess
import sys
import tempfile
import time
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAMPLES, CYCLES = 7, 600_000                  # samples of each point in a round, cycles in a sample
ROUNDS, MOST_ROUNDS, CLOSE = 2, 12, 0.08      # rounds that must agree, rounds at most, and how near is agreeing
FILL = 96                                     # copies are added until a pass has this many instructions, so that the loop's own two hardly count
MOST_POINTS, MOST_LINES, MOST_BYTES = 80, 60_000, 256 << 20
BUSY_WARN, BUSY_STOP = 0.25, 0.60             # other programs' part of all cores, when the memory asked about is shared with them
TAKEN = re.compile(r"(?<![\w.])([xw](?:16|18|29)|sp|wsp|fp)(?!\w)", re.I)
NOT_ALLOWED = re.compile(r"^\s*(svc|hvc|smc|brk|hlt|eret|wfi|wfe)\b|^\s*\.(incbin|include|section|globl|global|text|data|quad|org|macro)\b", re.I)
SIGNALS = {4: "this chip refused an instruction (SIGILL)", 11: "it read or wrote outside the memory (SIGSEGV)", 10: "it read or wrote a bad address (SIGBUS)", 5: "it hit a trap (SIGTRAP)", 8: "it divided by zero (SIGFPE)"}
CORES = {"P": "performance", "E": "efficiency"}
UNITS = {"": 1, "K": 1 << 10, "M": 1 << 20, "G": 1 << 30}


class Refused(ValueError):
    """Something a person or an agent can put right. The text says how."""


# ---------------------------------------------------------------- this Mac

def sysctl(name, default=""):
    try:
        return subprocess.run(["/usr/sbin/sysctl", "-n", name], capture_output=True, text=True, timeout=5).stdout.strip() or default
    except OSError:
        return default


@lru_cache(1)
def here():
    """This computer's chip, or None when it isn't one that can be asked."""
    if sys.platform != "darwin" or sysctl("hw.optional.arm64") != "1":
        return None
    n = lambda k: int(sysctl(k, "0"))  # noqa: E731
    name = sysctl("machdep.cpu.brand_string", "Apple silicon")
    return {"id": re.sub(r"\W+", "_", name.lower()).strip("_"), "name": name, "os": "macOS " + sysctl("kern.osproductversion"), "line": n("hw.cachelinesize"), "page": n("hw.pagesize"),
            "cores": {c: {"count": n(f"hw.perflevel{i}.physicalcpu"), "l1i": n(f"hw.perflevel{i}.l1icachesize"), "l1d": n(f"hw.perflevel{i}.l1dcachesize"), "l2": n(f"hw.perflevel{i}.l2cachesize")}
                      for i, c in enumerate("PE") if n(f"hw.perflevel{i}.physicalcpu")}}


def busiest(most=3):
    """The programs that use most of the processor now, by name."""
    said = subprocess.run(["ps", "-A", "-o", "%cpu=,comm="], capture_output=True, text=True).stdout
    rows = [x.split(None, 1) for x in said.splitlines() if len(x.split(None, 1)) == 2]
    use = {}
    for cpu, name in rows:
        use[name.rsplit("/", 1)[-1]] = use.get(name.rsplit("/", 1)[-1], 0) + float(cpu.replace(",", "."))
    return [f"{n} ({u:.0f}% of a core)" for n, u in sorted(use.items(), key=lambda x: -x[1])[:most] if u >= 10]


@contextlib.contextmanager
def alone(limit=120):
    """One measurement at a time on this computer. The lock goes with the process, so a crash can't leave it held."""
    at = Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer"))
    at.mkdir(parents=True, exist_ok=True)
    with open(at / "ask.lock", "a") as f:
        start = time.time()
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.time() - start > limit:
                    raise Refused("Another question is still being measured. Ask again when it is done.") from None
                time.sleep(0.2)
        yield


# ---------------------------------------------------------------- the question

def number(text):
    m = re.fullmatch(r"(\d+)\s*([KMG]?)i?B?", str(text).strip(), re.I)
    if not m:
        raise Refused(f"{text} isn't a whole number. Write 64, 64K or 8M.")
    return int(m[1]) * UNITS[m[2].upper()]


def values(text):
    """The numbers in 1,2,4 or 16K..64M (doubling, with a point halfway) or 100..800:50 (in steps of 50)."""
    if isinstance(text, list):
        out = [number(x) for x in text]
    else:
        out = []
        for part in str(text).split(","):
            m = re.fullmatch(r"\s*([^.:\s]+)\s*\.\.\s*([^.:\s]+)\s*(?::\s*([^\s:]+))?\s*", part)
            if not m:
                out.append(number(part))
                continue
            lo, hi, by = number(m[1]), number(m[2]), number(m[3]) if m[3] else 0
            if hi < lo or m[3] and not by:
                raise Refused(f"{part.strip()} goes nowhere. Write the smaller number first.")
            if by:
                if (hi - lo) / by > MOST_POINTS:
                    raise Refused(f"That is {(hi - lo) // by + 1} points; the most is {MOST_POINTS}. Use a larger step.")
                out += range(lo, hi + 1, by)
            else:
                v = max(1, lo)
                while v <= hi:
                    out += [v] + ([v * 3 // 2] if v * 3 // 2 <= hi and v > 1 else [])
                    v *= 2
    out = sorted(set(out))
    if len(out) > MOST_POINTS:
        raise Refused(f"That is {len(out)} points; the most is {MOST_POINTS}.")
    return out


def lines_of(code):
    text = "\n".join(code) if isinstance(code, list) else str(code)
    return [y for x in text.splitlines() for y in (z.split("//")[0].strip() for z in x.split(";")) if y]


def fill(lines, put):
    def one(m):
        if m[1] not in put:
            raise Refused(f"{{{m[1]}}} has no value. Give one with sweep ({m[1]}=1,2,4) or set ({m[1]}=3).")
        return str(put[m[1]])
    return [re.sub(r"\{(\w+)\}", one, x) for x in lines]


def length(lines):
    """How many instructions these lines are, .rept blocks counted out. None when only the assembler can say."""
    total, stack = 0, []
    for x in lines:
        m = re.fullmatch(r"\.rept\s+(\d+)", x)
        if m:
            stack.append((total, int(m[1])))
            total = 0
        elif x == ".endr":
            if not stack:
                raise Refused("There is an .endr without its .rept.")
            was, times = stack.pop()
            total = was + total * times
        elif not x.startswith(".") and not re.fullmatch(r"[\w.$]+:", x):
            total += 1
    if stack:
        raise Refused("A .rept has no .endr.")
    return total


def question(code, setup=(), sweep=None, size=None, step=None, copies=None, cores="PE", put=None):
    """What to measure, checked. sweep is {"name", "values"}; size and step may each be a range instead, and one thing is swept."""
    mac = here()
    if not mac:
        raise Refused("Only a Mac with Apple silicon can be asked so far: the measurement uses the cycles macOS counts for each thread.")
    body, before = lines_of(code), lines_of(setup or [])
    if not body:
        raise Refused("Give the instructions to time, such as 'add x0, x0, x1'.")
    for x in body + before:
        if TAKEN.search(x):
            raise Refused(f"{TAKEN.search(x)[0]} is taken by the loop or by macOS, in: {x}. Use x4 to x15, x17 or x19 to x28.")
        if NOT_ALLOWED.search(x):
            raise Refused(f"This isn't allowed here: {x}")
    axes = []
    if sweep:
        if not re.fullmatch(r"[A-Za-z]\w*", str(sweep.get("name", ""))):
            raise Refused("A sweep needs a name and values: n=1,2,4.")
        if not any("{" + sweep["name"] + "}" in x for x in body + before):
            raise Refused(f"Nothing in the instructions says {{{sweep['name']}}}, so sweeping it changes nothing.")
        axes.append((sweep["name"], values(sweep["values"])))
    sizes, steps = values(size) if size is not None else [16384], values(step) if step is not None else [mac["line"]]
    if len(sizes) > 1:
        axes.append(("size", sizes))
    if len(steps) > 1:
        axes.append(("step", steps))
    if len(axes) > 1:
        raise Refused(f"Sweep one thing at a time; this sweeps {' and '.join(a[0] for a in axes)}.")
    cores = "".join(c for c in "PE" if c in str(cores).upper() and c in mac["cores"])
    if not cores:
        raise Refused(f"cores must be P, E or PE; this chip has {' and '.join(mac['cores'])}.")
    name, xs = axes[0] if axes else (None, [None])
    points = []
    for x in xs:
        s, t = x if name == "size" else sizes[0], x if name == "step" else steps[0]
        if t < 8 or t % 8 or s < t or s > MOST_BYTES:
            raise Refused(f"The memory must be from one step to 256M, and a step a multiple of 8 bytes. This was size {s}, step {t}.")
        at = {**(put or {}), "size": s, "step": t, **({name: x} if name else {})}
        one, first = fill(body, at), fill(before, at)
        n = length(one)
        k = copies or max(1, FILL // max(1, n)) | 1              # odd: with as many copies as the ring has places, each load would always give the same value, and a chip can learn to guess it
        if n * k > MOST_LINES or n * k < 1:
            raise Refused(f"A pass of {n * k:,} instructions can't be timed; it must be from 1 to {MOST_LINES:,}.")
        points.append({"x": x, "body": one, "setup": first, "copies": k, "size": s, "step": t, "memory": bool(re.search(r"\[", " ".join(one)))})
    return {"code": body, "setup": before, "sweep": {"name": name, "values": xs} if name else None, "cores": cores, "points": points, "put": put or {},
            "copies": copies, "size": size, "step": step}


def again(q):
    """The command that asks the same."""
    out = ["python3", "explorer.py", "ask", "; ".join(q["code"])]
    text = lambda v: ",".join(map(str, v)) if isinstance(v, list) else str(v)  # noqa: E731
    if q["setup"]:
        out += ["--setup", "; ".join(q["setup"])]
    if q["sweep"] and q["sweep"]["name"] not in ("size", "step"):
        v = q["sweep"]["values"]
        by = {b - a for a, b in zip(v, v[1:])}
        out += ["--sweep", f"{q['sweep']['name']}=" + (f"{v[0]}..{v[-1]}:{by.pop()}" if len(v) > 2 and len(by) == 1 else text(v))]
    for k in ("size", "step", "copies"):
        if q[k] is not None:
            out += [f"--{k}", text(q[k])]
    for k, v in q["put"].items():
        out += ["--set", f"{k}={v}"]
    if q["cores"] != "PE":
        out += ["--cores", q["cores"]]
    return " ".join(shlex.quote(x) for x in out)


# ---------------------------------------------------------------- the program

SAVED = [f"x{i}, x{i + 1}" for i in range(19, 29, 2)] + [f"d{i}, d{i + 1}" for i in range(8, 16, 2)]


def assembly(points):
    out = [".text", ".globl _enter", ".p2align 4", "_enter:", "stp x29, x30, [sp, #-176]!", *(f"stp {r}, [sp, #{16 + 16 * i}]" for i, r in enumerate(SAVED)),
           "mov x17, x0", "mov x16, x1", "mov x0, x2", "mov x1, x3", "mov x3, x4", "sub x2, x3, #1", "str x17, [sp, #160]", "mov x30, x17",
           *(f"mov x{i}, #1" for i in (*range(4, 16), 17, *range(19, 29))), *(f"fmov v{i}.2d, #1.0" for i in range(32)), "cmp x4, #1", "blr x30",
           *(f"ldp {r}, [sp, #{16 + 16 * i}]" for i, r in enumerate(SAVED)), "ldp x29, x30, [sp], #176", "ret"]
    for i, p in enumerate(points):
        out += [".p2align 6", f"Lask{i}:", "str x30, [sp, #168]", *p["setup"], ".p2align 6", f"Lpass{i}:"]
        for _ in range(p["copies"]):
            out += p["body"]
        out += ["sub x16, x16, #1", f"cbnz x16, Lpass{i}", "ldr x30, [sp, #168]", "ret"]
    out += [".section __DATA,__const", ".globl _cases", ".p2align 3", "_cases:"]
    for i, p in enumerate(points):
        out += [f".quad Lask{i}, {p['size']}, {p['step']}, 1"]
    return "\n".join([*out, ".globl _count", "_count:", f".quad {len(points)}"]) + "\n"


SANDBOX = ('(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (subpath "{tmp}"))(allow file-write-data (literal "/dev/null"))'
           '(deny file-read-data (subpath "/Users"))')


def build(points, tmp):
    Path(tmp, "loops.s").write_text(assembly(points))
    for cpu in (["-mcpu=native"], []):
        try:
            r = subprocess.run(["clang", *cpu, "-O2", "-w", str(HERE / "ask.c"), "loops.s", "-o", "ask"], capture_output=True, text=True, timeout=120, cwd=tmp)
        except OSError:
            raise Refused("This needs Apple's Clang: xcode-select --install.") from None
        if not r.returncode:
            return
    said = re.search(r"error: (.*)\n(.*)", r.stderr)
    raise Refused(f"The assembler said: {said[1]}, in: {said[2].strip()}" if said else r.stderr.strip()[-400:] or "The build failed.")


def once(tmp, core, n, samples, cycles, todo):
    """Samples of the points in todo: [[(cycles of a pass, instructions of a pass, cycles a nanosecond)]], and how busy others kept the cores."""
    try:
        r = subprocess.run(["/usr/bin/sandbox-exec", "-p", SANDBOX.format(tmp=os.path.realpath(tmp)), "./ask", core, str(samples), str(cycles), *map(str, todo)], capture_output=True, text=True, timeout=240, cwd=tmp)
    except subprocess.TimeoutExpired:
        raise Refused("It took over four minutes, so it was stopped. Sweep fewer points.") from None
    got, busy = [[] for _ in range(n)], 0.0
    for line in r.stdout.splitlines():
        p = line.split()
        if p[0] == "busy":
            busy = float(p[1])
        elif p[1] == "signal":
            raise Refused(f"The instructions crashed: {SIGNALS.get(int(p[2]), 'signal ' + p[2])}." if int(p[2]) else "There wasn't enough memory for that size.")
        else:
            passes, cyc, ins, ns = map(int, p[1:])
            got[int(p[0])].append((cyc / passes, ins / passes, cyc / max(1, ns)))
    if r.returncode:
        raise Refused(f"The run ended with code {r.returncode}. {r.stderr.strip()[-200:]}")
    return got, busy


def middle(v, part=0.5):
    v = sorted(v)
    at = (len(v) - 1) * part
    lo = int(at)
    return v[lo] + (v[min(lo + 1, len(v) - 1)] - v[lo]) * (at - lo)


def settle(rounds):
    """(the samples that count, whether they can be believed) of one point's rounds. Other programs only ever add time, so the lowest answer that two rounds
    agree on is the chip's, and rounds that came out higher or all over the place were disturbed."""
    calm = [r for r in rounds if len(r) >= 3 and middle(r, .75) - middle(r, .25) <= max(CLOSE * statistics.median(r), 0.02)]
    low = min((statistics.median(r) for r in calm), default=0)
    agree = [r for r in calm if statistics.median(r) <= low + max(CLOSE * low, 0.02)]
    return ([x for r in agree for x in r], True) if len(agree) >= ROUNDS else ([x for r in rounds for x in r], False)


def shares(point, core, mac):
    """Whether a point uses caches and memory that other programs use too."""
    return point["memory"] and point["size"] > mac["cores"][core]["l1d"]


def judge(q, cores, busy, reference, mac):
    """(reasons not to trust the answer at all, warnings). busy: how busy others kept the cores in the quietest round, for each kind of core."""
    stop, warn = [], []
    for c, one in reference.items():
        if not 0.97 <= one <= 1.08:
            stop.append(f"an add that waits for the one before takes 1 cycle, and here it took {one:.2f} on {CORES[c]} cores")
    all_ = [(c, p) for c in cores for p in cores[c]["points"]]
    loose = [(c, p) for c, p in all_ if not p["steady"]]
    if len(loose) * 2 > len(all_):
        stop.append(f"{len(loose)} of {len(all_)} points gave a different answer each time")
    elif loose:
        warn.append(f"{len(loose)} of {len(all_)} points didn't hold still; they are marked" if q.get("sweep") else f"the time on {CORES[loose[0][0]]} cores didn't hold still")
    shared = max([busy[c] for c in cores if any(shares(p, c, mac) for p in q["points"])], default=0)
    if shared > BUSY_WARN:
        (stop if shared > BUSY_STOP else warn).append(f"other programs kept {shared:.0%} of the cores busy, and sizes beyond L1 use caches and memory they share")
    return stop, warn


def jumps(points):
    """Where the time changes more than its own spread: at most four places, the largest first."""
    out = []
    for a, b in zip(points, points[1:]):
        if a["steady"] and b["steady"] and (b["low"] > a["high"] * 1.25 or b["high"] * 1.25 < a["low"]):
            out.append({"from": a["x"], "to": b["x"], "cycles": [a["cycles"], b["cycles"]]})
    return sorted(out, key=lambda j: -abs(j["cycles"][1] - j["cycles"][0]))[:4]


def ask(code, setup=(), sweep=None, size=None, step=None, copies=None, cores="PE", put=None, anyway=False, patience=45):
    """The answer. Raises Refused when this Mac is too busy to trust one, unless anyway. It measures again what isn't settled for `patience` seconds a kind of core."""
    q, mac = question(code, setup, sweep, size, step, copies, cores, put), here()
    points = [*q["points"], {"body": ["add x4, x4, #1"], "setup": [], "copies": FILL, "size": 16384, "step": 128, "memory": False}]
    out, reference, busy = {}, {}, {}
    with alone(), tempfile.TemporaryDirectory(prefix="ask-") as tmp:
        build(points, tmp)
        for c in q["cores"]:
            far = any(p["size"] > 65536 and p["memory"] for p in points)
            kept, noise, todo, start = [[] for _ in points], [], list(range(len(points))), time.time()       # kept: each point's rounds, and how busy it was in each
            while todo:
                got, used = once(tmp, c, len(points), SAMPLES, CYCLES * (4 if far else 1), todo)
                noise.append(used)
                for i in todo:
                    kept[i].append((got[i], used))
                quiet = [[r for r, u in kept[i] if u <= BUSY_STOP or not shares(p, c, mac)] for i, p in enumerate(points)]
                todo = [i for i in range(len(points)) if not settle([[x[0] for x in r] for r in quiet[i]])[1]]
                if len(noise) >= ROUNDS and (time.time() - start > patience or len(noise) >= MOST_ROUNDS):
                    break
                if todo and used > BUSY_STOP and far:
                    time.sleep(1)                                          # a quieter moment may come
            busy[c] = sorted(noise)[min(1, len(noise) - 1)]
            rows, ghz = [], []
            for i, p in enumerate(points):
                rounds = quiet[i] if len(quiet[i]) >= ROUNDS else [r for r, _ in kept[i]]
                every, good = settle([[x[0] / p["copies"] for x in r] for r in rounds])
                if not every:
                    raise Refused(f"macOS never left the loop on {CORES[c]} cores long enough to time it. Try again when the Mac is quieter.")
                ghz += [x[2] for r in rounds for x in r]
                rows.append({"x": p.get("x"), "cycles": round(statistics.median(every), 3), "low": round(middle(every, .1), 3), "high": round(middle(every, .9), 3), "samples": len(every), "rounds": len(kept[i]),
                             "instructions": round(statistics.median(x[1] for r in rounds for x in r) / p["copies"], 2), "steady": good and len(quiet[i]) >= ROUNDS})
            reference[c] = rows.pop()["cycles"]
            out[c] = {"points": rows, "ghz": round(statistics.median(ghz), 2), "jumps": jumps(rows) if q["sweep"] else []}
    stop, warn = judge(q, out, busy, reference, mac)
    who = busiest() if stop or max(busy.values()) > BUSY_WARN else []
    if stop and not anyway:
        raise Refused("This Mac is too busy to trust an answer: " + "; ".join(stop) + "." + (f" Busiest now: {', '.join(who)}." if who else "") + " Try again when it is quieter, or ask with anyway to see the numbers as they are.")
    return {"chip": mac["name"], "id": mac["id"], "os": mac["os"], "when": datetime.date.today().isoformat(), "kind": "measured", "unit_of": "cycles for one copy of the instructions", "code": q["code"], "setup": q["setup"],
            "sweep": q["sweep"], "copies": sorted({p["copies"] for p in q["points"]}), "size": q["points"][0]["size"] if not q["sweep"] or q["sweep"]["name"] != "size" else None, "step": q["points"][0]["step"] if not q["sweep"] or q["sweep"]["name"] != "step" else None, "cores": out, "busy": round(max(busy.values()), 2), "busiest": who,
            "reference": {c: {"what": "an add that waits for the one before", "expected": 1, "cycles": v} for c, v in reference.items()}, "trusted": not stop, "warnings": stop + warn, "again": again(q)}


EXAMPLES = [
    {"title": "One add after another", "say": "Each add waits for the one before, so this is an add's latency.", "code": "add x4, x4, x5"},
    {"title": "Adds that don't wait", "say": "How many adds start in a cycle.", "code": "add x4, x20, x21"},
    {"title": "Load latency by size", "say": "Each load gives the place of the next, in random order. The steps are the caches.", "code": "ldr x0, [x1, x0]", "size": "16K..64M"},
    {"title": "Pages the address cache holds", "say": "One place in each page. The steps are the two levels of the TLB.", "code": "ldr x0, [x1, x0]", "size": "1M..128M", "step": "16K"},
    {"title": "How far ahead it looks", "say": "Two loads that miss, with no-ops between. While both fit in the window they overlap; the step is its size.",
     "code": "ldr x0, [x1, x0]\n.rept {n}\nnop\n.endr\nldr x4, [x1, x4]\n.rept {n}\nnop\n.endr", "sweep": "n=100..3000:200", "size": "64M", "setup": "eor x4, x0, #0x2000000", "copies": 1, "cores": "P"},
    {"title": "A store read back", "say": "The load waits for the store just before it.", "code": "str x4, [x1]\nldr x4, [x1]"},
]
