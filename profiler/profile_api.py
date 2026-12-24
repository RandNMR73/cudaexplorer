"""The program profiler page's calls. Only `run` starts anything, and cpu/server.py lets it through only as profile_run.py says."""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import profile_run as run
import profile_view as view
from profile_run import Refused

ROOT = Path(__file__).resolve().parents[1]
BIGGEST = 2_000_000
MOST = 200                                  # answers in the list
ROWS: dict = {}                             # file name -> its row. A saved answer never changes
HARDWARE: dict = {}
LOCK = threading.Lock()


def history():
    """perf/cli.py, by its file: the server has other modules called cli."""
    if "profile_history" not in sys.modules:
        spec = importlib.util.spec_from_file_location("profile_history", ROOT / "perf/cli.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sys.modules["profile_history"] = mod
    return sys.modules["profile_history"]


def attempts():
    """perf/attempts.py ranks what to do next and keeps what was tried. None where it isn't there."""
    history()                               # puts perf/ on the path
    return importlib.import_module("attempts") if (ROOT / "perf/attempts.py").is_file() else None


def kept(ident) -> dict:
    cli = history()
    if not isinstance(ident, str) or not ident:
        raise Refused("Name a saved answer.")
    try:
        return cli.find(ident)
    except cli.Refused as err:
        raise Refused(str(err)) from None


def rows() -> tuple[list, int]:
    """The saved answers, the newest first, and how many there are."""
    cli, out = history(), []
    files = sorted(cli.folder().glob("*.json"), key=lambda f: f.name, reverse=True)
    for f in files[:MOST]:
        if str(f) not in ROWS:
            k = cli.read(f)
            ROWS[str(f)] = k and {"id": k["id"], "when": k["when"], "title": view.title(k), "program": view.is_program(k), "backend": k["record"]["backend"],
                                  "target": k["record"]["target"]["name"], "metric": k["record"]["metric"], "main": view.LABELS.get(cli.record.main_cause(k["record"])),
                                  "unsure": k["record"]["target"].get("reliable") is False or bool(view.busy(k["record"])), "same": json.dumps([cli.subject(k), k["request"].get("command"), k["request"].get("folder")])}
        if ROWS[str(f)]:
            out.append(ROWS[str(f)])
    return sorted(out, key=lambda r: -r["when"]), len(files)


def state(_):
    got, many = rows()
    return {"answers": got, "many": many, "home": str(Path.home()), "labels": view.LABELS, "job": run.NOW[0].public() if run.NOW else None}


def of_the_same(k) -> list[dict]:
    """The newest answers about the same function or command, this one among them."""
    all_rows = rows()[0]
    mine = next((r["same"] for r in all_rows if r["id"] == k["id"]), None)
    others = [kept(r["id"]) for r in all_rows if r["same"] == mine and r["id"] != k["id"]][:20] if mine else []
    return sorted([k, *others], key=lambda x: -x["when"])


def opened(body):
    k = kept(body.get("id"))
    others, more = of_the_same(k), attempts()
    before = next((x for x in others if x["when"] < k["when"]), None)
    return {**view.page(k), "since": view.change(history(), before, k, others) if before else None,
            "next": more.steps(k) if more else None, "limits": more.limits(k["record"]) if more else None, "goals": more.for_record(k) if more else None}


def compared(body):
    a, b = sorted((kept(body.get("a")), kept(body.get("b"))), key=lambda k: k["when"])
    return view.change(history(), a, b, list({x["id"]: x for x in of_the_same(a) + of_the_same(b)}.values()))


def source(body):
    """One file the answer names, with whether it is still the one that ran. No other file is read."""
    k, name = kept(body.get("id")), body.get("file")
    if name not in view.files_of(k):
        raise Refused("This answer doesn't name that file.")
    path = view.where_is(name, k)
    if not path.is_absolute():
        raise Refused(f"The answer names {name} without its folder, so the file can't be found.")
    try:
        if not path.is_file():
            raise OSError
        info = path.stat()
        data = path.read_bytes() if info.st_size <= BIGGEST else b""
    except OSError:
        raise Refused(f"{path} is gone, or can't be read.") from None
    if info.st_size > BIGGEST or b"\0" in data[:4096]:
        raise Refused(f"{path.name} is {'too large to show' if info.st_size > BIGGEST else 'not text'}.")
    whole = k["request"].get("file")
    changed = hashlib.sha256(data).hexdigest() != k.get("file_sha256") if whole and not view.is_program(k) and path == Path(whole) else info.st_mtime > k["when"]
    return {"file": str(path), "name": path.name, "changed": changed, "text": data.decode("utf-8", "replace"), "opens": view.OPENS.get(path.suffix.lower())}


def hardware() -> list:
    """What can run a program here. Asked in a process of its own: it loads every backend, which this server doesn't need."""
    with LOCK:
        if not HARDWARE or time.time() - HARDWARE["when"] > 300:
            got = subprocess.run([sys.executable, str(run.CLI), "hardware", "--json"], env=run.environment(), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
            try:
                HARDWARE.update(when=time.time(), rows=json.loads(got.stdout))
            except ValueError:
                raise Refused(f"The profiler can't say what it runs on: {got.stderr.strip()[-300:]}") from None
        return HARDWARE["rows"]


def programs(_):
    return {"hardware": [{**{k: r[k] for k in ("name", "title", "ready", "cost", "once", "runs")}, "recorded": any(t["id"] == "recorded" for t in r["targets"])} for r in hardware() if r["programs"]]}


def planned(body):
    got = run.plan(body, hardware())
    return {k: v for k, v in got.items() if k != "argv"}


def started(body):
    p = run.plan(body, hardware())
    if (body.get("program"), body.get("times")) != (p["program"], p["times"]):          # what the page showed is what runs
        raise Refused("This isn't what the page showed. Look at the command again, then click Run.")
    return run.start(p).public()


def job(body):
    return run.current(body.get("id")).public()


def stopped(body):
    j = run.current(body.get("id"))
    j.stop()
    return j.public()


started.guarded = stopped.guarded = True
API = {"state": state, "open": opened, "compare": compared, "source": source, "programs": programs, "plan": planned, "run": started, "job": job, "stop": stopped}
