"""Starts a program for the profiler page, and stops it. This is the one place where a click in a browser starts something of the person's, so:

- it is reached only through a call that cpu/server.py guards: from this page, with its key, by a program of the same user on this computer (cpu/callers.py);
- the command arrives as the line the person typed, is split once and passed on as a list. No shell reads it;
- one at a time, and Stop ends the processes started here and their children, nothing else;
- what the program prints is kept in memory, the last lines only, until the next run or the explorer's end.
"""
from __future__ import annotations

import atexit
import collections
import contextlib
import functools
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "perf/cli.py"
SHELL_ONLY = {"|", "||", "&", "&&", ";", ">", ">>", "<", "<<", "2>", "2>&1", "&>"}
APPLES = ("/bin/", "/sbin/", "/usr/bin/", "/usr/sbin/", "/usr/libexec/", "/System/")
MORE_PATH = ("/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".cargo/bin"), str(Path.home() / ".local/bin"))      # the app that started the explorer may have a short PATH
KEPT, WIDE = 200, 2000                      # lines of output, and the most of one


class Refused(Exception):
    """Something the person can act on. The text says how."""


def environment() -> dict:
    env = dict(os.environ)
    have = [x for x in env.get("PATH", "/usr/bin:/bin").split(":") if x]
    env["PATH"] = ":".join(have + [x for x in MORE_PATH if x not in have and Path(x).is_dir()])
    return env


def words(command) -> list[str]:
    """The words of a typed command. Quotes work as in a shell; nothing else of a shell does."""
    if not isinstance(command, str) or not command.strip():
        raise Refused("Type what to run, such as python3 train.py, or a C, C++ or Python file")
    if len(command) > 20_000 or any(c in command.strip() for c in "\0\n\r"):
        raise Refused("The command must be one line.")
    try:
        got = shlex.split(command)
    except ValueError:
        raise Refused("The command has a quote that isn't closed, or ends with a backslash.") from None
    odd = next((w for w in got if w in SHELL_ONLY), None)
    if odd:
        raise Refused(f"{odd} means something only to a shell, and no shell reads this. Put the line in a script and run that.")
    return got


def place(folder) -> Path:
    if not isinstance(folder, str) or not folder.strip() or "\0" in folder:
        raise Refused("Give the folder to run it in.")
    path = Path(os.path.expanduser(folder.strip()))
    if not path.is_absolute() or not path.is_dir():
        raise Refused(f"There is no folder {folder.strip()}. Give its whole path, from / or ~.")
    return path


def found(name, folder) -> str:
    """The program a first word means, looked for as a shell in that folder would."""
    got = shutil.which(str(folder / name)) if "/" in name else shutil.which(name, path=environment()["PATH"])
    if not got:
        raise Refused(f"There is no program {name} here. Check the name, or start it with ./ when it is in the folder above.")
    return os.path.abspath(got)


def a_file(word, folder) -> tuple:
    """(the file, the function) of a first word that is FILE or FILE:FUNCTION, else (None, None)."""
    for name, function in [(word, ""), *((word[:m.start()], word[m.end():]) for m in re.finditer(":", word))]:
        path = folder / os.path.expanduser(name)
        if path.is_file():
            return path, function or None
    return None, None


def plan(body, rows, run_by=None) -> dict:
    """What a run would do, exactly. Starts nothing. `run_by` says what runs a script: {suffix: program}."""
    got, folder = words(body.get("command")), place(body.get("folder"))
    file, function = a_file(got[0], folder)
    if file and any(file.suffix in r["suffixes"] for r in rows if r["name"] == "cpu"):              # source to look into, not a program to start
        return plan_function(str(file), function, shlex.join(got[1:]), rows, float("inf"), body.get("flags"))
    by = (run_by or {}).get(file.suffix.lower()) if file else None
    if by and function:
        raise Refused(f"{file.name} is explained as a whole program, and the answer names its functions and lines. Leave out :{function}")
    if by:
        got = [by, *got]
    row = next((r for r in rows if r["name"] == body.get("on") and r["programs"]), None)
    if not row:
        raise Refused("Choose the hardware the program runs on.")
    how = body.get("how", "once")
    if how not in ("once", "twice", "recorded", "window"):
        raise Refused("Choose how often to run it.")
    if how == "recorded" and not any(t["id"] == "recorded" for t in row["targets"]):
        raise Refused(f"{row['title']} has no recording by the kernel.")
    if how == "window":
        if not row.get("window"):
            raise Refused(f"{row['title']} can't record a part of a run yet.")
        try:
            first, last = float(body.get("from")), float(body.get("to"))
        except (TypeError, ValueError):
            raise Refused("Give the two times of the part to record, in seconds after the start.") from None
        if not 0 <= first < last <= 1e6 or not 0.1 <= last - first <= 300:
            raise Refused("The part to record must end after it begins and be at most 300 seconds long.")
    if got[0].startswith("~"):
        got[0] = os.path.expanduser(got[0])
    program = found(got[0], folder)
    once, stop = how == "once", how == "window" and body.get("stop") is True
    if once and not row["once"] and not row["cost"]:
        raise Refused(f"{row['title']} doesn't promise to start a program only once.")
    argv = ["why", "--on", row["name"], *(["--once"] if once and row["once"] else []), *(["--target", "recorded"] if how == "recorded" else []),
            *(["--window", f"{first:g}:{last:g}"] if how == "window" else []), *(["--stop-after"] if stop else []), "--run", *got]
    notes = []
    if any(c in w for w in got[1:] for c in "*$`"):
        notes.append("No shell reads this: *, $ and ` reach the program as they are.")
    if sys.platform == "darwin" and row["name"] == "cpu" and os.path.realpath(program).startswith(APPLES):
        notes.append(f"{program} is Apple's own, and macOS lets nothing look inside it or what it starts, so you would get only totals. Name another copy, such as one from Homebrew.")
    why = ""
    if row["cost"]:
        why = f"{row['title']} costs money: {row['cost']}. The page doesn't start it. Run this in a terminal, which asks you first."
    elif not row["ready"]:
        why = f"{row['title']} can't run here: {row['why']} {row['setup']}".strip()
    return {"program": program, "shown": shlex.join(got), "folder": str(folder), "argv": argv, "notes": notes, "why": why, "free": not why,
            "terminal": f"cd {shlex.quote(str(folder))} && python3 {shlex.quote(str(CLI.parents[1] / 'explorer.py'))} {shlex.join(argv)}",
            "times": f"once, records it from {first:g} to {last:g} seconds after the start and then {'stops it' if stop else 'lets it run to its end'}" if how == "window" else
            "once" if once or row["runs"] == 1 else "twice" if how == "twice" else "twice, or three times if the recording fails"}


@functools.lru_cache(64)
def _called_with(path, function, flags, changed) -> str:
    got = subprocess.run([sys.executable, str(CLI.parent / "backends/cpu/source.py"), path, function, flags], env=environment(), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    return got.stdout.strip() if got.returncode == 0 else ""


def called_with(path, function, flags=None) -> str:
    """What the profiler would call it with, asked of the profiler: real, nothing, lengths or values. Empty when it can't say. Runs a compiler over the file, not the file."""
    try:
        return _called_with(str(path), function, (flags or "").strip(), path.stat().st_mtime_ns)
    except (OSError, subprocess.SubprocessError):
        return ""


ARGUMENTS = {
    "lengths": "The profiler makes up the arguments, small enough for the fastest cache. If your program works on more data, give its size, or this can't show what memory costs.",
    "values": "The profiler makes up the arguments. If the time depends on them, give your own.",
    "nothing": "It takes no arguments, so it is called as it is. Whatever your program prepares for it beforehand won't be there.",
    "real": "",
    "": "The profiler may have to make up the arguments, small enough for the fastest cache. The answer says so if it did."}


def plan_function(file, function, sizes, rows, since, flags=None) -> dict:
    """The same for one function of a file, which says why its lines are slow. The profiler builds it and calls it; the person's program isn't run."""
    path, row = Path(file), next((r for r in rows if r["name"] == "cpu" and Path(file).suffix in r["suffixes"]), None)
    if not row:
        raise Refused(f"Nothing here can look into a {path.suffix} file.")
    if not path.is_file():
        raise Refused(f"{path} is gone.")
    got = words(sizes) if isinstance(sizes, str) and sizes.strip() else []
    odd = next((w for w in got if not re.fullmatch(r"[A-Za-z_]\w*=-?\d[\d.e+-]*", w)), None)
    if odd:
        raise Refused(f"{odd} should be an argument's name and a number, such as n=1000000.")
    whole = function == "main"
    if whole and got:
        raise Refused("main takes no sizes here. Leave them out.")
    if flags is not None and (not isinstance(flags, str) or len(flags) > 4000 or not flags.isprintable()):
        raise Refused("The flags must be one line, such as -O2 -std=c++17.")
    named = f"{path}:{function}" if function else str(path)
    argv = ["why", "--on", "cpu", *([f"--flags={flags.strip()}"] if flags and flags.strip() else []), *(x for w in got for x in ("--set", w)), named]
    notes = ["The file has changed since this answer. This looks at it as it is now."] if path.stat().st_mtime > since else []
    given = "real" if whole else "sizes" if got else called_with(path, function, flags) if function else "file"
    if ARGUMENTS.get(given):
        notes.append(ARGUMENTS[given])
    why = "" if row["ready"] else f"{row['title']} can't run here: {row['why']} {row['setup']}".strip()
    return {"program": named, "shown": shlex.join(["why", *argv[3:]]), "folder": str(path.parent), "argv": argv, "notes": notes, "why": why, "free": not why,
            "what": (f"Builds {path.name} by itself and runs its main three or four times, without the arguments your program had" + ("." if whole else f", and looks at {function} there.") if given == "real" else
                     f"Builds {path.name} by itself and runs it, or calls its function again and again when it has no main, for some seconds." if not function else
                     f"Builds {path.name} by itself and calls {function} again and again for some seconds.") + " It can't use the network, read your home folder or write outside a temporary folder.",
            "terminal": f"python3 {shlex.quote(str(CLI.parents[1] / 'explorer.py'))} {shlex.join(argv)}", "times": "three or four times" if given == "real" else "again and again" if function else "several times"}


class Job:
    def __init__(self, p):
        self.id, self.plan, self.began, self.ended = secrets.token_urlsafe(8), p, time.time(), None
        self.tail, self.record, self.stopped = collections.deque(maxlen=KEPT), None, False
        self.answer = tempfile.TemporaryFile()           # only the record goes to stdout; what the program prints goes to stderr (perf/cli.py: quiet)
        self.proc = subprocess.Popen([sys.executable, str(CLI), "why", "--kept", *p["argv"][1:]], cwd=p["folder"], env=environment(), stdin=subprocess.DEVNULL, stdout=self.answer,
                                     stderr=subprocess.PIPE, start_new_session=True)
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()
        threading.Thread(target=self.follow, daemon=True).start()

    def read(self):
        rest = b""
        with self.proc.stderr as pipe:
            for some in iter(lambda: pipe.read1(65536), b""):
                *lines, rest = (rest + some).split(b"\n")
                self.tail.extend(x[:WIDE].decode("utf-8", "replace") for x in lines[-KEPT:])
                rest = rest[:WIDE]
        if rest:
            self.tail.append(rest.decode("utf-8", "replace"))

    def follow(self):
        self.proc.wait()
        self.reader.join(2)                              # a child it left behind can hold the pipe open
        with contextlib.suppress(ValueError, KeyError, TypeError):
            self.answer.seek(0)
            self.record = json.loads(self.answer.read())["id"]
        self.answer.close()
        self.ended = time.time()

    def family(self) -> dict:
        """{process id: when it began} for all that came from what we started, by parent and by group."""
        rows = processes()
        mine = {p for p, (_, group, _) in rows.items() if group == self.proc.pid or p == self.proc.pid}
        while True:
            more = {p for p, (parent, _, _) in rows.items() if parent in mine} - mine
            if not more:
                return {p: rows[p][2] for p in mine}
            mine |= more

    def stop(self, wait=4.0):
        """Ask everything we started to end, then make it. A number that a new process has taken over since is left alone: it began at another time."""
        if self.ended:
            return
        self.stopped = True
        known = {}
        for sig, most in ((signal.SIGTERM, wait), (signal.SIGKILL, 2.0)):
            if self.proc.poll() is None:                 # until then its number can't be anybody else's
                known.update(self.family())
            for pid in left(known):
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.kill(pid, sig)
            until = time.time() + most
            while time.time() < until and left(known):
                time.sleep(0.1)
            if not left(known):
                break
        for _ in range(30):
            if self.ended:
                break
            time.sleep(0.1)

    def public(self) -> dict:
        state = "running" if self.ended is None else "stopped" if self.stopped else "done" if self.record else "failed"
        return {"id": self.id, "state": "stopping" if state == "running" and self.stopped else state, "shown": self.plan["shown"], "folder": self.plan["folder"], "times": self.plan["times"], "what": self.plan.get("what", ""),
                "seconds": (self.ended or time.time()) - self.began, "lines": list(self.tail)[-40:], "record": self.record if state == "done" else None}


def processes() -> dict:
    """{process id: (parent, group, when it began)}, without those that have ended."""
    got = subprocess.run(["ps", "-axo", "pid=,ppid=,pgid=,stat=,lstart="], capture_output=True, text=True, env={"LC_ALL": "C", "PATH": "/bin:/usr/bin"}).stdout
    rows = [x.split(None, 4) for x in got.splitlines()]
    return {int(r[0]): (int(r[1]), int(r[2]), r[4].strip()) for r in rows if len(r) == 5 and not r[3].startswith("Z")}


def left(known) -> list[int]:
    now = processes()
    return [p for p, began in known.items() if p in now and now[p][2] == began]


LOCK = threading.Lock()
NOW: list = []                              # the current or the last run


def start(p) -> Job:
    if not p["free"]:
        raise Refused(p["why"])
    with LOCK:
        if NOW and NOW[0].ended is None:
            raise Refused("A program is running already. Stop it or let it end: two at once would disturb each other's times.")
        NOW[:] = [Job(p)]
        return NOW[0]


def current(ident) -> Job:
    if not NOW or NOW[0].id != ident:
        raise Refused("That run isn't the explorer's current one.")
    return NOW[0]


@atexit.register
def leave():
    """Nothing we started outlives the explorer."""
    if NOW:
        NOW[0].stop(2.0)
