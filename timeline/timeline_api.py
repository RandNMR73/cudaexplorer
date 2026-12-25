"""The timeline page's calls. The last few timelines stay open here, so a click on a wait needs no second reading of the file."""
from __future__ import annotations

import base64
import binascii
import collections
import importlib.util
import secrets
import sys
import tempfile
import threading
from pathlib import Path

import timeline_view as view
from timeline_view import ROOT, Refused, View

PLANTED = ROOT / "perf/backends/trace/planted"
EXAMPLES = {            # id: (file, title, what it shows, whether it is made up)
    "layers": (PLANTED / "layers.txt", "Twelve layers with a barrier after each", "In each layer another SM is slow, and the others wait for it", True),
    "gate": (PLANTED / "gate.txt", "One slow load that everyone waits for", "One worker holds up all the others", True),
    "hub": (PLANTED / "hub.json", "Everyone waits for one SM", "The same block releases the others again and again", True),
    "heavy": (PLANTED / "heavy.txt", "One SM with too much work", "The run lasts until its last SM is done", True),
    "stairs": (PLANTED / "stairs.json", "Work shared out unevenly", "Each SM has a little more to do than the one before", True),
    "gemm": (ROOT / "perf/backends/trace/tests/ikp_gemm_part.json.gz", "Part of a matrix multiply", "A real recording, from Intra-Kernel Profiler's own project; only some blocks were kept", False)}
OPEN: collections.OrderedDict = collections.OrderedDict()
LOCK = threading.Lock()


def keep(v: View, ident=None) -> dict:
    ident = ident or secrets.token_urlsafe(6)
    with LOCK:
        OPEN[ident] = v
        OPEN.move_to_end(ident)
        while len(OPEN) > 8:
            OPEN.popitem(last=False)
    return {"id": ident, **v.page()}


def history():
    """perf/cli.py, by its file: the server has other modules called cli."""
    if "timeline_history" not in sys.modules:
        spec = importlib.util.spec_from_file_location("timeline_history", ROOT / "perf/cli.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sys.modules["timeline_history"] = mod
    return sys.modules["timeline_history"]


def state(_):
    rows = []
    for k in history().saved():
        spans = k["record"].get("spans") or []
        if len(spans) > 1:
            rows.append({"id": k["id"], "file": Path(k["record"]["subject"]["file"]).name, "function": k["record"]["subject"]["function"], "backend": k["record"]["backend"],
                         "target": k["record"]["target"]["name"], "when": k["when"], "spans": len(spans), "ns": max(s["end"] for s in spans) * 1e9})
        if len(rows) == 30:
            break
    return {"examples": [{"id": k, "title": t, "what": w, "made": m} for k, (_, t, w, m) in EXAMPLES.items()], "records": rows}


def opened(body):
    """{id} of one that is open, {example}, {record}, {path} of a file here, or {files: [{name, data}]} in base64, where a summary may come along."""
    if body.get("id"):
        with LOCK:
            v = OPEN.get(str(body["id"]))
        if not v:
            raise Refused("This timeline is no longer open. Open its file again.")
        return keep(v, str(body["id"]))
    if body.get("example"):
        if body["example"] not in EXAMPLES:
            raise Refused("There is no such example.")
        file, title, _, made = EXAMPLES[body["example"]]
        v = view.open_file(file, made)
        v.title = title
        return keep(v)
    if body.get("record"):
        cli = history()
        try:
            answer = cli.find(str(body["record"]))
            return {**keep(view.open_record(answer)), "closer": [c for c in cli.closer(answer) if c["page"]]}
        except cli.Refused as err:
            raise Refused(str(err)) from None
    if body.get("path"):
        file = Path(str(body["path"]))
        if not file.is_file():
            raise Refused(f"There is no file {file}.")
        return keep(view.open_file(file))
    files = body.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= 2:
        raise Refused("Open one timeline, or an Intra-Kernel Profiler trace together with its _summary.json.")
    with tempfile.TemporaryDirectory() as d:
        paths = []
        for f in files:
            name = Path(str(f.get("name", ""))).name or "timeline"
            try:
                data = base64.b64decode(f["data"], validate=True)
            except (KeyError, TypeError, binascii.Error):
                raise Refused("The file didn't arrive whole. Open it again.") from None
            paths.append(Path(d) / name)
            paths[-1].write_bytes(data)
        main = [p for p in paths if not p.name.endswith("_summary.json")]
        if len(main) != 1:
            raise Refused("A _summary.json has no timeline of its own. Open it together with the trace it belongs to." if not main else "Open one timeline at a time.")
        return keep(view.open_file(main[0]))


def wait(body):
    """What probably ended one wait."""
    with LOCK:
        v = OPEN.get(str(body.get("id")))
    if not v:
        raise Refused("This timeline is no longer open. Open its file again.")
    return v.wait(*v.piece(body.get("worker"), body.get("piece")))


API = {"state": state, "open": opened, "wait": wait}
