"""The answers of the data views kept on this computer, their examples, and the page's calls."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE))
sys.path.append(str(HERE.parent / "launch"))
import layout_arrays  # noqa: E402
import layout_gpu  # noqa: E402
import layout_loop  # noqa: E402
import layout_run  # noqa: E402
import layout_shapes  # noqa: E402
from layout_shapes import SOURCES, Refused  # noqa: E402

PLANTED = HERE / "planted"
EXAMPLES = {            # id: (file or launch, title, what it shows)
    "lookup": ("lookup.c", "One hot field beside cold ones", "Scores looked up in no order, each in a record of 96 bytes"),
    "counters": ("counters.c", "Two counts on one cache line", "Two threads take the line from each other"),
    "column": ("column.c", "A table walked down its columns", "Each step is a row further, so each value costs a line"),
    "together": ("together.c", "Fields that are used together", "Splitting would make it slower, and the tool says so"),
    "letters": ("letters.cpp", "One slot for each thread, in a vector", "The slots are neighbours on one line"),
    "points": ("points.rs", "A Rust vector of points", "One field of six is read"),
    "table": ("table.py", "NumPy arrays walked across their order", "Records, a column, and the copies made"),
    "particles": ("launch:particles", "One field of a struct, on a GPU", "A recorded launch on an NVIDIA L4")}
FLAG = re.compile(r"-(O\w*|std=[\w+]+|D\w+(=[\w.\"'-]*)?|f[\w=-]+|m[\w=.+-]+|W[\w=-]*|l\w+|pthread|C[\w=-]+)$")
KEPT = 40
LOCK = threading.Lock()                     # one recording at a time


def folder():
    return layout_run.STORE / "layout/answers"


def keep(doc):
    """Saved, so that the page can show what the command found. The id."""
    data = json.dumps(doc, separators=(",", ":"))
    ident = f"{doc['kind']}-{hashlib.sha256(data.encode()).hexdigest()[:10]}"
    folder().mkdir(parents=True, exist_ok=True)
    tmp = folder() / f".{ident}.{os.getpid()}.{threading.get_ident()}"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(json.dumps({"id": ident, "when": time.time(), "doc": doc}, separators=(",", ":")))
    os.replace(tmp, folder() / f"{ident}.json")
    for old in sorted(folder().glob("*.json"), key=lambda f: -f.stat().st_mtime)[KEPT:]:
        old.unlink(missing_ok=True)
    return ident


def saved(ident):
    f = folder() / f"{ident}.json"
    if not re.fullmatch(r"[a-z]+-[0-9a-f]{10}", str(ident)) or not f.is_file():
        raise Refused("That answer is no longer kept here. Ask for it again.")
    return json.loads(f.read_text())["doc"]


def kept():
    out = []
    for f in sorted(folder().glob("*.json"), key=lambda f: -f.stat().st_mtime) if folder().is_dir() else ():
        try:
            d = json.loads(f.read_text())
            out.append({"id": d["id"], "when": d["when"], "kind": d["doc"]["kind"], "title": title(d["doc"])})
        except (ValueError, KeyError, OSError):
            continue
    return out


def title(doc):
    if doc["kind"] == "loop":
        return f"The loop at {doc['file']}:{doc['line']}"
    name = ", ".join(doc["files"]) if "files" in doc else f"{doc['file']}:{doc['function']}"
    return name + (": its structs" if doc["kind"] == "layout" else "")


def answer(files, args=(), flags=(), **more):
    """The view that fits what is given: a program, a Python script or a recorded launch."""
    first = str(files[0])
    more = {k: v for k, v in more.items() if v is not None}
    if first.startswith("launch:") or Path(first).suffix in (".json", ".gz") or not Path(first).suffix and not Path(first).exists():
        import launch_api
        import launch_view
        try:
            name = first.removeprefix("launch:") if hasattr(first, "removeprefix") else re.sub("^launch:", "", first)
            run = launch_api.sourced(launch_view.load(Path(name).read_bytes(), Path(name).name)) if Path(name).is_file() else launch_api.get(launch_api.named(name))
            return layout_gpu.launch(run)
        except launch_view.Refused as e:
            raise Refused(str(e)) from None
    if Path(first).suffix == ".py":
        return layout_arrays.arrays(first, args, **{k: v for k, v in more.items() if k == "seconds"})
    if Path(first).suffix not in SOURCES:
        raise Refused(f"{Path(first).name}: give C, C++, Rust or Swift source, a Python script, or a recorded launch (.json or .json.gz).")
    return layout_run.use(files, args, flags, **more)


def words(body, name):
    try:
        return shlex.split(str(body.get(name) or ""))
    except ValueError:
        raise Refused(f"The {name} can't be read: a quote isn't closed.") from None


def asked(body):
    """(files, args, flags) of a call from the page."""
    if body.get("example"):
        if body["example"] not in EXAMPLES:
            raise Refused("There is no such example.")
        f = EXAMPLES[body["example"]][0]
        return [f if f.startswith("launch:") else str(PLANTED / f)], [], []
    files, flags = words(body, "files"), words(body, "flags")
    if not files:
        raise Refused("Say which file.")
    for f in files:
        if not Path(f).expanduser().is_absolute():
            raise Refused(f"Give the whole path of {f}, from the first /.")
    for f in flags:
        if not FLAG.match(f):
            raise Refused(f"“{f}” isn't allowed here. Use -O, -std, -D, -f, -m, -l and -W flags, or the command `python3 explorer.py data`.")
    return [str(Path(f).expanduser()) for f in files], words(body, "args"), flags


def with_source(doc):
    """The lines of source an answer names, for the page: {file: {line: text}}."""
    out = {}
    for p in doc.get("paths") or [s["file"] for s in doc.get("structs", []) if s.get("file")]:
        p = Path(p)
        try:
            if p.name not in out and p.is_file() and p.stat().st_size < 1 << 20:
                out[p.name] = p.read_text(errors="replace").splitlines()
        except OSError:
            continue
    return {**doc, "source_lines": {k: v for k, v in out.items() if len(v) <= 5000}}


def state(_):
    return {"examples": [{"id": k, "title": t, "what": w} for k, (_, t, w) in EXAMPLES.items()], "kept": kept()}


def api_open(body):
    return {"id": body.get("id"), "title": title(saved(body.get("id"))), "doc": with_source(saved(body.get("id")))}


def api_run(body):
    files, args, flags = asked(body)
    what = body.get("what") or "data"
    with LOCK:
        if what == "structs":
            doc = layout_shapes.shapes(files, flags)
        elif what == "loop":
            if not isinstance(body.get("line"), int):
                raise Refused("Say at which line the loop begins.")
            doc = layout_loop.loop(files, body["line"], args, flags)
        else:
            doc = answer(files, args, flags)
    return {"id": keep(doc), "title": title(doc), "doc": with_source(doc)}


API = {"state": state, "open": api_open, "run": api_run}
