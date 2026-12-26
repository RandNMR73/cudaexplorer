"""Runs a whole program and says where its time went, from start to end. See docs/PERF_WHOLE.md."""
from __future__ import annotations

import collections
import contextlib
import hashlib
import json
import os
import platform
import shlex
import stat
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from pathlib import Path

import flame as F

from . import advice as A
from . import copies
from . import memory as M
from . import others
from . import path as P
from . import power
from . import recorder
from . import records as R
from .names import Names

HERE = Path(__file__).resolve().parent
CACHE = Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer")) / "whole"
RECORDED = "recorded"               # the target that adds the kernel's own recording
LIMIT = 300                         # seconds, like the other whole-program backends. A longer run is recorded for a window: see `windowed`
FAULT = 4e-6                        # the most a page fault that needs no disk is believed to take: 1 us to clear 16 KB, 2 to 4 to copy it


class Failed(Exception):
    """The program didn't run, or not to its end."""


# --- running ---

def build():
    """The library and the starter, built once for this version of their source."""
    key = hashlib.sha256((HERE / "watch.c").read_bytes() + (HERE / "memory.h").read_bytes() + (HERE / "python.h").read_bytes() + (HERE / "start.c").read_bytes()).hexdigest()[:16]
    out = CACHE / key
    if not (out / "start").exists():
        out.mkdir(parents=True, exist_ok=True)
        for args in (["-dynamiclib", str(HERE / "watch.c")], [str(HERE / "start.c")]):
            name = "watch.dylib" if args[0] == "-dynamiclib" else "start"
            tmp = out / f".{name}.{os.getpid()}"
            got = subprocess.run(["/usr/bin/clang", "-O2", "-Wno-deprecated-declarations", *args, "-o", str(tmp)], capture_output=True, text=True, timeout=120)
            if got.returncode:
                raise Failed("clang couldn't build the watcher: " + got.stderr.strip()[-400:])
            os.replace(tmp, out / name)
    return out / "start", out / "watch.dylib"


def waited(runnable, user, system):
    """Ready without a core. macOS's count of runnable time has the running in it: 1.501 s for a thread that ran for 1.500 s and stood in line for 0.001 s (Apple M3, macOS 15.8)."""
    return max(0, runnable - user - system)


def counted(file) -> dict:
    c = {k: int(v) for k, v in (x.split() for x in Path(file).read_text().splitlines() if len(x.split()) == 2)}
    if "runnable" in c:
        c["runnable"] = waited(c["runnable"], c.get("cpu_user", 0), c.get("cpu_system", 0))
    return c


SAID = collections.deque(maxlen=3)       # the last lines the program printed, when they pass through here


def run(args, env=None):
    """Start one of our own runs. The program's output goes to stderr with everything else a backend prints. When that is a pipe already, as it is for an agent
    and for the page, its last lines are kept on the way; a terminal or a file is left alone, since a pipe instead could change what the program does."""
    stdin = None if sys.stdin and sys.stdin.isatty() else subprocess.DEVNULL
    piped = stat.S_ISFIFO(os.fstat(2).st_mode)
    proc = subprocess.Popen(list(map(str, args)), env=env, stdin=stdin, **({"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT} if piped else {}))
    reader = threading.Thread(target=pass_on, args=(proc.stdout,), daemon=True)
    if piped:
        SAID.clear()
        reader.start()
    try:
        code = proc.wait(LIMIT)
        if piped:
            reader.join(1)              # a child it left behind can hold the pipe open
        return code
    except subprocess.TimeoutExpired as err:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
        raise Failed(f"The program was still running after {LIMIT} seconds and was stopped. Give it less to do, or record a part of it with --window, such as --window 60:90 for "
                     "30 seconds from the 60th on. It then isn't stopped.") from err
    except BaseException:
        proc.terminate()
        raise


def pass_on(pipe):
    rest = b""
    for some in iter(lambda: pipe.read1(65536), b""):
        with contextlib.suppress(OSError):
            os.write(2, some)
        *lines, rest = (rest + some).split(b"\n")
        SAID.extend(x for x in lines if x.strip())
        rest = rest[-2000:]
    if rest.strip():
        SAID.append(rest)


def last_said() -> str:
    return " / ".join(x[-300:].decode("utf-8", "replace").strip() for x in SAID)[-600:]


def watching(logs) -> dict:
    """The environment of the watched run. Node programs load a file of ours that notes their lines."""
    return dict(os.environ, PERF_WHOLE_DIR=str(logs), NODE_OPTIONS=" ".join([os.environ.get("NODE_OPTIONS", ""), f'--require "{HERE / "watch.cjs"}"']).strip())


def plain(starter, command, tmp, env=None) -> dict:
    """Run it and wait, with nothing added unless `env` says so."""
    meter = power.machine()
    before = meter.read() if meter else None
    code = run([starter, "plain", f"{tmp}/plain", *command], env)
    if not Path(f"{tmp}/plain").exists():
        raise Failed(f"It couldn't be started (code {code}).")
    c = counted(f"{tmp}/plain")
    c["seconds"] = (c["end"] - c["start"]) * R.TICK
    c["around"] = power.parts(before, meter.read()) if meter else []
    if meter:
        meter.close()
    if c["status"]:
        c["said"] = last_said()
    if c["status"] and env is None:              # with --once there is no second try, so what it did is explained all the same
        raise Failed(A.failure(Path(command[0]).name, c["status"], c["said"]) + ("" if c["said"] else " Its own messages are above.") + " Nothing was explained, and nothing had been added to it yet. "
                     f"To see where its time went until then, which starts it once more: `cd {shlex.quote(os.getcwd())} && python3 {shlex.quote(str(HERE.parents[1] / 'explorer.py'))} why --on cpu --once --run {shlex.join(command)}`")
    return c


def trivial(starter, library, tmp) -> tuple:
    """How long a program that does nothing takes here now, from start to end, and how much longer it takes to begin with our library in it."""
    apple, alone, loaded = [], [], []
    Path(f"{tmp}/unused").mkdir()
    env = dict(os.environ, DYLD_INSERT_LIBRARIES=str(library), PERF_WHOLE_DIR=f"{tmp}/unused")
    run([starter, "nothing"], env)                  # the first load of a new library is checked by macOS, which can take a second
    for _ in range(5):
        for args, e, to in ((["/usr/bin/true"], None, apple), ([starter, "nothing"], None, alone), ([starter, "nothing"], env, loaded)):
            run([starter, "plain", f"{tmp}/true", *args], None if e is None else dict(os.environ, PERF_WHOLE_ADD=str(library), PERF_WHOLE_DIR=f"{tmp}/unused"))
            c = counted(f"{tmp}/true")
            to.append((c["end"] - c["start"]) * R.TICK)
    return statistics.median(apple), max(0.0, statistics.median(loaded) - statistics.median(alone))


# --- what a thread did while it ran ---

class Work:
    """Splits the time a thread ran on the path: by what it was doing and by line. From samples, call counts and the kernel's own totals."""

    def __init__(self, run, names):
        self.run, self.names = run, names
        self.parts = []             # (seconds, cause, item, source, process, tid, stack or None, with)
        self.counts = Counter()
        self.unknown = Counter()
        self.looked = {}            # (process, tid): the times of its samples

    def thread(self, p, tid, steps):
        run, names = self.run, self.names[p]
        clock, gaps = run.clocks[p, tid], sorted((s.a, s.b) for s in steps)
        begins, total = [g[0] for g in gaps], sum(b - a for a, b in gaps)

        def inside(a, b):
            """How much of a stretch of time is in the gaps."""
            i, got = max(0, bisect_right(begins, a) - 1), 0.0
            while i < len(gaps) and gaps[i][0] < b:
                got += max(0.0, min(b, gaps[i][1]) - max(a, gaps[i][0]))
                i += 1
            return got

        # on a core, in line for one, or neither
        ran = ready = stopped = interrupted = 0.0
        exact = True
        for a, b in gaps:
            s = run.states.split(tid, a, b) if run.states else None
            if s:
                scale = (b - a) / sum(s.values())
                ran += s.get("Running", 0) * scale
                interrupted += s.get("Interrupted", 0) * scale
                ready += (s.get("Runnable", 0) + s.get("Preempted", 0)) * scale
                stopped += (s.get("Blocked", 0) + s.get("Other", 0)) * scale
            else:
                exact = False
                on = min(b - a, max(0.0, clock.at(b) - clock.at(a)))
                off = (b - a) - on
                line = min(off, self.runnable(p, a, b), max(0.0, self.awake(p, tid, a, b) - on))
                ran, ready, stopped = ran + on, ready + line, stopped + off - line
        how = "measured" if exact else "sampled"
        if ready:
            self.parts.append((ready, "system", "ready, but no core was free", how, p, tid, self.usual(p, tid, inside), None))
        if interrupted:
            self.parts.append((interrupted, "system", "interrupts", how, p, tid, None, None))
        exact_faults = run.states.faults.get(tid) if run.states else None
        kinds = Counter()
        for a, b, name, _ in exact_faults or ():
            kinds[name] += inside(a, b)
        for name in [A.OURS, *sorted(A.FROM_DISK)]:             # these stop the thread; ours also works in the kernel
            t = min(stopped, kinds[name])
            if t > 0:
                kinds[name] -= t
                stopped -= t
                self.parts.append((t, "overhead", A.OURS, "measured", p, tid, None, None) if name == A.OURS else
                                  (t, "storage", "a page read from the disk", "measured", p, tid, self.usual(p, tid, inside), None))
        if stopped > 0:
            self.stopped(p, tid, stopped, inside)

        # kernel or the program's own code: only the samples can tell
        rows, user, kernel = p.samples.get(tid, []), defaultdict(float), defaultdict(float)
        u = k = 0.0
        for x, y in zip(rows, rows[1:]):
            w = inside(x.t, y.t)
            if w <= 0:
                continue
            all_gap = y.t - x.t
            du, dk = max(0.0, y.user - x.user) * min(1, w / all_gap), max(0.0, y.system - x.system) * min(1, w / all_gap)
            u, k = u + du, k + dk
            user[y.stack] += du
            kernel[y.stack] += dk
        if u + k <= 0:
            if ran:
                self.parts.append((ran, None, "it ran, but too briefly to be looked at", how, p, tid, None, None))
            return
        in_kernel, in_user = ran * k / (u + k), ran * u / (u + k)

        # the kernel: named small calls first, then faults, then what the samples saw
        calls, spent = defaultdict(float), 0.0
        for m in p.many.get(tid, ()):
            name = p.kinds[m.kind]
            if name in ("malloc", "free"):
                continue
            w = inside(m.t0, m.t1) / (m.t1 - m.t0) if m.t1 > m.t0 else 1.0
            if w > 0:
                calls[name, m.stack] += m.spent * min(w, 1)
                spent += m.spent * min(w, 1)
                self.counts[f"system call: {name}"] += m.n
        scale = min(1.0, ran / spent) if spent else 1.0
        for (name, stack), t in calls.items():
            self.parts.append((t * scale, "system", f"system call: {name}", "measured", p, tid, stack, None))
        spent *= scale
        rest = max(0.0, in_kernel - spent)
        in_user = max(0.0, ran - spent - rest)
        outside = {s: t for s, t in kernel.items() if not self.in_call(p, s)}
        faults = 0 if exact_faults else self.faults(p, gaps)
        share = min(1.0, sum(outside.values()) / k) if k else 0
        whole = sum(outside.values())
        if exact_faults:
            kinds = Counter({n if n == A.OURS else f"page faults: {A.FAULTS.get(n, n.lower())}": t for n, t in kinds.items() if t > 0 and n not in A.FROM_DISK})
        elif whole:
            kinds["page faults"] = min(rest * share, faults * FAULT)
            ours = min(1.0, p.bytes / R.PAGE / max(1, p.tasks[-1][1] - p.tasks[0][1])) if p.tasks else 0
            kinds[A.OURS] = kinds["page faults"] * ours
            kinds["page faults"] -= kinds[A.OURS]
        fault_time = min(rest, sum(kinds.values()))
        for name, t in kinds.items():
            t *= fault_time / sum(kinds.values()) if fault_time else 0
            if name == A.OURS:
                self.parts.append((t, "overhead", A.OURS, "measured" if exact_faults else "sampled", p, tid, None, None))
                continue
            for s, w in outside.items() if whole else [(None, 1)]:
                self.parts.append((t * w / (whole or 1), "system", name, "measured" if exact_faults else "sampled", p, tid, s, None))
        if rest - fault_time > 0:
            inner = {s: t for s, t in kernel.items() if self.in_call(p, s)} or kernel
            whole = sum(inner.values()) or 1
            for s, t in inner.items():
                self.parts.append(((rest - fault_time) * t / whole, "system", "other work in the kernel", "sampled", p, tid, s, None))

        whole = sum(user.values())
        for s, t in user.items() if whole else ():                       # every sample can have been in the kernel
            cause, item = self.kind(p, s)
            self.parts.append((in_user * t / whole, cause, item, "sampled", p, tid, s, None))
        if not whole and in_user:
            self.parts.append((in_user, None, "it ran, but too briefly to be looked at", how, p, tid, None, None))
        assert abs(sum(b - a for a, b in gaps) - total) < 1e-6

    def usual(self, p, tid, inside):
        """The stack most often seen, for time that no single sample stands for."""
        c = Counter()
        rows = p.samples.get(tid, [])
        for x, y in zip(rows, rows[1:]):
            if inside(x.t, y.t) > 0:
                c[y.stack] += 1
        return c.most_common(1)[0][0] if c else None

    def awake(self, p, tid, a, b):
        """Seconds between two times in which the thread was running or ready, by the state each look saw. The kernel counts the time in line for the whole process only: without this, a thread
        that sleeps is given what another one waited."""
        rows = p.samples.get(tid) or ()
        times = self.looked.get((p, tid))
        if times is None:
            times = self.looked[p, tid] = [s.t for s in rows]
        i, got, at = bisect_right(times, a), 0.0, a
        now = rows[max(0, i - 1)].state if rows else R.RUNNING
        while at < b:
            to = min(b, rows[i].t) if i < len(rows) else b
            got += (to - at) * (now == R.RUNNING)       # on a core or in line for one
            if i < len(rows):
                now = rows[i].state
            i, at = i + 1, to
        return got

    def runnable(self, p, a, b):
        """Seconds the process's threads together stood ready without a core, between two times."""
        rows = p.tasks
        if len(rows) < 2:
            return 0.0
        i, j = bisect_right(rows, (a, 1 << 62)) - 1, bisect_left(rows, (b,))
        lo, hi = rows[max(0, i)], rows[min(len(rows) - 1, j)]
        return max(0, waited(hi[7], hi[8], hi[9]) - waited(lo[7], lo[8], lo[9])) * R.TICK

    def faults(self, p, gaps):
        rows = p.tasks
        got = 0.0
        for x, y in zip(rows, rows[1:]):
            for a, b in gaps[max(0, bisect_right(gaps, (x[0],)) - 1):]:
                if a >= y[0]:
                    break
                w = min(b, y[0]) - max(a, x[0])
                if w > 0:
                    got += (y[1] - x[1]) * w / (y[0] - x[0])
        return got

    def stopped(self, p, tid, seconds, inside):
        """It wasn't on a core, wasn't in line and wasn't in a call we time. The samples may show the call; a page from the disk shows as page-ins."""
        seen = Counter()
        for s in p.samples.get(tid, []):
            if s.state != R.RUNNING and inside(s.t, s.t + 1e-6) > 0:
                seen[s.stack] += 1
        s = seen.most_common(1)[0][0] if seen else None
        names, st = self.names[p], p.stacks.get(s)
        self.unknown[names.leaf(st)[1] if st else ""] += seconds
        self.parts.append((seconds, None, "stopped, and nothing says for what", "sampled", p, tid, s, None))

    def in_call(self, p, stack):
        st = p.stacks.get(stack)
        return bool(st and self.names[p].leaf(st)[0].endswith("/libsystem_kernel.dylib"))

    def kind(self, p, stack):
        """(cause, item) of a sample in the program's own code."""
        st = p.stacks.get(stack)
        if not st:
            return None, "it ran, but its place wasn't kept"
        n = self.names[p]
        image, leaf = n.leaf(st)
        base = os.path.basename(image)
        near = [os.path.basename(n.image(pc)[1]) for pc in st[0][:4]]
        functions = n.functions(st)
        if "watch.dylib" in near[:2] or base == "watch.dylib":
            return "overhead", "this profiler"
        if any(x == "libsystem_malloc.dylib" for x in near[:3]):
            return "overhead", "memory allocation"
        if any(f in GC or f.startswith(("runtime.gc", "v8::internal::Heap::CollectGarbage", "v8::internal::MarkCompact")) for f in functions):
            return "overhead", "garbage collection"
        if next((b for b in near if not b.startswith("libsystem_")), "") == "dyld" or any(f in ("dlopen", "dlopen_from") for f in functions):
            return "launch", "loading libraries"
        python = any("ython" in os.path.basename(i[1]) for i in n.images)
        if python:
            if st[1] and any(n.codes.get(c, ("",))[0].startswith("<frozen importlib") for c, _ in st[1]):
                return "overhead", "importing modules"
            if not st[1]:
                return "launch", "the interpreter's own start and end"
            if "ython" in base:
                return "overhead", "running Python code in the interpreter"
        if base == "node" and image:
            return "overhead", "the JavaScript engine"
        return "compute", "the program's own code"


GC = {"gc_collect_main", "gc_collect", "_PyGC_Collect", "PyGC_Collect", "gc_collect_region", "collect", "gc_collect_young", "gc_collect_increment"}


# --- the answer ---

def seconds(t) -> str:
    return f"{t:.2f} s" if t >= 1 else f"{t * 1e3:.3g} ms" if t >= 1e-3 else f"{t * 1e6:.3g} us"


def chip() -> str:
    got = subprocess.run(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=10).stdout.strip()
    return got or platform.machine()


def why(request) -> dict:
    command = list(request.command)
    load = os.getloadavg()[0]
    starter, library = build()
    once = bool(request.options.get("once"))
    if once and request.target == RECORDED:
        raise Failed("--once can't be used with --target recorded: a recording that fails can cost the program its run. Leave one of them out. Nothing was run.")
    if request.threads or request.inputs:
        raise Failed("A program run by command takes its own arguments: put them in the command.")
    if request.options.get("window"):
        if request.target == RECORDED:
            raise Failed("A window and --target recorded don't go together yet: the kernel's recording takes the whole run. Nothing was run.")
        return windowed(request, command, starter, library, load)
    with tempfile.TemporaryDirectory(prefix="perf-whole-") as tmp:
        logs = Path(tmp) / "logs"
        logs.mkdir()
        if once:
            cost, added = trivial(starter, library, tmp)
            base = plain(starter, command, tmp, dict(watching(logs), PERF_WHOLE_ADD=str(library)))
            return answer(request, command, base, cost, added, load, logs, base["start"] * R.TICK, base["pid"], None, "--once leaves it out", 1)
        print(f"This runs your program twice{', or three times if the recording fails' if request.target == RECORDED else ''}. If it sends, writes, deletes or charges "
              "for anything, stop it now and use --once.", file=sys.stderr, flush=True)
        base = plain(starter, command, tmp)
        cost, added = trivial(starter, library, tmp)
        with_faults = base["minor_faults"] < 60_000        # each is a row to read
        states, why_not = recorder.record(starter, library, command, logs, Path(tmp), LIMIT, with_faults, watching(logs)) if request.target == RECORDED else (None, "ask for it with --target recorded")
        runs = 2
        if states is None and not any(p.ended for p in R.folder(logs)):
            runs += any(logs.glob("*"))
            for f in logs.glob("*"):
                f.unlink()
            env = watching(logs)
            code = run([starter, "watched", f"{tmp}/watched", library, *command], env)
            if code:
                raise Failed(f"The program worked alone, but ended with code {code} while it was watched. It may refuse a library being loaded into it, or not take being run twice."
                             + (f" The last it said: {last_said()}" if last_said() else ""))
        said = [x.split() for x in Path(f"{tmp}/watched").read_text().splitlines()]
        begun = next((int(x[1]) * R.TICK for x in said if x[0] == "exec"), None)
        pid = next((int(x[1]) for x in said if x[0] == "pid"), None)
        return answer(request, command, base, cost, added, load, logs, begun, pid, states, why_not, runs)


def windowed(request, command, starter, library, load) -> dict:
    """Seconds A to B of a long run. The program starts once, is left alone until A and after B, and still runs when this returns: `request.options["running"]` is then its starter."""
    a, b = request.options["window"]
    with tempfile.TemporaryDirectory(prefix="perf-whole-") as tmp:
        logs = Path(tmp) / "logs"
        logs.mkdir()
        cost, added = trivial(starter, library, tmp)
        stdin = None if sys.stdin and sys.stdin.isatty() else subprocess.DEVNULL
        proc = subprocess.Popen([str(starter), "plain", f"{tmp}/plain", *command], env=dict(watching(logs), PERF_WHOLE_ADD=str(library), PERF_WHOLE_SECONDS=f"{a} {b}"), stdin=stdin)
        try:
            begun = Path(f"{tmp}/plain.begun")
            while not begun.exists() and proc.poll() is None:
                time.sleep(0.02)
            if not begun.exists():
                raise Failed(f"It couldn't be started (code {proc.returncode}).")
            c = counted(begun)
            t0 = c["start"] * R.TICK
            print(f"Recording from {a:g} to {b:g} seconds after the start. The program runs once and is left alone otherwise.", file=sys.stderr, flush=True)
            while proc.poll() is None and time.clock_gettime(time.CLOCK_UPTIME_RAW) < t0 + b + 0.3:
                time.sleep(0.1)
            if proc.poll() is None:                         # each process writes its last word when the window ends; a busy Mac can be late with it
                for _ in range(100):
                    if all(p.ended for p in R.folder(logs)):
                        break
                    time.sleep(0.1)
            processes = R.folder(logs)
            done = counted(f"{tmp}/plain") if proc.poll() is not None and Path(f"{tmp}/plain").exists() else None
            if done and (done["end"] - done["start"]) * R.TICK < a:
                raise Failed(f"The program ended after {(done['end'] - done['start']) * R.TICK:.1f} s, before the window began. Nothing was recorded. Choose an earlier window, or run it without one.")
            root = [p for p in processes if p.pid == c["pid"]]
            if not root:
                raise Failed("macOS doesn't let anything look inside this program: Apple's own programs and hardened ones refuse the library, and so does everything they start. "
                             "For a script run by /bin/sh or /usr/bin/python3, name another shell or Python, such as one from Homebrew.")
            processes = root + [p for p in processes if p.pid != c["pid"]]
            others.node(processes, logs)
            base = {"pid": c["pid"], "status": done["status"] if done else 0, **counted_between(root)}
            rec = inside(request, command, base, cost, 0.0, load, processes, t0 + a, None, "a window leaves it out", 1, (a, b, t0 + b))
        except BaseException:
            if proc.poll() is None:
                proc.terminate()                            # the starter passes it on
            raise
        request.options["running"] = proc
        return rec


def counted_between(root) -> dict:
    """The kernel's counts for the window, in the shape `plain` gives for a whole run."""
    x, y = root[0].tasks[0], root[-1].tasks[-1]
    d = [q - p if q >= p else q for p, q in zip(x, y)]                      # a program that becomes another one keeps most counts, and begins the rest again
    return {"seconds": y[0] - x[0], "minor_faults": d[1], "major_faults": d[2], "chosen_switches": d[6], "forced_switches": None, "runnable": waited(d[7], d[8], d[9]), "cpu_user": d[8], "cpu_system": d[9],
            "p_user": d[11], "p_system": 0, "cycles": d[12], "p_cycles": d[13], "energy_nj": d[16], "p_energy_nj": d[17], "interrupt_wakeups": None, "around": []}


def answer(request, command, base, cost, added, load, logs, begun, pid, states, why_not, runs) -> dict:
    processes = R.folder(logs)
    for p in processes:                         # the pages our own record touches are not the program's
        if states and p.pid == states.pid and p.log:
            for tid, rows in states.faults.items():
                states.faults[tid] = [(a, b, A.OURS if p.log <= at < p.log + R.LOG_SIZE else name, at) for a, b, name, at in rows]
    processes = [p for p in processes if p.loaded >= (begun or 0)]
    if not processes or processes[0].pid != pid:
        return with_failure(outside(request, command, base, load, runs), command, base)
    others.node(processes, logs)
    return with_failure(inside(request, command, base, cost, added, load, processes, begun, states, why_not, runs), command, base)


def own_start(steps, run_, added):
    """Take what loading our library adds out of each start of a watched program, and call it by its name."""
    out = []
    for s in steps:
        mine = min(added, s.b - s.a) if s.item == "starting a process" and s.source == "measured" and s.b in (s.process.loaded,) else 0
        if mine > 0:
            out.append(P.Step(s.a, s.b - mine, s.process, s.tid, s.cause, s.item, s.call, s.other, s.source))
            out.append(P.Step(s.b - mine, s.b, s.process, s.tid, "overhead", "this profiler", None, None, "recorded"))
        else:
            out.append(s)
    for i, s in enumerate(out):                     # and what the library does before it lets the program go on
        p = s.process
        if s.running and s.a == p.loaded and p.ready and s.a < p.ready < s.b:
            out[i:i + 1] = [P.Step(s.a, p.ready, p, s.tid, "overhead", "this profiler"), P.Step(p.ready, s.b, p, s.tid, None, "", running=True)]
    cut = []
    for s in out:                                   # and what our file does in a Node program
        for a, b in s.process.ours:
            a, b = max(a, s.a), min(b, s.b)
            if a < b and s.item != "this profiler":
                if s.a < a:
                    cut.append(piece(s, s.a, a))
                cut.append(P.Step(a, b, s.process, s.tid, "overhead", "this profiler"))
                s = piece(s, b, s.b)
        if s.a < s.b:
            cut.append(s)
    return cut


def piece(s, a, b):
    return P.Step(a, b, s.process, s.tid, s.cause, s.item, s.call, s.other, s.source, s.running)


def subject(request, command):
    file = None
    for x in [*command[1:], command[0]]:                # the script when there is one, otherwise the program
        if Path(x).is_file():
            file = Path(x).resolve()
            break
    file = file or (Path(request.path) if request.path else None)
    digest = hashlib.sha256(file.read_bytes()).hexdigest()[:16] if file else ""
    return {"file": str(file or command[0]), "function": "", "digest": digest}


def failed(base) -> list:
    return [f"The program ended with an error, code {base['status']}. This explains what it did until then."] if base["status"] else []


def with_failure(rec, command, base) -> dict:
    """The record of a program that ended with an error says so before anything else."""
    if base["status"]:
        said = base.get("said", "")
        rec["failed"] = {"code": base["status"], "said": said}
        rec["answer"] = f"{A.failure(Path(command[0]).name, base['status'], said)} Until then: {rec['answer']}"
    return rec


def outside(request, command, base, load, runs) -> dict:
    """A program that refuses the library: only the kernel's totals for the whole process."""
    wall, cpu, line = base["seconds"], (base["cpu_user"] + base["cpu_system"]) * R.TICK, base["runnable"] * R.TICK
    ran, line = min(1.0, cpu / wall), min(line / wall, max(0.0, 1 - cpu / wall))
    user = ran * base["cpu_user"] / max(1, base["cpu_user"] + base["cpu_system"])
    causes = [("compute", user, "code that ran outside the kernel; what it did can't be seen"), ("system", ran - user + line, f"{seconds((ran - user) * wall)} in the kernel and "
              f"{seconds(line * wall)} ready without a core")]
    name = Path(command[0]).name
    return {"format": 1, "backend": "cpu", "target": {"name": f"{chip()} (macOS {platform.mac_ver()[0]})", "detail": "run as it is", "load": [round(load, 1), round(os.getloadavg()[0], 1)], "cores": os.cpu_count()}, "subject": subject(request, command),
            "workload": {"inputs": {"command": " ".join(command)}, "generated": False},
            "metric": {"name": "wall time", "unit": "s", "value": wall, "low": wall, "high": wall, "samples": 1, "source": "measured"}, "limit": None,
            "causes": [{"id": i, "share": s, "source": "measured", "evidence": e} for i, s, e in causes if s > 0], "unexplained": max(0.0, 1 - ran - line),
            "units": [], "moves": [], "spans": [], "lines": [], "advice": [], "operations": [], "overheads": A.unseen_all(base), **A.energy(base, False, None),
            "caveats": ["macOS doesn't let anything look inside this program: Apple's own programs and hardened ones refuse the library, and so does everything they start. "
                        "For a script run by /bin/sh or /usr/bin/python3, name another shell or Python, such as one from Homebrew.",
                        "It ran once, as --once asks." if runs == 1 else "It ran twice.", *failed(base), f"The Mac's load was {load:.0f} when it began."],
            "answer": f"{name} ran for {seconds(wall)} and was on a core for {ran:.0%} of it, but macOS lets nobody see what it waited for."}


def inside(request, command, base, trivially, added, load, processes, begun, states, why_not, runs, window=None) -> dict:
    once = runs == 1
    names = {p: Names(p) for p in processes}
    for p in processes:
        for stack in p.stacks.values():
            names[p].add(stack)
    Names.resolve(list(names.values()))
    for p in processes:
        others.go(p, names[p])
    run_ = P.Run(processes, begun, states, trivially, names, window[2] if window else None)
    steps = own_start(run_.walk(), run_, added)
    wall = run_.end - run_.start
    work = Work(run_, names)
    gaps = defaultdict(list)
    for s in steps:
        if s.running:
            gaps[s.process, s.tid].append(s)
    for (p, tid), some in gaps.items():
        work.thread(p, tid, some)
    parts = [(s.b - s.a, s.cause, s.item, s.source, s.process, s.tid, s.call.stack if s.call else None, s.other) for s in steps if not s.running] + work.parts
    missing = wall - sum(x[0] for x in parts)
    at = functools_line(names)

    by_cause, by_item, by_line, sources = defaultdict(float), defaultdict(float), defaultdict(Counter), defaultdict(Counter)
    item_line, item_source, item_function, inside_of = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    for t, cause, item, source, p, tid, stack, other in parts:
        by_cause[cause] += t
        by_item[cause, item] += t
        item_source[cause, item][source] += t
        if cause:
            sources[cause][source] += t
        line = at(p, stack)
        if line:
            by_line[line[:2]][cause or "unexplained"] += t
            item_line[cause, item][line[:2]] += t
            name = (line[2] or "").split("(")[0]                # C++ gives the kinds of the arguments too
            item_function[cause, item][line[0], name] += t
            inside_of[line[:2]][name] += t

    causes = []
    for cause, t in sorted(by_cause.items(), key=lambda x: -x[1]):
        if cause is None or t <= 0:
            continue
        items = sorted(((v, i) for (c, i), v in by_item.items() if c == cause), reverse=True)
        named = []
        for v, i in items[:12]:
            top = item_line[cause, i].most_common(1)
            named.append({"name": i, "share": min(1.0, v / wall), "source": weakest(item_source[cause, i]), "file": top[0][0][0] if top else None, "line": top[0][0][1] if top else None})
        said = "; ".join(f"{i} {seconds(v)}" for v, i in items[:4] if v >= wall * 0.002 or i == items[0][1])
        causes.append({"id": cause, "share": t / wall, "source": weakest(sources[cause]), "evidence": f"{said}{'; and more' if len(items) > 4 else ''}", "parts": named})
    explained = sum(c["share"] for c in causes)
    if explained > 1:                               # rounding
        for c in causes:
            c["share"] /= explained
        explained = 1.0
    unexplained = 1 - explained if 1 - explained > 1e-9 else 0.0            # less is only rounding
    operations = A.operations(run_, names, at, steps, wall)
    flame, memory = drawn(run_, names, parts, by_item, wall)
    copied = copies.by_line(run_, at)
    lines = [{"file": f, "line": n, "share": min(1.0, sum(c.values()) / wall), "source": "sampled" if set(c) & {"compute", "overhead", "unexplained"} else "measured",
              "causes": [{"id": i, "share": min(1.0, v / sum(c.values()))} for i, v in c.most_common(4) if i in A.CAUSES], **({"function": name} if (name := inside_of[f, n].most_common(1)[0][0]) else {})}
             for (f, n), c in sorted(by_line.items(), key=lambda x: -sum(x[1].values()))[:20] if sum(c.values()) > 0]
    overheads = A.overheads(run_, work, steps, by_item, item_line, base, wall, states is not None, once)
    overheads.append(copies.overhead(copied, A.row))
    units, called = A.units(run_)
    spans = A.spans(steps, called, wall, begun)
    ranked = sorted(((v, c, i) for (c, i), v in by_item.items() if c), reverse=True)
    import attempts                     # late: it loads the whole command
    crowded = attempts.crowded({"units": units, "target": {"cores": os.cpu_count()}})
    top = A.largest(ranked, item_line, wall, crowded)
    answer = A.sentence(*top, ranked, wall, unexplained, by_cause)
    seen = [p for p in processes]
    often = "twice" if runs == 2 else "three times, because a recording failed"
    caveats = [f"Only a window was recorded: from {window[0]:g} to {window[0] + wall:.4g} seconds after the start. The program was left alone before and after. What it does at other times isn't in here, "
               "and neither is the memory it held." if window else
               f"It ran once, watched, as --once asks: {seconds(wall)}. How long it takes with nothing added isn't known; it can be shorter." if once else
               f"It ran {often}: with nothing added ({seconds(base['seconds'])}, the cost above) and watched ({seconds(wall)}), which gives the shares.",
               f"The Mac's load was {load:.0f} on {os.cpu_count()} cores when it began. Other programs' work shows here as waiting for a core, and as slower code."]
    caveats += failed(base)
    if not once and wall > 1.25 * base["seconds"]:
        caveats.append(f"Watching made it {wall / base['seconds']:.1f} times as long. That time is where it switches, waits or calls most often, so the shares of those are too "
                       "large. Compare them with each other, not with the cost.")
    if states is None:
        caveats.append(f"The kernel's own list of what each thread did wasn't recorded ({why_not}), so waiting for a core is worked out from totals and samples.")
    if window:
        overheads = [{**o, "name": "context switches", "why": "chosen and forced ones together"} if o["name"].startswith("context switches it chose") else o for o in overheads if not o["name"].startswith("context switches forced")]
        if any(s.call is not None and s.call.open for s in steps):
            caveats.append("Some waits began before the window or went on after it. What they waited for is known from samples only, and the path there goes to the thread that computed most meanwhile.")
        if any("node" == os.path.basename(p.program) for p in seen):
            caveats.append("Lines of JavaScript aren't known for a window.")
    if run_.dead_end:
        caveats.append("Part of the work was handed to threads that macOS keeps for a program. Who handed it over isn't seen, so the path there is a guess at the main thread.")
    name, t = work.unknown.most_common(1)[0] if work.unknown else ("", 0)
    if name and t > 0.03 * wall:
        caveats.append(f"{t / wall:.0%} of the time a thread was stopped, most often seen in {name}, which this tool doesn't time: that part is under unexplained.")
    if sum(p.dropped for p in seen):
        caveats.append("The record was full before the end: the last part is missing.")
    if abs(missing) > 0.01 * wall:
        caveats.append(f"{seconds(abs(missing))} of the path is {'missing from' if missing > 0 else 'counted twice in'} the parts below. That is a fault in the tool.")
    return {"format": 1, "backend": "cpu",
            "target": {"name": f"{chip()} (macOS {platform.mac_ver()[0]})", "detail": "run as it is, with a library that times its calls", "load": [round(load, 1), round(os.getloadavg()[0], 1)], "cores": os.cpu_count()},
            "subject": subject(request, command), "workload": {"inputs": {"command": " ".join(command), **({"window": f"{window[0]:g} to {window[1]:g} s"} if window else {})}, "generated": False},
            "metric": {"name": "length of the window, while watched" if window else "wall time while watched" if once else "wall time", "unit": "s", "value": base["seconds"], "low": base["seconds"], "high": base["seconds"], "samples": 1,
                       "source": "measured"}, "limit": None, "causes": causes, "unexplained": unexplained, "units": units, "moves": [], "spans": spans,
            "timeline": {"aligned": True, "complete": False, "path": True}, **power.of(base, once, run_, work, at, base["around"], bool(window)), "operations": operations, "overheads": overheads,
            "lines": lines, "advice": A.advise(ranked, item_line, wall, item_function, crowded) + copies.advise(copied, item_line, wall), "caveats": caveats, "answer": answer,
            **({"memory": memory} if memory else {}), "flame": flame}


def drawn(run, names, parts, by_item, wall) -> tuple:
    """(flame, the record's memory): where the time went, and the memory, by the calls that led there."""
    maker, paths = F.Maker(), {}

    def path(p, stack):
        if (p, stack) not in paths:
            paths[p, stack] = M.frames_of(names[p], p.stacks[stack], plumbing=False)
        return paths[p, stack]
    time, on = defaultdict(lambda: [0.0, 0.0]), defaultdict(lambda: [0.0, 0.0])
    for t, cause, item, _, p, _, stack, _ in parts:
        if t > 0:
            rows = path(p, stack) if stack in p.stacks else []
            time[maker.stack([*rows, *([(item, "", 0, "part")] if cause != "compute" or not rows else [])])][0] += t
    missing = wall - sum(v for v, _ in time.values())
    if missing > 0.001 * wall:
        time[maker.stack([("unexplained", "", 0, "part")])][0] += missing
    for p in run.all:
        for rows in p.samples.values():
            for x, y in zip(rows, rows[1:]):
                used = max(0.0, y.user - x.user) + max(0.0, y.system - x.system)
                if used and x.stack in p.stacks:
                    on[maker.stack(path(p, x.stack))][0] += used
    memory = M.explain(run.all, names, maker, run.start)
    copied = defaultdict(lambda: [0.0, 0.0])
    for p in run.all:
        for rows in p.copies.values():
            for m in rows:
                if m.stack in p.stacks:
                    copied[maker.stack(path(p, m.stack))][0] += m.bytes
    maker.width("time", "Time, start to end", "s", "sampled", time, "The path from the program's start to its end, waiting included. It adds up to the wall time while watched.", total=wall)
    maker.width("busy", "Processor time, all threads", "s", "sampled", on, "Time on a core, over every thread: more than the wall time when several ran at once.")
    if copied:
        maker.width("copied", "Copied from memory to memory", "B", "measured", copied, "Every copy of 4 KB or more by memcpy and memmove, whether or not it was meant.")
    return maker.done(), memory


def functools_line(names):
    kept = {}

    def at(p, stack):
        if stack is None or stack not in p.stacks:
            return None
        k = p, stack
        if k not in kept:
            kept[k] = names[p].line(p.stacks[stack])
        return kept[k]
    return at


def weakest(c) -> str:
    """The kind of number a cause's share is, where it rests on more than one: the least sure one that makes up a tenth of it."""
    total = sum(c.values())
    for kind in ("modelled", "recorded", "sampled", "measured"):
        if c[kind] >= 0.1 * total and c[kind]:
            return kind
    return "sampled"
