"""The recorded launches kept on this computer, which of them are about the same kernel as a saved answer, and the page's calls."""
from __future__ import annotations

import base64
import binascii
import collections
import gzip
import hashlib
import importlib.util
import json
import os
import re
import sys
import threading
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent))
import launch_view as view  # noqa: E402
from launch_view import ROOT, Refused  # noqa: E402

HERE = Path(__file__).resolve().parent
PLANTED = ROOT / "perf/backends/cuda/planted"
EXAMPLES = {            # id: (file, title, what it shows)
    "choose": (HERE / "examples/choose.json.gz", "Four filters behind a switch", "Three of four lanes are off in each loop. Recorded on an L4, 2026-12-23"),
    "particles": (HERE / "examples/particles.json.gz", "One field of a large struct", "Each load fetches 8 times what it uses. Recorded on an L4, 2026-12-23"),
    "blend": (HERE / "examples/blend.json.gz", "A blur with barriers", "Every view works on it, Slots too. Recorded on an L4, 2026-12-24"),
    "wide104": (HERE / "examples/wide104.json.gz", "104 values alive at once", "148 registers leave room for 8 of 48 warps. Recorded on an L4, 2026-12-23"),
    "gemm": (ROOT / "gpu/tests/sgemm_tiled.json", "A matrix multiply, never launched here", "Real compiled code with its scheduling, so only Units and Slots have anything to show")}
OPEN: collections.OrderedDict = collections.OrderedDict()
NAMES: dict = {}                    # what each kept file is called
LOCK = threading.Lock()


def folder() -> Path:
    """Beside the saved answers, by the same rule."""
    return Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer")) / "launches"


def keep(run) -> str:
    """Save a recording, so that answers about the same kernel lead to it, and give its id. The same recording twice is kept once."""
    data = json.dumps(run, sort_keys=True, separators=(",", ":")).encode()
    ident = f"{re.sub('[^0-9a-f]', '', str(run['digest'] or ''))[:12] or 'unknown'}-{hashlib.sha256(data).hexdigest()[:8]}"
    file = folder() / f"{ident}.json.gz"
    if not file.exists():
        folder().mkdir(parents=True, exist_ok=True)
        tmp = folder() / f".{ident}.{os.getpid()}.{threading.get_ident()}"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            f.write(gzip.compress(data, 6, mtime=0))
        os.replace(tmp, file)
    return ident


def example(ident):
    if ident not in EXAMPLES:
        raise Refused(f"There is no such example. There are: {', '.join(EXAMPLES)}.")
    file = EXAMPLES[ident][0]
    if ident != "gemm":
        return sourced(view.load(file.read_bytes(), file.name))
    d = json.loads(file.read_text(encoding="utf-8"))
    from_word = view.look().units.from_word
    return view.sound({"look": 1, "gpu": "L4", "file": "gemm.cu", "function": d["function"], "warps_a_block": 8, "rows": {k: [None, v] for k, v in d["rows"].items()},
                       "control": {k: from_word(w) for k, w in d["words"].items()},
                       "notes": ["This kernel was compiled but never launched here, so nothing about it is measured."]})


def sourced(run):
    """With the kernel's text, when a file here is exactly what was recorded."""
    file = PLANTED / Path(str(run["file"])).name
    if not run["source"] and file.is_file() and hashlib.sha256(file.read_bytes()).hexdigest() == run["digest"]:
        run["source"] = file.read_text(encoding="utf-8")
    return run


def get(key):
    """An open recording by `example=ID` or `launch=ID`. The last few stay in memory."""
    with LOCK:
        if key in OPEN:
            OPEN.move_to_end(key)
            return OPEN[key]
    how, _, ident = str(key).partition("=")
    if how == "example":
        run = example(ident)
    elif how == "launch" and re.fullmatch(r"[0-9a-z]+-[0-9a-f]{8}", ident):
        file = folder() / f"{ident}.json.gz"
        if not file.is_file():
            raise Refused("This recorded launch is no longer kept here. Open its file again.")
        run = sourced(view.load(file.read_bytes(), ident))
    else:
        raise Refused("Name a recorded launch: example=ID or launch=ID.")
    with LOCK:
        OPEN[key] = run
        while len(OPEN) > 6:
            OPEN.popitem(last=False)
    return run


def kept() -> list:
    """The recordings kept here, the newest first. One that can't be read is passed over. What a file holds never changes, so each is read once."""
    out = []
    for f in sorted(folder().glob("*.json.gz"), key=lambda f: -f.stat().st_mtime):
        if f not in NAMES:
            try:
                run = view.load(f.read_bytes(), f.name)
            except (Refused, OSError):
                continue
            NAMES[f] = {"key": "launch=" + f.name[:-8], "title": f"{run['file']}:{run['function']}", "gpu": run["gpu"], "made": run["made"]}
        out.append({**NAMES[f], "when": f.stat().st_mtime})
        if len(out) == 30:
            break
    return out


def same(a, b) -> bool:
    """Inputs as they were given: one tool writes a number where the other writes its text."""
    norm = lambda x: {str(k): json.dumps([str(y) for y in v] if isinstance(v, (list, tuple)) else str(v)) for k, v in x.items()} if isinstance(x, dict) else x  # noqa: E731
    return norm(a) == norm(b)


def matches(answer) -> list:
    """Recordings of the kernel a saved answer of `why` is about: the same source and function. {key, title, same_inputs, example}, the same inputs first."""
    rec = answer["record"]
    digest, function = rec["subject"].get("digest"), rec["subject"].get("function")
    if rec["backend"] != "cuda" or not digest or not function:
        return []
    keys = ["launch=" + f.name[:-8] for f in sorted(folder().glob(f"{str(digest)[:12]}-*.json.gz"), key=lambda f: -f.stat().st_mtime)]
    keys += ["example=" + k for k in EXAMPLES if k != "gemm"]
    out = []
    for key in keys:
        try:
            run = get(key)
        except (Refused, OSError):
            continue
        if run["digest"] == digest and run["function"] == function and str(run["gpu"]) in str(rec["target"]["name"]).split():
            out.append({"key": key, "title": f"{run['file']}:{run['function']}", "same_inputs": same(run["inputs"], rec["workload"]["inputs"]), "example": key.startswith("example=")})
    return sorted(out, key=lambda x: (not x["same_inputs"], x["example"]))


def closer(answer) -> list:
    """For `why` and the timeline page: what shows the same kernel more closely. [{text, command, page}]."""
    found = matches(answer)[:3]
    if found:
        return [{"text": "Another launch of the same kernel on the same card, " + ("with the same inputs" if x["same_inputs"] else "with other inputs") + ". It shows warps, lanes, addresses and registers",
                 "command": f"python3 explorer.py launch {x['key'].partition('=')[2]}", "page": f"/launch/#{x['key']}"} for x in found]
    file = answer["request"].get("file")
    if answer["record"]["backend"] == "cuda" and answer["record"]["subject"].get("function") and file:
        return [{"text": "No launch of this kernel is recorded yet. Recording one shows its warps, lanes, addresses and registers. It costs 2 to 4 cents and asks first",
                 "command": f"python3 explorer.py launch take {quoted(file)} --function {quoted(answer['record']['subject']['function'])}", "page": None}]
    return []


def quoted(x):
    import shlex
    return shlex.quote(str(x))


def history():
    """perf/cli.py, by its file: the server has other modules called cli."""
    if "launch_history" not in sys.modules:
        order = list(sys.path)
        spec = importlib.util.spec_from_file_location("launch_history", ROOT / "perf/cli.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sys.path[:] = order + [p for p in sys.path if p not in order]         # it puts its folder first, and the server's own modules come before
        sys.modules["launch_history"] = mod
    return sys.modules["launch_history"]


def answers(run) -> list:
    """Saved answers of `why` about this kernel, the newest first."""
    out = []
    for k in history().saved() if run["digest"] else ():
        s, spans = k["record"]["subject"], k["record"].get("spans") or []
        if k["record"]["backend"] == "cuda" and s["digest"] == run["digest"] and s["function"] == run["function"]:
            out.append({"id": k["id"], "when": k["when"], "answer": k["record"]["answer"], "same_inputs": same(run["inputs"], k["record"]["workload"]["inputs"]),
                        "timeline": f"/timeline/#record={k['id']}" if len(spans) > 1 else None})
        if len(out) == 5:
            break
    return out


def named(what) -> str:
    """The key of an example, or of a kept recording by its id or any part of it that fits only one."""
    if what in EXAMPLES:
        return "example=" + what
    hits = [f.name[:-8] for f in folder().glob("*.json.gz") if what and what in f.name[:-8]]
    if len(hits) != 1:
        raise Refused(f"{'More than one recorded launch fits' if hits else 'There is no file, example or recorded launch'} {str(what)[:200]!r}. List them with: python3 explorer.py launch --list")
    return "launch=" + hits[0]


def opened(key) -> dict:
    run = get(key)
    return {"key": key, "example": key.startswith("example="), "title": EXAMPLES[key[8:]][1] if key.startswith("example=") else f"{run['file']}:{run['function']}", **view.about(run),
            "kinds": {k: v.format(gpu=run["gpu"]) for k, v in view.KINDS.items()}, "launched": bool(run["time"] or run["trace"]), "glance": view.glance(run), "answers": answers(run)}


# ---------------------------------------------------------------- the page's calls

def state(_):
    return {"examples": [{"key": "example=" + k, "title": t, "what": w} for k, (_, t, w) in EXAMPLES.items()],
            "kept": kept()}


def api_open(body):
    """{key} of one that is known, {path} of a file here, {data} of a file in base64, or {answer}: an id of a saved answer. With the listing."""
    if body.get("path"):
        file = Path(str(body["path"]))
        if not file.is_file():
            raise Refused(f"There is no file {file}.")
        key = "launch=" + keep(view.load(file.read_bytes(), file.name))
    elif body.get("data"):
        try:
            key = "launch=" + keep(view.load(base64.b64decode(body["data"], validate=True), Path(str(body.get("name") or "This file")).name))
        except (TypeError, binascii.Error):
            raise Refused("The file didn't arrive whole. Open it again.") from None
    elif body.get("answer"):
        key = for_answer(str(body["answer"]))
    else:
        key = str(body.get("key") or "example=choose")
    run = get(key)
    return {**opened(key), "listing": view.lines(run), "source": run["source"]}


def for_answer(ident) -> str:
    cli = history()
    try:
        answer = cli.find(ident)
    except cli.Refused as err:
        raise Refused(str(err)) from None
    found = matches(answer)
    if not found:
        more = closer(answer)
        raise Refused(f"{more[0]['text']}: {more[0]['command']}" if more else "That answer isn't about a CUDA kernel, so there is no launch to look inside.")
    return found[0]["key"]


def api_view(body):
    return view.view(get(str(body.get("key"))), body.get("view"), body.get("sm"), body.get("warps"), body.get("answered") or "l1")


def api_row(body):
    return view.instruction(get(str(body.get("key"))), body.get("row"))


API = {"state": state, "open": api_open, "view": api_view, "row": api_row}
