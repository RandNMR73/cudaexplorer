"""Starts the person's own CUDA studio on this computer from the GPU page, once they have agreed to what it costs.

The page at /ide/ is a recording, so its Build can build nothing. A real studio (docs/local.md) compiles: with CUDA on Linux, or on a Mac
with NVIDIA's tools in a small container in the person's own Modal account, which Modal bills. This file says whether one can be started,
who would pay and how much, starts it only for a request that repeats that payer's name, and stops only what it started.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer"))
PORT = 8764                             # where local.py puts a studio
LOCK = threading.Lock()
ME = "python3 " + (str(ROOT / "explorer.py") if re.fullmatch(r"[\w@%+=:,./-]+", str(ROOT)) else f"'{ROOT / 'explorer.py'}'")
COST = ("Modal bills it only while its container runs: about 6 cents an hour at Modal's list prices, for one processor core and 2 GB of memory. "
        "A big build briefly uses more cores. The container stops five minutes after the last build. No GPU is used.")
FIRST = "The first start also sets the container up and builds the tools on this Mac, which takes several minutes."


class Refused(ValueError):
    pass


def on_a_mac():
    return (platform.system(), platform.machine()) == ("Darwin", "arm64")


def payer():
    """The Modal profile that would be billed, or None when nobody is signed in here. Of the file only the names of its profiles are used."""
    named = os.environ.get("MODAL_PROFILE")
    if named:
        return named
    if os.environ.get("MODAL_TOKEN_ID"):
        return "the token in MODAL_TOKEN_ID"
    try:
        lines = (Path(os.environ.get("MODAL_CONFIG_PATH") or Path.home() / ".modal.toml")).expanduser().read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    at, first = None, None
    for x in lines:
        head = re.match(r"\s*\[([^\[\]]+)\]\s*$", x)
        if head:
            at = head[1].strip().strip("\"'")
            first = first or at
        elif at and re.match(r"\s*active\s*=\s*true\b", x):
            return at
    return first


def kept():
    try:
        return json.loads((HOME / "studio.json").read_text())
    except (OSError, ValueError):
        return {}


def process():
    """The number of the studio's process this file started, while it still runs, or None. The number alone isn't trusted: it can go to another program."""
    pid = kept().get("pid")
    if not isinstance(pid, int):
        return None
    try:
        said = subprocess.run(["ps", "-o", "stat=,command=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    except OSError:
        return None
    return pid if said and not said.startswith("Z") and ("local.py" in said or "scripts/serve.py" in said) else None


def said(most=12):
    """What the studio printed since it was started. The address, which carries its key, is taken out: `state` gives it by itself."""
    try:
        text = (HOME / "studio.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return [], None
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)
    at = re.search(r"Open CUDA Explorer at (http://127\.0\.0\.1:\d+/\S*)", text)
    lines = [re.sub(r"launch_key=\S+", "launch_key=…", x.strip()) for x in re.split(r"[\r\n]+", text) if x.strip()]
    return lines[-most:], at and at[1]


def taken():
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def why_not():
    """(why a studio can't be started from the page, the command that puts it right), or None."""
    if not on_a_mac():
        return ("On Linux, start it in a terminal: it needs CUDA there, and says what is missing.", "uv run local.py")
    if not shutil.which("uv"):
        return ("It needs uv, which isn't installed here (docs.astral.sh/uv).", "uv run local.py --cpu")
    if not payer():
        return ("NVIDIA's compiler doesn't run on a Mac, so it runs in your own Modal account, and nobody is signed in to one here. Signing in costs nothing:", "uv run deploy.py login")
    return None


def one_kernel():
    """What `why KERNEL.cu` costs, or what it still needs."""
    try:
        if str(ROOT / "perf") not in sys.path:
            sys.path.append(str(ROOT / "perf"))
        import backends
        r = backends.load("cuda").ready()
        return {"ok": r.ok, "say": (r.cost[:1].upper() + r.cost[1:] + ".") if r.ok else f"{r.why} {r.setup}".strip()}
    except Exception as err:            # noqa: BLE001  a fault there must not take this box down
        return {"ok": False, "say": f"Its setup couldn't be checked: {err}"}


def state(_=None):
    pid, no = process(), why_not()
    lines, at = said()
    out = {"running": bool(pid and at), "starting": bool(pid and not at), "url": at if pid else None, "log": lines if pid else [], "ended": None,
           "can": not no and not pid, "why_not": no and no[0], "command": f"cd '{ROOT}' && {(no or ('', 'uv run local.py --cpu'))[1]}", "payer": payer() if on_a_mac() else None,
           "cost": COST, "first": FIRST if not (ROOT / ".local/remote-tools.json").exists() else "",
           "why": {**one_kernel(), "command": f"{ME} why KERNEL.cu"}, "launch": {"command": f"{ME} launch take KERNEL.cu", "say": "It costs 2 to 4 cents and asks first."}}
    if not pid and kept().get("pid"):                       # it was started and is gone, and nobody pressed Stop
        out.update(log=lines, ended="It stopped by itself. Its last words are below.")
    if out["can"] and taken():
        out.update(can=False, why_not=f"Something already answers at port {PORT}. If it is your studio, open the address it printed when you started it.")
    return out


def start(body):
    """Starts it, for the payer the person was shown. Anything else is refused, so nobody pays without having been asked."""
    with LOCK:
        now = state()
        if now["running"] or now["starting"]:
            return now
        if not now["can"]:
            raise Refused(f"{now['why_not']}")
        if body.get("agreed") is not True or body.get("payer") != now["payer"]:
            raise Refused("Nothing was started: agree to the cost first, for the account that pays now. Close this box and open it again.")
        HOME.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        if not env.get("MODAL_TOKEN_ID"):
            env["MODAL_PROFILE"] = now["payer"]             # the one that was agreed to, even if another one is made active meanwhile
        fd = os.open(HOME / "studio.log", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)      # it will hold the studio's key
        with os.fdopen(fd, "wb") as log:
            p = subprocess.Popen([shutil.which("uv"), "run", "local.py", "--cpu", "--no-browser"], cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        threading.Thread(target=p.wait, daemon=True).start()
        (HOME / "studio.json").write_text(json.dumps({"pid": p.pid}))
    return state()


def stop(_=None):
    with LOCK:
        pid = process()
        if pid:
            os.killpg(pid, signal.SIGINT)                   # what Ctrl+C does: it stops its own servers
            for _ in range(100):
                if not process():
                    break
                time.sleep(0.1)
            else:
                raise Refused("It was told to stop and is still busy. Look again in a moment.")
        (HOME / "studio.json").unlink(missing_ok=True)
    return state()


start.guarded = stop.guarded = True
API = {"state": state, "start": start, "stop": stop}
