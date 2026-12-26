"""A program that is running already: watched from outside for some seconds, then left as it was.

macOS lets only a few of its own tools stop another process and read its calls. /usr/bin/sample is one: it reads any program of the same user, Apple's too, without admin rights.
It says where every thread was, so many times a second, but not when, nor who woke whom. So this says what the busiest thread did, not what held the program up; for that, start the
program from here with a window. The kernel's counts (processor time, time ready without a core, instructions) are exact.

What it takes elsewhere, and what isn't built: docs/PERF_ALWAYS.md."""
from __future__ import annotations

import ctypes
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

import flame as F

from . import advice as A
from . import explain as E
from . import path as P

EVERY = 10                          # ms between looks. sample's own limit is 1; the program stands still during each
NODE = re.compile(r"^([\s+!:|]*)(\d+) (.*)$")
NAMED = re.compile(r"^(.*?)  \(in (.*?)\)(.*)$")
AT = re.compile(r"\]\s+(.+):(\d+)$")
IMAGE = re.compile(r"^\s*0x[0-9a-f]+ .*?<[0-9A-Fa-f-]+>\s+(/.*)$")
SYSTEM = ("/usr/lib/", "/System/", "/usr/libexec/", "/bin/", "/sbin/", "/usr/bin/", "/usr/sbin/")
EVAL = "_PyEval_EvalFrameDefault"


class Usage(ctypes.Structure):      # rusage_info_v6, as in <sys/resource.h>
    _fields_ = [("uuid", ctypes.c_uint8 * 16), ("v", ctypes.c_uint64 * 56)]


FIELDS = {"user": 0, "system": 1, "began": 8, "instructions": 29, "cycles": 30, "ready": 34}         # places in v


def usage(pid) -> dict | None:
    """The kernel's counts for one process of this user, times in seconds."""
    u = Usage()
    if ctypes.CDLL(None, use_errno=True).proc_pid_rusage(pid, 6, ctypes.byref(u)):
        return None
    tick = 125 / 3 * 1e-9
    out = {k: u.v[i] * tick if k in ("user", "system", "ready") else u.v[i] for k, i in FIELDS.items()}
    out["ready"] = max(0.0, out["ready"] - out["user"] - out["system"])         # the kernel's count has the running in it
    return out


def parse(text) -> tuple:
    """([(thread, [(self count, path)])], {name of a library: its path}). A path is (function, library, file, line), the outermost first."""
    threads, images, stack, part = [], {}, [], None
    for line in text.splitlines():
        if line.startswith("Call graph:"):
            part = "tree"
        elif line.startswith("Binary Images:"):
            part = "images"
        elif part == "tree" and (not line.strip() or line.startswith("Total number")):
            part = None
        elif part == "images":
            m = IMAGE.match(line)
            if m:
                images[os.path.basename(m[1])] = m[1]
        elif part == "tree":
            m = NODE.match(line)
            if not m:
                continue
            deep, n, said = len(m[1]), int(m[2]), m[3]
            while stack and stack[-1][0] >= deep:
                stack.pop()
            if not stack:
                threads.append((" ".join(said.split()), []))
                node = [deep, n, ()]
            else:
                got, at = NAMED.match(said), AT.search(said)
                name, lib = (got[1], got[2]) if got else (said.split("  ")[0], "")
                node = [deep, n, (*stack[-1][2], (name, lib, at[1] if at else "", int(at[2]) if at else 0))]
                stack[-1][1] -= n                           # what is left of a function's count was spent in itself
            threads[-1][1].append(node)
            stack.append(node)
    return [(t, [(n, p) for _, n, p in rows if n > 0 and p]) for t, rows in threads], images


def look(pid, seconds) -> str:
    with tempfile.TemporaryDirectory(prefix="perf-attach-") as tmp:
        file = Path(tmp) / "sample.txt"
        got = subprocess.run(["/usr/bin/sample", str(pid), f"{seconds:g}", str(EVERY), "-mayDie", "-fullPaths", "-file", str(file)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if not file.is_file():
            said = " ".join((got.stderr + got.stdout).split())
            if "privileges" in said:
                raise E.Failed(f"macOS lets only an administrator look into process {pid}: it belongs to another user or is protected. This tool never asks for that. Nothing was changed.")
            if "no longer" in said:
                raise E.Failed(f"There is no process {pid}, or it ended while it was watched.")
            raise E.Failed(f"/usr/bin/sample couldn't read process {pid}: {said[:300]}")
        return file.read_text(encoding="utf-8", errors="replace")


def kind_of(path) -> tuple:
    """(cause, item) for where a thread stood: its innermost function says whether it waited."""
    name, lib = path[-1][0], path[-1][1]
    bare = name.lstrip("_")
    if bare in P.IDLE:
        return None, "idle"
    if lib == "libsystem_kernel.dylib":
        k = P.STOPPED_IN.get(bare)
        if k in P.LOCKS:
            return "sync", P.LOCKS[k]
        if k == "sleep":
            return "waiting", "a timer: sleep"
        if k:
            return "waiting", "another program" if k == "waitpid" else P.OUTSIDE
        return "system", f"in the kernel: {name}"
    return "compute", "the program's own code"


def why(request) -> dict:
    pid, seconds = request.options["attach"]
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise E.Failed("Looking into a running program works on a Mac with an Apple chip only.")
    before, t0 = usage(pid), time.monotonic()
    if before is None:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            raise E.Failed(f"There is no process {pid}.") from None
        except PermissionError:
            pass
        raise E.Failed(f"Process {pid} belongs to another user, and macOS shows it only to an administrator. This tool never asks for that.")
    load = os.getloadavg()[0]
    text = look(pid, seconds)
    after, t1 = usage(pid), time.monotonic()
    if after and after["began"] != before["began"]:
        raise E.Failed(f"Process {pid} ended while it was watched, and its number went to another one. Nothing was saved.")
    return record(request, pid, text, before, after, t1 - t0, load)


def record(request, pid, text, before, after, around, load) -> dict:
    """`around`: seconds between the two readings of the kernel's counts, a little longer than the looking itself."""
    threads, images = parse(text)
    program = next((x.split(":", 1)[1].strip() for x in text.splitlines() if x.startswith("Path:")), "") or str(pid)
    request.options["program"] = program
    looks = max((sum(n for n, _ in rows) for _, rows in threads), default=0)
    if not looks:
        raise E.Failed(f"Process {pid} ended before it could be looked at, or no look got through. Nothing was saved.")
    wall = request.options["attach"][1]
    counts = []
    for _, rows in threads:
        c = Counter()
        for n, p in rows:
            c[kind_of(p)] += n
        counts.append(c)
    working = [sum(n for (cause, _), n in c.items() if cause in ("compute", "system")) for c in counts]
    active, rested = sum(working), max(working) <= 0.02 * looks
    best = 0 if rested else max(range(len(threads)), key=lambda i: working[i])
    rows, c = threads[best][1], counts[best]
    mine = sum(c.values()) or 1
    # a look can't tell a thread on a core from one that is ready and has none. The kernel counts both, for the whole process
    ran = after["user"] + after["system"] - before["user"] - before["system"] if after else None
    ready = after["ready"] - before["ready"] if after else 0.0
    crowd = ready / (ran + ready) if after and ran + ready > 0 else 0.0
    parts = defaultdict(float)
    for (cause, item), n in c.items():
        if cause in ("compute", "system"):
            parts["system", "ready, but no core was free"] += n * crowd
            n *= 1 - crowd
        parts[cause, item] += n
    idle = parts.pop((None, "idle"), 0) / mine
    by = defaultdict(list)
    for (cause, item), n in parts.items():
        if n > 0:
            by[cause].append((n / mine, item))
    causes = []
    for cause, items in sorted(by.items(), key=lambda x: -sum(v for v, _ in x[1])):
        items.sort(reverse=True)
        causes.append({"id": cause, "share": min(1.0, sum(v for v, _ in items)), "source": "sampled", "evidence": "; ".join(f"{i} {v:.0%}" for v, i in items[:4]),
                       "parts": [{"name": i, "share": v, "source": "sampled", "file": None, "line": None} for v, i in items[:12]]})
    lines, inside = defaultdict(Counter), {}
    for n, p in rows:
        at = next((x for x in reversed(p) if x[2].startswith("/") and Path(x[2]).is_file()), None)
        cause = kind_of(p)[0]
        if at and cause:
            lines[at[2], at[3]][cause] += n
            inside[at[2], at[3]] = at[0].split("(")[0]
    listed = [{"file": f, "line": n, "share": min(1.0, sum(x.values()) / mine), "source": "sampled", "function": inside[f, n],
               "causes": [{"id": i, "share": v / sum(x.values())} for i, v in x.most_common(4)]} for (f, n), x in sorted(lines.items(), key=lambda x: -sum(x[1].values()))[:20]]

    def frames(p):
        out = []
        for f, lib, file, n in p:
            where, known = images.get(lib, ""), file.startswith("/")
            out.append((f, file if known else "", n if known else 0, "own" if lib == os.path.basename(program) or known else "system" if where.startswith(SYSTEM) else "library"))
        return out
    maker, busy, spent = F.Maker(), defaultdict(lambda: [0.0, 0.0]), defaultdict(lambda: [0.0, 0.0])
    for i, (_, some) in enumerate(threads):
        for n, p in some:
            cause, item = kind_of(p)
            if i == best:
                s = spent[maker.stack([*frames(p), *([(item, "", 0, "part")] if cause != "compute" else [])])]
                s[0] += n / mine * wall
                s[1] += n * (wall / mine) ** 2
            if cause in ("compute", "system") and ran:
                s = busy[maker.stack(frames(p))]
                s[0] += n / active * ran
                s[1] += n * (ran / active) ** 2
    maker.width("time", "Time of the busiest thread", "s", "sampled", spent, "Where the thread that worked most stood, waiting included.", total=wall)
    maker.width("busy", "Processor time, all threads", "s", "sampled", busy, "The kernel's processor time for the whole program, shared out by where its threads were seen working.")

    base = os.path.basename(program)
    python = any(EVAL in f[0] for _, some in threads for _, p in some for f in p)
    leaf = Counter()
    for n, p in rows:
        if kind_of(p)[0] == "compute":
            leaf[p[-1][0].split("(")[0]] += n
    waited = [x for x in causes if x["id"] in ("waiting", "sync")]
    if not causes:
        said = f"{base} did nothing while it was watched."
    elif rested:
        said = f"{base} rested: no thread of it worked for more than a moment. " + (f"Its main thread waited for {waited[0]['parts'][0]['name']}." if waited else "")
    elif causes[0] in waited:
        said = f"Even the busiest thread of {base} waited {sum(x['share'] for x in waited):.0%} of the time, mostly for {waited[0]['parts'][0]['name']}."
    else:
        f, n = leaf.most_common(1)[0] if leaf else ("", 0)
        said = f"The busiest thread of {base} was at work, or ready for it, {working[best] / mine:.0%} of the time" + (f", most often in {f} ({n / mine:.0%})." if f and not python else ".")
    caveats = [f"It was running already and was watched from outside for {wall:g} seconds: {looks} looks at every thread, about {EVERY} ms apart. It stood still for a moment at each.",
               "This is where the busiest thread was, not what held the program up: from outside nobody sees who waited for whom. For that, start the program from here and record a part of it "
               "with --window.",
               f"The Mac's load was {load:.0f} on {os.cpu_count()} cores when it began. The time ready without a core is the kernel's count for the whole program, taken as the same part of every thread's work."]
    if python:
        caveats.append("It runs Python. From outside only Python's own machinery shows, not your functions: reading those takes an administrator on macOS. Started from here with --window, their lines are shown.")
    if not listed:
        caveats.append("No line numbers were found: the program has no debug information here (-g for clang).")
    if after is None:
        caveats.append("It ended while it was watched, so the kernel's counts for it are missing, and time ready without a core counts as the program's own work.")
    units = [{"id": f"thread {i + 1}", "kind": "thread", "parent": None, "busy": min(1.0, working[i] / looks), "share": working[i] / active if active else 0.0, "causes": [], "source": "sampled"}
             for i in range(len(threads))]
    return {"format": 1, "backend": "cpu", "target": {"name": f"{E.chip()} (macOS {platform.mac_ver()[0]})", "detail": "watched from outside while it ran",
                                                      "load": [round(load, 1), round(os.getloadavg()[0], 1)], "cores": os.cpu_count()},
            "subject": E.subject(request, [program]), "workload": {"inputs": {"process": base, "watched": f"{wall:g} s"}, "generated": False},
            "metric": {"name": "time it was watched", "unit": "s", "value": wall, "low": wall, "high": wall, "samples": 1, "source": "measured"}, "limit": None, "causes": causes,
            "unexplained": idle if idle > 1e-9 else 0.0, "units": units, "moves": [], "spans": [], "lines": listed, "advice": [], "operations": [],
            "overheads": counted(before, after, around), "caveats": caveats, "answer": said, "flame": maker.done()}


def counted(before, after, around) -> list:
    if not after:
        return []
    d = {k: after[k] - before[k] for k in ("user", "system", "ready", "instructions", "cycles")}
    over = f"over {around:.1f} s, every thread"
    return [A.row("processor time outside the kernel", "seen", over, None, d["user"], source="measured"),
            A.row("processor time in the kernel", "seen", over, None, d["system"], source="measured"),
            A.row("waiting for a free core", "seen", over, None, d["ready"], source="measured"),
            A.row("instructions", "seen", f"{d['instructions'] / d['cycles']:.2f} for each clock cycle" if d["cycles"] else "", d["instructions"], source="measured")]
