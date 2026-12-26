"""Records a program from its start for as long as it runs, at a small cost, into the history (store.py).

It runs in the front, as the program itself would: nothing goes on after the program has ended, and `explorer.py status` lists every recording while it lasts. light.c does the looking,
inside the program; this process sleeps and now and then puts a finished window away."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import secrets
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

from whole import advice
from whole import explain as whole

from . import running
from .store import Refused, Store, home, program_of
from .windows import Bad, Symbols, Window, by_place, finished

HERE = Path(__file__).resolve().parent
WINDOW = 60                         # seconds
TICK = 125 / 3                      # ns; explain.py's programs count in these on every Mac with an Apple chip
ADDED = ("user", "system", "instructions", "cycles", "p_instructions", "p_cycles", "p_time", "ready", "wakeups", "energy")


def can() -> str:
    """Why this computer can't record, or nothing."""
    if sys.platform != "darwin" or platform.machine() != "arm64":
        return "The light recorder works on a Mac with an Apple chip. docs/PERF_ALWAYS.md says what Linux would need."
    if not Path("/usr/bin/clang").exists():
        return "It builds a small library with clang: xcode-select --install"
    return ""


def build() -> tuple:
    """(what starts a program, the library), built once for this version of their source."""
    starter, _ = whole.build()
    key = hashlib.sha256((HERE / "light.c").read_bytes() + (HERE.parent / "whole/python.h").read_bytes()).hexdigest()[:16]
    out = home() / "light" / key / "perf-light.dylib"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(f".{os.getpid()}")
        got = subprocess.run(["/usr/bin/clang", "-O2", "-Wno-deprecated-declarations", "-dynamiclib", str(HERE / "light.c"), "-o", str(tmp)], capture_output=True, text=True, timeout=120)
        if got.returncode:
            raise Refused("clang couldn't build the recorder: " + got.stderr.strip()[-400:])
        os.replace(tmp, out)
    return starter, out


# --- which version of the program this is ---

def git(folder, *args, **more) -> str | None:
    try:
        got = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL, **more)
    except OSError:
        return None
    return got.stdout.strip() if got.returncode == 0 else None


def version_of(folder) -> dict:
    """{version, commit, repo}: the commit, with a mark made from the changes when there are uncommitted ones. Empty outside git."""
    root, commit = git(folder, "rev-parse", "--show-toplevel"), git(folder, "rev-parse", "HEAD")
    if not root or not commit:
        return {}
    changed = git(folder, "diff", "HEAD", "--no-ext-diff", "--no-textconv")
    mark = "+" + hashlib.sha256(changed.encode()).hexdigest()[:6] if changed else ""
    return {"version": commit[:12] + mark, "commit": commit, "repo": root, "changed": bool(changed)}


# --- files between the library and us ---

class Box:
    """The folder the library writes to, with the page that says we are still here."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.control = self.folder / "control"
        self.stop = 0
        self.control.write_bytes(bytes(16384))
        self.here()

    def here(self):
        with open(self.control, "r+b") as f:
            f.write(struct.pack("<2Q", self.stop, int(time.time())))

    def end(self):
        self.stop = 1
        self.here()

    def environment(self, library, window=WINDOW, every=None) -> dict:
        return dict(os.environ, PERF_WHOLE_ADD=str(library), PERF_LIGHT_DIR=str(self.folder), PERF_LIGHT_WINDOW=str(window), **({"PERF_LIGHT_MS": str(every)} if every else {}))

    def windows(self, last=False) -> list:
        """The finished ones. last: wait a moment for those that are being closed."""
        until = time.time() + 1.0
        while last and set(self.folder.glob("*.live")) - set(finished(self.folder)) and time.time() < until:         # the file of a program that has ended keeps this name
            time.sleep(0.05)
        out = []
        for f in finished(self.folder):
            try:
                out.append(Window(f))
            except (Bad, OSError):
                f.unlink(missing_ok=True)
        return out


def whole_counts(file) -> dict:
    """What `start plain` wrote, in ns and counts."""
    c = whole.counted(file)
    out = {"wall": round((c["end"] - c["start"]) * TICK), "exit": c["status"]}
    if "instructions" in c:
        out.update({"user": round(c["cpu_user"] * TICK), "system": round(c["cpu_system"] * TICK), "ready": round(c["runnable"] * TICK), "p_time": round((c["p_user"] + c["p_system"]) * TICK),
                    "instructions": c["instructions"], "cycles": c["cycles"], "p_cycles": c["p_cycles"], "energy": c["energy_nj"], "pid": c["pid"]})
    return out


def totals(got, windows) -> dict:
    """The whole run: the first process by the kernel's count at its end, the others by their last window, and all without the recorder's own part."""
    out = {k: got.get(k, 0) for k in ADDED if k in got}
    ours = defaultdict(int)
    last = {}
    for w in windows:
        k = w.pid, w.began
        if k not in last or w.number > last[k].number:
            last[k] = w
    for w in last.values():
        for k in ("user", "instructions", "cycles", "p_cycles"):
            ours[k] += w.ours_last[k]
        if w.pid != got.get("pid"):
            for k in out:
                out[k] += w.last[k]
    for k, v in ours.items():
        if k in out:
            out[k] = max(0, out[k] - v)
    out["ours"] = dict(ours)
    out["work"] = sum(w.work for w in last.values())
    return out


# --- the recording ---

def put_away(store, windows, symbols, about, conditions):
    """Finished windows into the history, then their files away. A window has one name for ever, so doing this twice adds it once."""
    root = about.get("root")
    for w, rows in symbols.paths(windows):
        d = w.spent()
        amounts = {k: d[k] for k in ADDED}
        first = min((x.pid for x in windows), default=0) if root is None else root
        amounts.update(seconds=max(0, w.end - w.start) if w.pid == first else 0, lost=w.lost, looks=w.looks, stopped=round(w.stopped * TICK), ours=w.ours()["user"], ours_instructions=w.ours()["instructions"])
        store.put(about["id"], w.start / 1e9, about["program"], about["version"], about["labels"], amounts, {**about["facts"], **conditions}, rows, by_place(rows), key=f"{about['id']}/{w.path.stem}")
        w.path.unlink(missing_ok=True)


def record(command, version=None, labels=None, window=WINDOW, say=lambda s: print(s, file=sys.stderr, flush=True)) -> tuple:
    """Run it, recorded, until it ends. (its exit code, what was recorded)"""
    why = can()
    if why:
        raise Refused(why)
    if not shutil.which(command[0]):
        raise Refused(f"There is no program {command[0]} here. Check the name, or start it with ./ when it is in this folder.")
    starter, library = build()
    store = Store()
    pick_up(store)
    about = version_of(Path.cwd())
    ident = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
    about = {"id": ident, "program": program_of(command), "version": version or about.get("version", ""), "labels": labels or {},
             "facts": {"command": list(command), "folder": str(Path.cwd()), "cores": os.cpu_count(), **{k: about[k] for k in ("commit", "repo", "changed") if k in about}}}
    box = Box(running.folder() / ident)
    state = box.folder / "state.json"
    me = {"id": ident, "pid": os.getpid(), "began": running.began(os.getpid()), "command": list(command), "folder": str(Path.cwd()), "since": int(time.time()), "program": about["program"], "version": about["version"], "about": about}
    state.with_suffix(".new").write_text(json.dumps(me), encoding="utf-8")
    os.replace(state.with_suffix(".new"), state)
    say(f"Recording {about['program']}{' ' + about['version'] if about['version'] else ''} until it ends. In another terminal, python3 explorer.py status shows it and python3 explorer.py record --stop {ident} ends the recording only.")
    loads, heats, symbols, seen, began = [os.getloadavg()[0]], [advice.heat() or 0], Symbols(), [], time.time()
    proc = subprocess.Popen([str(starter), "plain", str(box.folder / "whole"), *command], env=box.environment(library, window))
    had = {s: signal.signal(s, h) for s, h in ((signal.SIGINT, lambda *_: None), (signal.SIGTERM, lambda *_: proc.poll() is None and proc.terminate()))}       # the program decides what they mean

    def conditions():
        return {"load": [round(min(loads), 1), round(max(loads), 1)], "heat": max(heats)}

    def put(last=False):
        rows = box.windows(last)
        if rows:
            put_away(store, rows, symbols, about, conditions())
            seen.extend(rows)
            for w in rows:
                w.stacks, w.codes, w.images = [], {}, []           # only their counts are needed from now on
            if len(seen) > 512:
                seen[:] = [w for w in seen if w.pid in {x.pid for x in rows} or w.number == 0]
    thinned = time.time()
    try:
        while True:
            try:
                proc.wait(min(15, window / 2))
                break
            except subprocess.TimeoutExpired:
                pass
            loads.append(os.getloadavg()[0])
            heats.append(advice.heat() or 0)
            loads[1:-60], heats[1:-60] = [], []
            if (box.folder / "stopped").exists() and not box.stop:
                box.end()
                put(last=True)
            box.here()
            put()
            if time.time() - thinned > 600:
                store.thin()
                thinned = time.time()
        box.end()                                       # for children that go on
        put(last=True)
        got = whole_counts(box.folder / "whole") if (box.folder / "whole").exists() else {"wall": round((time.time() - began) * 1e9), "exit": proc.returncode}
        stopped = (box.folder / "stopped").exists()
        total = totals(got, seen)
        store.put(ident, began, about["program"], about["version"], about["labels"], {}, {**about["facts"], **conditions(), "exit": got["exit"], "wall": got["wall"], "whole": total, "complete": not stopped, "seen": bool(seen)})
        store.thin()
    finally:
        for s, h in had.items():
            signal.signal(s, h)
        if proc.poll() is None:
            proc.terminate()
        store.close()
    if not list(box.folder.glob("*.live")):
        shutil.rmtree(box.folder, ignore_errors=True)
    return got["exit"], {"id": ident, "program": about["program"], "version": about["version"], "wall": got["wall"], "whole": total, "windows": len(seen), "seen": bool(seen), "stopped": stopped,
                         "cost": cost(total, got["wall"]), "threads": max((w.threads for w in seen), default=0)}


def cost(total, wall) -> dict:
    """The recorder's own part of the program's work, and `core`: of one core's time while the program ran."""
    ours = total.get("ours", {})
    out = {}
    if total.get("instructions"):
        out["instructions"] = ours.get("instructions", 0) / (total["instructions"] + ours.get("instructions", 0))
    cpu = total.get("user", 0) + total.get("system", 0)
    if cpu:
        out["time"] = ours.get("user", 0) / (cpu + ours.get("user", 0))
        if wall:
            out["core"] = ours.get("user", 0) / wall
    return out


def stop(ident=None) -> list:
    """End a recording and leave its program running. All of them when none is named."""
    rows = [r for r in running.live() if ident is None or r["id"] == ident or r["id"].endswith(ident)]
    if ident and not rows:
        raise Refused(f"No recording {ident} is going on. python3 explorer.py status lists them.")
    for r in rows:
        (running.folder() / r["id"] / "stopped").touch()
    return rows


def pick_up(store):
    """Windows that a recorder left behind when it was killed or the Mac went down."""
    for r in running.every():
        if r["alive"]:
            continue
        folder = running.folder() / r["id"]
        box = Box(folder)
        box.end()
        rows = box.windows(last=True)
        if rows:
            put_away(store, rows, Symbols(), {**r["about"]}, {})
        if not list(folder.glob("*.live")):
            shutil.rmtree(folder, ignore_errors=True)


# --- one run for a comparison (bench.py) ---

def once(command, cwd, most=None, light=True, every=1) -> dict:
    """Run it one time and give a piece as store.py would, with its lines, but keep nothing. It looks twenty times as often as `record`: such a run is often short, and both versions pay the same."""
    before, heat = os.getloadavg()[0], advice.heat() or 0
    with tempfile.TemporaryDirectory(prefix="perf-once-") as tmp, open(Path(tmp) / "output", "w+b") as said:
        if can():
            return elsewhere(command, cwd, most, before, said)
        starter, library = build()
        box = Box(Path(tmp) / "box")
        env = box.environment(library, 3600, every)
        if not light:
            env.pop("PERF_WHOLE_ADD")
        proc = subprocess.Popen([str(starter), "plain", f"{tmp}/whole", *command], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=said, stderr=subprocess.STDOUT)
        wait(proc, most, command)
        if not Path(f"{tmp}/whole").exists():
            raise Refused(f"It couldn't be started: {tail(said)}")
        got = whole_counts(f"{tmp}/whole")
        if got["exit"]:
            raise Refused(f"{program_of(command)} ended with code {got['exit']}: {tail(said)}")
        box.end()
        rows = box.windows(last=True)
        lines = defaultdict(int)
        for _, some in SYMBOLS.paths(rows):
            for f, ns in by_place(some).items():
                lines[f] += ns
        total = totals(got, rows)
        return {"amounts": {}, "lines": dict(lines) or None, "facts": {"complete": True, "wall": got["wall"], "exit": 0, "whole": total, "load": [round(before, 1), round(os.getloadavg()[0], 1)],
                                                                      "heat": max(heat, advice.heat() or 0), "cores": os.cpu_count(), "seen": bool(rows)}}


SYMBOLS = Symbols()


def wait(proc, most, command):
    try:
        proc.wait(most)
    except BaseException as err:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        if isinstance(err, subprocess.TimeoutExpired):
            raise Refused(f"{program_of(command)} was still running after {most:.0f} s and was stopped.") from err
        raise


def tail(f) -> str:
    f.seek(0, 2)
    f.seek(max(0, f.tell() - 1500))
    return " ".join(f.read().decode("utf-8", "replace").split())[-600:] or "it said nothing."


def elsewhere(command, cwd, most, before, said) -> dict:
    """Not a Mac: the time and, where Linux's perf may count, the instructions. No lines."""
    counts, argv = None, list(command)
    if shutil.which("perf"):
        with tempfile.NamedTemporaryFile(mode="r", suffix=".txt") as f:
            test = subprocess.run(["perf", "stat", "-x,", "-e", "instructions:u", "-o", f.name, "true"], capture_output=True)
            if test.returncode == 0 and "<not" not in f.read():
                counts = Path(said.name).with_name("counts")
                argv = ["perf", "stat", "-x,", "-e", "instructions:u", "-o", str(counts), "--", *command]
    t0 = time.perf_counter_ns()
    proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=said, stderr=subprocess.STDOUT)
    wait(proc, most, command)
    wall = time.perf_counter_ns() - t0
    if proc.returncode:
        raise Refused(f"{program_of(command)} ended with code {proc.returncode}: {tail(said)}")
    total = {}
    if counts and counts.exists():
        n = next((x.split(",")[0] for x in counts.read_text().splitlines() if "instructions" in x), "")
        if n.isdecimal():
            total["instructions"] = int(n)
    return {"amounts": {}, "lines": None, "facts": {"complete": True, "wall": wall, "exit": 0, "whole": total, "load": [round(before, 1), round(os.getloadavg()[0], 1)], "heat": 0, "cores": os.cpu_count(), "seen": False}}
