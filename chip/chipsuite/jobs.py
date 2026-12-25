"""A run of a stage in a process of its own, for callers that don't wait: started, asked after, and stopped with everything it started, whatever it is doing.
A caller that is a server names itself in CHIP_JOB_UNTIL, and its runs end with it."""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time

from . import Refused, folder, stages

KEEP = 40
_started: list = []                                                     # to be asked after once they have ended, so that none stays a zombie


def at(job):
    if not re.fullmatch(r"[0-9a-f]{10}", str(job)):
        raise Refused(f"{job} is not a job's id. run_stage gives one when a run takes longer than its wait.")
    return folder.home() / "jobs" / job


def write(here, **state):
    tmp = here / f".state.{os.getpid()}.{threading.get_ident()}"
    tmp.write_text(json.dumps(state))
    os.replace(tmp, here / "state.json")


def alive(here) -> bool:
    """The job's process holds this lock for as long as it lives."""
    try:
        with open(here / "alive") as f:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        return False
    return False


def start(ident, design, options=None, note="") -> str:
    stage, _ = stages.prepare(ident, design, options)
    lock = stages.place(design, ident).parent / f".{ident}.lock"
    with contextlib.suppress(FileNotFoundError), open(lock) as f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused(f"{stage.get('TITLE')} is already running on {design.title}.") from None
    home = folder.home() / "jobs"
    home.mkdir(parents=True, exist_ok=True)
    for old in sorted((p for p in home.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)[:-KEEP]:
        if not alive(old):
            shutil.rmtree(old, ignore_errors=True)
    here = home / secrets.token_hex(5)
    here.mkdir(mode=0o700)
    asked = {"stage": ident, "title": stage.get("TITLE"), "path": str(design.path), "options": options or {}, "note": note, "began": time.time(), "until": os.environ.get("CHIP_JOB_UNTIL", "")}
    (here / "asked.json").write_text(json.dumps(asked))
    write(here, state="running", said="Starting…")
    with open(here / "alive", "w") as held, open(here / "log", "w") as log:
        fcntl.flock(held, fcntl.LOCK_EX)                                # handed on to the new process, so there is no moment without it
        _started[:] = [p for p in _started if p.poll() is None]
        _started.append(subprocess.Popen([sys.executable, str(folder.ROOT / "explorer.py"), "chip", "_job", here.name, str(held.fileno())], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                         start_new_session=True, pass_fds=[held.fileno()], cwd="/"))
    return here.name


def work(job, held) -> int:
    """The process itself."""
    here = at(job)
    os.set_inheritable(held, False)                                     # what it starts must not hold the lock after it
    asked, made, over = json.loads((here / "asked.json").read_text()), [], threading.Event()

    def stop(*_):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        for j in list(stages._jobs):
            j.stopped = True
        os.killpg(0, signal.SIGTERM)                                    # what was started without job.call is in this process's own group
        raise stages.Stopped
    signal.signal(signal.SIGTERM, stop)

    def tell():
        last = None
        while not over.wait(0.3):
            j = made[-1] if made else None
            p = j and j.process
            now = {"said": j.said if j else "Starting…", "program": p.pid if p and p.returncode is None else None}
            if now != last and not over.is_set():
                write(here, state="running", pid=os.getpid(), **now)
                last = now
            if asked["until"]:
                try:
                    os.kill(int(asked["until"]), 0)
                except ProcessLookupError:
                    os.kill(os.getpid(), signal.SIGTERM)
                    return
                except PermissionError:
                    pass
    write(here, state="running", pid=os.getpid(), said="Starting…")
    teller = threading.Thread(target=tell, daemon=True)
    teller.start()
    end = {}
    try:
        try:
            got = stages.run(asked["stage"], folder.Folder(asked["path"]), asked["options"], made.append, asked["note"])
            end = {"state": "done", "run": got["run"]}
        finally:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
    except stages.Stopped:
        end = {"state": "stopped"}
    except Refused as err:
        end = {"state": "refused", "error": str(err)}
    except Exception as err:                                            # noqa: BLE001  a bug in the stage: whoever asked is told, and the log has the rest
        import traceback
        traceback.print_exc()
        end = {"state": "refused", "error": f"This stage hit a bug: {type(err).__name__}: {str(err)[:400]}. More is in {here / 'log'}."}
    over.set()
    teller.join(5)
    write(here, seconds=round(time.time() - asked["began"], 1), **end)
    if end["state"] == "stopped":
        sys.stderr.flush()
        os.killpg(0, signal.SIGKILL)                                    # anything that didn't take the first hint, and this process with it
    return 0


def look(job) -> dict:
    here = at(job)
    lives = alive(here)                                                 # asked first: one that ends in between has written its last state by then
    try:
        asked, got = (json.loads((here / f).read_text()) for f in ("asked.json", "state.json"))
    except (OSError, ValueError):
        raise Refused(f"There is no job {job}. Only the newest {KEEP} are kept.") from None
    if got["state"] == "running" and not lives:
        got = {"state": "refused", "lost": True, "error": f"The process that ran it is gone, and left no result. What it said last is in {here / 'log'}."}
    return {"job": job, "seconds": round(time.time() - asked["began"], 1), **got, **{k: asked[k] for k in ("stage", "title", "path")}}


def wait(job, seconds) -> dict:
    ends = time.monotonic() + seconds
    while (got := look(job))["state"] == "running" and time.monotonic() < ends:
        time.sleep(0.15)
    return got


def stop(job, patience=10) -> dict:
    """Ask it to end, and end it if it doesn't. A signal goes only to a process that still holds this job's lock."""
    here, ends = at(job), time.monotonic() + 5
    while (got := look(job))["state"] == "running" and not got.get("pid") and time.monotonic() < ends:
        time.sleep(0.05)                                                # it is only just starting, and hasn't said who it is
    for sign, seconds in ((signal.SIGTERM, patience), (signal.SIGKILL, 3)):
        got = look(job)
        if got["state"] != "running" or not got.get("pid"):
            break
        for g in {got["pid"], got.get("program") if sign == signal.SIGKILL else None} - {None}:
            with contextlib.suppress(OSError):
                (os.kill if sign == signal.SIGTERM else os.killpg)(g, sign)
        ends = time.monotonic() + seconds
        while alive(here) and time.monotonic() < ends:
            time.sleep(0.05)
    got = look(job)
    if got.pop("lost", False):                                          # it had to be killed, so it couldn't say so itself
        write(here, state="stopped")
        got = look(job)
    return got
