"""The stages: one folder each in chip/stages, found by looking. Nothing here names any of them. docs/CHIP_STAGES.md says how to write one, and
`python3 explorer.py chip stages --check` what is still wrong with it.

This file finds a stage's tool, runs the stage on a design, holds what it returns to the rules, and keeps the newest result of each stage of each design."""
from __future__ import annotations

import atexit
import fcntl
import importlib.util
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import Refused, asks, past
from .folder import Folder, home

OWN = Path.home() / ".local/share/chip-tools"                            # tools that no package manager has are put here
STAGES = Path(os.environ.get("CHIP_STAGES") or Path(__file__).resolve().parents[1] / "stages")          # the tests have some of their own
MUST = {"TITLE": str, "ORDER": int, "TOOL": str, "SHOWS": str}
RUNS = {"PROVES": str, "PROVES_NOT": str}                               # needed too once the stage can run
SOURCES = {"counted", "simulated", "proven", "estimated"}
LEVELS = ("error", "warning", "info")
MOST_SAID = 4_000_000                # what is kept of a tool's words
MOST_WRITTEN = 200_000_000           # a tool that never stops talking would fill the disk: it is ended here


@dataclass
class Tool:
    """Something a stage needs on this computer. `path` is None when it isn't here, and `get` says how to get it."""
    name: str
    path: str | None
    version: str = ""
    get: str = ""


def program(name, get="", version=("--version",), also=()) -> Tool:
    """A tool that is a command: looked for in `also`, on the PATH, in OWN/bin, and where Homebrew puts things."""
    path = next((str(p) for p in (*also, shutil.which(name), OWN / "bin" / name, f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}") if p and os.access(p, os.X_OK)), None)
    said = ""
    if path and version:
        try:
            got = subprocess.run([path, *version], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
            said = next(iter((got.stdout or got.stderr).strip().splitlines()), "")[:120]
        except (OSError, subprocess.TimeoutExpired):
            said = ""
    return Tool(name, path, said, get)


class Stage:
    """A loaded stage.py. A broken one has `fault` and can't run; it stops no other."""

    def __init__(self, folder):
        self.id, self.folder, self.fault, self.module = folder.name, folder, "", None
        name = f"chip_stage_{self.id}"
        try:
            spec = importlib.util.spec_from_file_location(name, folder / "stage.py", submodule_search_locations=[str(folder)])
            self.module = importlib.util.module_from_spec(spec)
            sys.modules[name] = self.module
            spec.loader.exec_module(self.module)
            found = faults(self)
            self.fault = f"chip/stages/{self.id}/stage.py needs work: {'; '.join(found)}." if found else ""
        except Exception as err:                                        # noqa: BLE001  whatever it is, the other stages go on
            self.fault = f"chip/stages/{self.id}/stage.py doesn't load: {type(err).__name__}: {err}"
        self.order = getattr(self.module, "ORDER", 999) if not self.fault else 999

    def get(self, field, default=None):
        return getattr(self.module, field, default)

    def tools(self) -> list[Tool]:
        key = (self.id, int(time.monotonic() // 30))                    # asking a tool for its version takes a moment, and one may be installed meanwhile
        if key not in _tools:
            _tools[key] = self.module.tools()
            for old in [k for k in list(_tools) if k[1] < key[1] - 1]:
                _tools.pop(old, None)
        return _tools[key]

    def described(self) -> dict:
        if self.fault:
            return {"id": self.id, "title": self.id, "tool": "", "shows": "", "ready": False, "why": self.fault, "tools": [], "view": False, "runs_code": False, "options": {}}
        tools = self.tools()
        missing = [t for t in tools if not t.path]
        why = ""
        if missing:
            why = f"Needs {self.get('TOOL')}. Not on this computer: {', '.join(t.name for t in missing)}."
        elif not self.get("run"):
            why = f"This stage isn't written yet. What it needs is on this computer: {', '.join(t.name for t in tools)}."
        return {"id": self.id, "title": self.get("TITLE"), "tool": self.get("TOOL"), "shows": self.get("SHOWS"), "proves": self.get("PROVES", ""), "proves_not": self.get("PROVES_NOT", ""),
                "ready": not why, "why": why, "tools": [vars(t) for t in tools], "view": (self.folder / "view.js").is_file(), "runs_code": bool(self.get("RUNS_CODE")), "options": self.get("OPTIONS", {})}


_tools: dict = {}


def faults(stage) -> list[str]:
    """What is wrong with a stage's description, in words. No tool runs."""
    m, out = stage.module, []
    for table, needed in ((MUST, True), (RUNS, callable(getattr(m, "run", None)))):
        for k, t in table.items():
            v = getattr(m, k, None)
            if needed and (not isinstance(v, t) or not v):
                out.append(f"{k} is missing or isn't {'a whole number' if t is int else 'text'}")
    if not re.fullmatch(r"[a-z][a-z0-9_]*", stage.id):
        out.append("the folder's name should be small letters, digits and _")
    if not callable(getattr(m, "tools", None)):
        out.append("tools() is missing: it returns a list of Tool, one for each thing the stage needs")
    for k, o in getattr(m, "OPTIONS", {}).items():
        if not isinstance(o, dict) or not o.get("about") or "default" not in o:
            out.append(f"OPTIONS.{k} needs a default, and about, what it changes")
    return out


def every() -> list[Stage]:
    """All stages in their order. Loaded again when a file of theirs changes, so that one can be written while the explorer runs."""
    out = []
    for f in sorted(STAGES.glob("*/stage.py")):
        when = max(p.stat().st_mtime_ns for p in f.parent.glob("*.py"))
        if f.parent.name not in _loaded or _loaded[f.parent.name][0] != when:
            for k in [k for k in sys.modules if k.startswith(f"chip_stage_{f.parent.name}.")]:
                del sys.modules[k]
            _loaded[f.parent.name] = (when, Stage(f.parent))
        out.append(_loaded[f.parent.name][1])
    return sorted(out, key=lambda s: (s.order, s.id))


_loaded: dict = {}


def find(ident) -> Stage:
    got = {s.id: s for s in every()}
    if ident not in got:
        raise Refused(f"There is no stage {ident}. There are: {', '.join(got)}.")
    return got[ident]


# --- what a stage returns

def held_to(result, design, out) -> dict:
    """The result as it is kept, or ValueError with every rule it breaks: a stage may not say more than it knows."""
    bad = []
    if not isinstance(result, dict):
        raise ValueError("run() must return a dict")
    for k in set(result) - {"status", "answer", "messages", "numbers", "tables", "views", "outputs", "printed", "caveats", "data"}:
        bad.append(f"{k} is not a field of a result")
    if result.get("status") not in ("pass", "fail", "unknown"):
        bad.append("status must be pass, fail or unknown")
    if not isinstance(result.get("answer"), str) or not result.get("answer"):
        bad.append("answer is missing: one sentence with what was found")
    messages = []
    for m in result.get("messages", []):
        if m.get("level") not in LEVELS or not m.get("text"):
            bad.append(f"a message needs text, and a level out of {', '.join(LEVELS)}")
            continue
        file, line = m.get("file"), m.get("line")
        if file:
            full = Path(design.path, file).resolve()
            file = str(full.relative_to(design.path)) if full.is_relative_to(design.path) else str(full)
        messages.append({"level": m["level"], "file": file or None, "line": line, "column": m.get("column"), "code": m.get("code"), "text": m["text"],
                         "inside": bool(file) and not file.startswith("/"), **{k: m[k] for k in ("cycle", "time", "more", "help") if m.get(k) is not None}})
    for n in result.get("numbers", []):
        if not isinstance(n.get("value"), (int, float, str)) or not n.get("name"):
            bad.append("a number needs a name and a value. Leave out one that isn't known")
        if n.get("source") not in SOURCES:
            bad.append(f"{n.get('name')}: source must be one of {', '.join(sorted(SOURCES))}")
        if n.get("source") == "estimated" and not n.get("basis"):
            bad.append(f"{n.get('name')}: an estimate needs a basis: the process, the tool with its version, and the corner")
    for t in result.get("tables", []):
        if not t.get("title") or not t.get("columns") or not all(isinstance(r, list) and len(r) == len(t["columns"]) for r in t.get("rows", [])):
            bad.append("a table needs a title, columns, and rows as long as its columns")
        if t.get("source") not in SOURCES or t["source"] == "estimated" and not t.get("basis"):
            bad.append(f"the table {t.get('title')} needs a source, and an estimate its basis")
    for v in result.get("views", []):
        if not v.get("title") or not re.match(r"/[a-z]", str(v.get("href"))):
            bad.append("a view needs a title, and an href to a page of this explorer")
    for o in result.get("outputs", []):
        file = (out / str(o.get("file"))).resolve()
        if not o.get("about") or not file.is_relative_to(out.resolve()) or not file.is_file():
            bad.append(f"the output {o.get('file')} should be a file in job.out, with about, what it is")
    if bad:
        raise ValueError("; ".join(dict.fromkeys(bad)))
    return {**{"numbers": [], "tables": [], "views": [], "outputs": [], "printed": "", "caveats": []}, **result, "messages": messages}


# --- a run

class Stopped(Exception):
    pass


class Job:
    """What run(job) is given.

    design    the Folder: path, top, sources(), includes(), parameters, defines, clock, reset, reset_low, bench_files, bench_top, program
    out       an empty folder for files. Those named in the result's `outputs` can be read by the page and by later stages
    settings  chip.json's stages.<id>, or {}
    options   the stage's OPTIONS with what was asked for this run
    """

    def __init__(self, stage, design, out, options):
        self.stage, self.design, self.out, self.options = stage, design, out, options
        self.settings = design.settings.get("stages", {}).get(stage.id, {})
        self.said, self.commands, self.process, self.stopped = "Starting…", [], None, False

    def say(self, text):
        """What is being done now, for whoever waits."""
        self.said = str(text)[:300]

    def tool(self, name) -> str:
        return next(t.path for t in self.stage.tools() if t.name == name)

    def call(self, cmd, seconds=600, cwd=None, env=None):
        """Run a tool to its end: (exit code, everything it said). It is ended with all it started when the person stops the run, or after `seconds`: the code is then None."""
        cmd = [str(c) for c in cmd]
        self.commands.append(cmd)
        with tempfile.TemporaryFile() as said:
            if self.stopped:
                raise Stopped
            self.process = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=said, stderr=subprocess.STDOUT, cwd=cwd or self.out, env={**os.environ, **(env or {})}, start_new_session=True)
            ends, code = time.monotonic() + seconds, None
            try:
                while time.monotonic() < ends and not self.stopped:
                    try:
                        code = self.process.wait(0.2)
                        break
                    except subprocess.TimeoutExpired:
                        if os.fstat(said.fileno()).st_size > MOST_WRITTEN:
                            break
            finally:
                self.end()
            if self.stopped:
                raise Stopped
            size = said.seek(0, 2)
            said.seek(0)
            head = said.read(MOST_SAID)
            if size > MOST_SAID:
                said.seek(-MOST_SAID // 8, 2)
                head += b"\n[ ... ]\n" + said.read()
            return code, head.decode("utf-8", "replace")

    def end(self):
        p = self.process
        if p and p.returncode is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            p.wait()

    def earlier(self, stage) -> tuple[dict, Path]:
        """What another stage found for these same files, and the folder of its outputs. Refused, with what to do, when it hasn't run or the files changed since."""
        s, got = find(stage), kept(self.design, stage)
        if not got or got["stale"]:
            raise Refused(f"Run {s.get('TITLE')} first" + (": the files have changed since its last run." if got else ": this stage goes on from what it makes."), asks(stage=stage))
        if got["status"] == "fail":
            raise Refused(f"{s.get('TITLE')} failed, so there is nothing to go on from. Fix that first.", {**asks(stage=stage), "look": True})
        return got, place(self.design, stage)


def place(design, stage) -> Path:
    return home() / "results" / design.key / stage


def kept(design, stage) -> dict | None:
    """A stage's newest result for a design. `stale` when the files have changed since."""
    try:
        got = json.loads((place(design, stage) / "result.json").read_text())
    except (OSError, ValueError):
        return None
    return {**got, "stale": got["digest"] != design.digest()}


def named(stage, option) -> str:
    """An option as the page calls it."""
    return stage.get("OPTIONS", {}).get(option, {}).get("label") or option


def options_for(stage, asked) -> dict:
    known = stage.get("OPTIONS", {})
    out = {k: o["default"] for k, o in known.items()}
    for k, v in (asked or {}).items():
        if k not in known:
            raise Refused(f"{stage.get('TITLE')} has no option {k}." + (f" It has: {', '.join(known)}." if known else ""))
        kind = type(known[k]["default"])
        try:
            v = v if isinstance(v, kind) and not isinstance(v, bool) or kind is bool and isinstance(v, bool) else {"true": True, "false": False}[str(v).lower()] if kind is bool else kind(v)
        except (ValueError, KeyError, TypeError):
            raise Refused(f"{named(stage, k)} can't be {v!r}.", asks(k)) from None
        if known[k].get("values") and v not in known[k]["values"]:
            raise Refused(f"{named(stage, k)} can't be {v}. It can be: {', '.join(map(str, known[k]['values']))}.", asks(k))
        out[k] = v
    return out


def prepare(ident, design, asked=None) -> tuple:
    stage = find(ident)
    is_now = stage.described()
    if not is_now["ready"]:
        raise Refused(f"{stage.get('TITLE') or ident}: {is_now['why']}" + (f" It would show {is_now['shows'][0].lower() + is_now['shows'][1:]}" if is_now["shows"] else ""))
    return stage, options_for(stage, asked)


def run(ident, design: Folder, asked=None, job_made=lambda job: None, note="") -> dict:
    """Run a stage now, keep its result in place of the last one, and return it. What it is compared by later is kept too (past.py)."""
    stage, options = prepare(ident, design, asked)
    final = place(design, ident)
    final.parent.mkdir(parents=True, exist_ok=True)
    with open(final.parent / f".{ident}.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused(f"{stage.get('TITLE')} is already running on {design.title}.") from None
        for old in final.parent.glob(f".{ident}-*"):                    # left by a run that was killed: nobody else can be using it, since the lock is ours
            shutil.rmtree(old, ignore_errors=True)
        out = Path(tempfile.mkdtemp(prefix=f".{ident}-", dir=final.parent)).resolve()
        job = Job(stage, design, out, options)
        _jobs.add(job)
        job_made(job)
        try:
            contents, began = design.contents(), time.time()
            digest = design.digest(contents)
            got = stage.module.run(job)
            try:
                got = held_to(got, design, out)
            except ValueError as err:
                raise RuntimeError(f"chip/stages/{ident}: {err}") from err
            got.update({"stage": ident, "title": stage.get("TITLE"), "design": design.key, "path": str(design.path), "digest": digest, "options": options, "note": note, "run": (past.numbers_of(final) or [0])[-1] + 1, "when": began,
                        "seconds": round(time.time() - began, 1), "made_with": [{"tool": t.name, "version": t.version} for t in stage.tools()],
                        "commands": [[c.replace(str(out), str(final)) for c in cmd] for cmd in job.commands],
                        "proves": stage.get("PROVES"), "proves_not": stage.get("PROVES_NOT")})
            (out / "result.json").write_text(json.dumps(got))
            old = final.parent / f".{ident}-old"
            if final.exists():
                os.replace(final, old)
            os.replace(out, final)
            shutil.rmtree(old, ignore_errors=True)
            try:
                past.keep(final, got, contents)
            except OSError as err:                                      # the result itself is in place
                print(f"chip stage {ident}: this run wasn't kept for comparing: {err}", file=sys.stderr, flush=True)
        finally:
            _jobs.discard(job)
            job.end()
            shutil.rmtree(out, ignore_errors=True)
        return {**got, "stale": digest != Folder(design.path).digest()}


_jobs: set = set()
atexit.register(lambda: [setattr(j, "stopped", True) or j.end() for j in list(_jobs)])


def output(design, stage, name) -> Path:
    """A file that a stage's result names. No other file of its folder can be asked for."""
    got = kept(design, find(stage).id)
    if not got or name not in [o["file"] for o in got["outputs"]]:
        raise Refused(f"{stage} has no output {name}.")
    return place(design, stage) / name


# --- runs the page starts, looks in on, and may stop

RUNNING: dict = {}
LOCK = threading.Lock()


def start(ident, design, asked=None) -> str:
    prepare(ident, design, asked)
    key = secrets.token_urlsafe(8)
    entry = {"state": "running", "job": None, "began": time.time(), "stage": ident, "design": design.key, "stop": False}
    with LOCK:
        if any(e["state"] == "running" and (e["stage"], e["design"]) == (ident, design.key) for e in RUNNING.values()):
            raise Refused(f"{find(ident).get('TITLE')} is already running on {design.title}.")
        for old in [k for k, e in RUNNING.items() if e["state"] != "running"][:-20]:
            del RUNNING[old]
        RUNNING[key] = entry

    def made(job):
        entry["job"], job.stopped = job, entry["stop"]

    def go():
        try:
            entry["result"], state = run(ident, design, asked, made), "done"
        except Stopped:
            state = "stopped"
        except Refused as err:
            entry["error"], entry["ask"], state = err.plain, err.ask, "refused"
        except Exception as err:                                        # noqa: BLE001  the page is told, and the log has the rest
            print(f"chip stage {ident}: {type(err).__name__}: {err}", file=sys.stderr, flush=True)
            entry["error"], state = "This stage hit a bug. The explorer's log has the details.", "refused"
        entry["state"] = state                                          # last: whoever sees it finds the rest in place
    threading.Thread(target=go, daemon=True).start()
    return key


def look(key) -> dict:
    e = RUNNING.get(key)
    if not e:
        raise Refused("That run is gone. Run the stage again.")
    return {"state": e["state"], "said": e["job"].said if e["job"] else "Starting…", "seconds": round(time.time() - e["began"], 1), **{k: e[k] for k in ("result", "error", "ask") if e.get(k)}}


def stop(key) -> dict:
    e = RUNNING.get(key)
    if e:
        e["stop"] = True
        if e["job"]:
            e["job"].stopped = True
    return {}


def running(design) -> dict:
    return {e["stage"]: k for k, e in list(RUNNING.items()) if e["state"] == "running" and e["design"] == design.key}
