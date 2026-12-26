"""Starts, stops and finds the explorer: `start`, `stop`, `restart`, `status` and `open`.

Bolt and other programs call these, on whatever Python they have, so this file imports nothing of the explorers and stays
within Python 3.9. A fault in one of the explorers then can't take these down with it.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

PORT = 8770
STATE = Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer")) / "state.json"
PAGES = {"profile": "/profile/", "cpu": "/cpu/", "isa": "/atlas/", "chips": "/chips/", "gpu": "/ide/#p=scratch&t=guest_kernel", "amd": "/amd/", "tt": "/tt/", "rtl": "/rtl/", "chip": "/chip/", "embedded": "/embedded/", "forensics": "/forensics/", "timeline": "/timeline/", "launch": "/launch/", "job": "/job/", "roofline": "/roofline/", "data": "/data/"}
# What each page is called, in the bar, in its title and in `status --json`, and what it is for. The bar keeps this order.
CALLED = {
    "profile": ("Profiler", "Where a program's time went, and why a line is slow"),
    "cpu": ("CPU", "C, C++ or Python, built and run on ARM and x86"),
    "gpu": ("NVIDIA GPU", "CUDA beside its machine code: a recorded example, or your own studio"),
    "amd": ("AMD GPU", "OpenCL C or HIP beside its AMD assembly"),
    "tt": ("Tenstorrent", "Tensix kernels, on Wormhole and Blackhole"),
    "embedded": ("Small boards", "The same for a Raspberry Pi or a microcontroller"),
    "rtl": ("Hardware", "A slow line, followed into the design of the hardware"),
    "chip": ("Chip designer", "Your own Verilog, from the first line to a layout"),
    "timeline": ("Timeline", "Every core, thread or SM, from start to end of a run"),
    "launch": ("CUDA launch", "One launch of a CUDA kernel, in seven views"),
    "job": ("Many devices", "One job on many GPUs, chips or processes: who holds up the others"),
    "roofline": ("Roofline", "Whether arithmetic or memory holds a kernel back, and how far it is from that limit"),
    "data": ("Data", "Which data a program waits for, by variable and field, and a better layout"),
    "isa": ("Instructions", "What each instruction does, bit by bit"),
    "chips": ("Chip facts", "What a chip is made of, and how fast its parts are"),
    "forensics": ("Chip forensics", "Which die a chip is, and which of its parts are switched off"),
}


def pages() -> list:
    """[{id, name, about, path}] of every page, in the bar's order. One without a name yet is called by its id, so it is never left out."""
    ids = [k for k in CALLED if k in PAGES] + [k for k in PAGES if k not in CALLED]
    return [{"id": k, "name": CALLED.get(k, (k.capitalize(), ""))[0], "about": CALLED.get(k, ("", ""))[1], "path": PAGES[k]} for k in ids]


VERBS = ("open", "start", "status", "stop", "restart")


def verb(argv) -> str:
    """The command in a command line: the first word that is no option, nor --port's number."""
    after = None
    for x in argv:
        if not x.startswith("-") and after != "--port":
            return x
        after = x
    return ""


def ask(name, body=None, timeout=60, page="cpu"):
    """One call to the running explorer, or None when there is none. A busy Mac can take a while to answer."""
    try:
        state = json.loads(STATE.read_text())
        req = urllib.request.Request(f"http://127.0.0.1:{state['port']}/{page}/api/{name}", json.dumps(body or {}).encode(),
                                     {"Content-Type": "application/json", "X-Explorer-Key": state["key"]})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return state, json.loads(r.read())
    except urllib.error.HTTPError as err:
        raise SystemExit(json.loads(err.read() or b"{}").get("error", str(err))) from err
    except (OSError, ValueError, KeyError):
        return None


def ensure(port):
    """The running explorer's state, starting one in the background when there is none."""
    got = running() and ask("state")
    if got:
        return got[0]
    STATE.parent.mkdir(parents=True, exist_ok=True)
    with open(STATE.with_name("server.log"), "ab") as log:
        subprocess.Popen([sys.executable, str(Path(__file__).resolve().parents[1] / "explorer.py"), "--no-browser", "--port", str(port)],
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    for _ in range(300):
        time.sleep(0.1)
        got = running() and ask("state")
        if got:
            return got[0]
    log = STATE.with_name("server.log")
    said = [x for x in log.read_text(errors="replace").splitlines() if x.strip()][-1:]
    raise SystemExit(f"The explorer didn't start. See {log}." + (f" It ends with: {said[0].strip()[:200]}" if said else ""))


def running():
    """The explorer's process id from its own file, when that process is alive and is this program."""
    try:
        pid = json.loads(STATE.read_text())["pid"]
        said = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
        return pid if "explorer.py" in said else None
    except (OSError, ValueError, KeyError):
        return None


NOT_OURS = {"agent-wiki", "cudaparsers", "docs", "examples", "explorer_tests", "extra-tests", "licenses", "measured", "sass-isa", "scheduler", "scripts", "studio", "testing", "tests", "torchgraph", "uarch-wiki"}


def code(root=Path(__file__).resolve().parents[1]):
    """The files of code the explorer may load: those of every folder but the studio's own, so a new page's folder counts by itself."""
    folders = [d for d in root.iterdir() if d.is_dir() and d.name[0] not in "._" and d.name not in NOT_OURS] + [root / "studio/recorded"]
    return [root / "explorer.py", *(f for d in folders for f in d.rglob("*.py") if "tests" not in f.relative_to(root).parts)]


def outdated() -> bool:
    """Whether the explorer that is running started before its code last changed here, by an update or an edit."""
    try:
        return max(f.stat().st_mtime for f in code()) > STATE.stat().st_mtime
    except OSError:
        return False


def say_outdated():
    if running() and outdated():
        print("It started before the code here last changed, so new pages may be missing. Bring it up to date: python3 explorer.py restart", file=sys.stderr)


def halt(pid) -> None:
    os.kill(pid, signal.SIGTERM)
    for _ in range(100):                                    # its state file goes first, its port only with the process
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    raise SystemExit(f"The explorer (process {pid}) is still running after 10 seconds.")


def recorded() -> list:
    """Programs that run with the light recorder in them, so that none goes on unseen."""
    spec = importlib.util.spec_from_file_location("perf_running", Path(__file__).resolve().parents[1] / "perf/always/running.py")
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception as err:            # noqa: BLE001  whatever is wrong there, status still answers
        print(f"Whether a program is being recorded isn't known: {err}", file=sys.stderr)
        return []
    return [{k: r[k] for k in ("id", "pid", "program", "version", "folder", "since")} for r in mod.live()]


def options(parser):
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--no-browser", action="store_true")


def add(sub):
    """The commands' own options, here and in the whole program's --help."""
    o = sub.add_parser("open", help="open a C, C++ or Python file in the CPU explorer")
    o.add_argument("file")
    o.add_argument("--form", help="show this form of it, such as ir-opt (lower FILE names them)")
    o.add_argument("--pass", dest="step", type=int, help="with --form: as it was after this pass, by number")
    o.add_argument("--target", help="with --form: as for lower FILE")
    o.add_argument("--compiler", default="", help="with --form: as for lower FILE")
    o.add_argument("--flags", default="-O3", help="with --form: as for lower FILE, written --flags=-O2")
    o.add_argument("--tt", action="store_true", help="in the Tenstorrent explorer instead")
    o.add_argument("--amd", action="store_true", help="in the AMD GPU explorer instead, as .cl and .hip files are anyway")
    sub.add_parser("start", help="start it in the background and print where it is")
    st = sub.add_parser("status")
    st.add_argument("--json", action="store_true", help="for other programs: {running, url, pages, names, about, outdated}")
    sub.add_parser("stop")
    sub.add_parser("restart", help="stop it and start it again, on the same port, after an update")


def do(args) -> int:
    pid = running()
    if args.verb == "open":
        try:
            source = Path(args.file).read_text()
        except (OSError, UnicodeDecodeError) as err:
            raise SystemExit(str(err)) from err
        state = ensure(args.port)
        got = ask("draft", {"name": Path(args.file).name, "source": source})
        if not got:
            raise SystemExit("The explorer stopped answering.")
        page = "tt" if args.tt else "amd" if args.amd or args.file.endswith((".cl", ".hip")) else "cpu"
        url = f"http://127.0.0.1:{state['port']}/{page}/#d={got[1]['id']}"
        if args.form and page != "tt":
            import cli                                      # only this needs the compilers
            url += "&" + urllib.parse.urlencode(cli.amd_place(args) if page == "amd" else cli.place(args))
        print(url)
        say_outdated()
        if not args.no_browser:
            webbrowser.open(url)
        return 0
    if args.verb in ("start", "restart"):
        if args.verb == "restart" and pid:
            args.port = json.loads(STATE.read_text())["port"]
            halt(pid)
        print(f"http://127.0.0.1:{ensure(args.port)['port']}/cpu/")
        say_outdated()
        return 0
    url = f"http://127.0.0.1:{json.loads(STATE.read_text())['port']}" if pid else None
    recordings = recorded() if args.verb == "status" else []
    if args.verb == "status" and args.json:
        print(json.dumps({"recordings": recordings, "running": bool(pid), "url": url, "pages": PAGES, "names": {p["id"]: p["name"] for p in pages()}, "about": {p["id"]: p["about"] for p in pages()}, "outdated": bool(pid) and outdated()}))
        return 0
    for r in recordings:
        print(f"Recording {r['program']} for {(time.time() - r['since']) / 60:.0f} minutes. To end the recording only: python3 explorer.py record --stop {r['id']}")
    if not pid:
        print("Not running.")
        return 1 if args.verb == "status" else 0
    if args.verb == "stop":
        halt(pid)
        print("Stopped.")
        return 0
    print(f"Running: {url}/cpu/")
    say_outdated()
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="explorer.py")
    options(parser)
    add(parser.add_subparsers(dest="verb"))
    return do(parser.parse_args(argv))
