"""The embedded page's calls, served by cpu/server.py under /embedded/api/."""
import collections
import json
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
import emcore as e  # noqa: E402
import emrun  # noqa: E402

LOWERED = collections.OrderedDict()     # the last documents of forms, so going back to one is quick
SHARES = collections.OrderedDict()
LOCK = threading.Lock()


def _args(body):
    out = {k: body.get(k, d) for k, d in (("source", ""), ("board", "pico"), ("flags", None), ("lang", "c"))}
    if not isinstance(out["source"], str) or not isinstance(out["board"], str) or not isinstance(out["flags"], (str, type(None))) or out["lang"] not in ("c", "c++"):
        raise e.Refused("The request isn't one this page makes.")
    return out


def _build(a):
    return e.compile_kernel(a["source"], a["board"], a["flags"], a["lang"])


def state(_):
    boards = e.boards()
    return {"boards": boards, "ready": (e.core.LLVM / "clang").exists(), "cannot_run": {k: emrun.ready(b) for k, b in boards.items()},
            "examples": [{"id": f.stem, "source": f.read_text(encoding="utf-8")} for f in sorted((HERE / "examples").glob("*.c"))]}


def compile_(body):
    """The build, with the time of its main loop, so the page needs one call."""
    a = _args(body)
    built = _build(a)
    if built["ok"]:
        try:
            built["timing"] = e.timing(e.board(a["board"]), built)
        except e.Refused as err:
            built["timing_error"] = str(err)
    return built


def timing(body):
    a = _args(body)
    built = _build(a)
    if not built["ok"]:
        raise e.Refused("Fix the build first.")
    return e.timing(e.board(a["board"]), built, body.get("start"), body.get("end"))


def run(body):
    n = body.get("n")
    if n is not None and (not isinstance(n, int) or n < 1):
        raise e.Refused("n must be a whole number from 1.")
    a = _args(body)
    return emrun.run(a["source"], a["board"], a["flags"], a["lang"], n)


def share(body):
    a = _args(body)
    key = json.dumps(a, sort_keys=True)
    with LOCK:
        if key in SHARES:
            return SHARES[key]
    got = emrun.share(a["source"], a["board"], a["flags"], a["lang"])
    with LOCK:
        SHARES[key] = got
        while len(SHARES) > 40:
            SHARES.popitem(last=False)
    return got


def compare(body):
    """The same kernel on every board, side by side: size, stack and the time of its main loop, sorted by the cycles an element takes. Nothing runs."""
    a, out = _args(body), []
    for ident, b in e.boards().items():
        row = {"board": ident, "name": b["name"], "core": b["core"], "clock": e.value(b, "core", "clock")}
        try:
            built = e.compile_kernel(a["source"], ident, None, a["lang"])
            if not built["ok"]:
                raise e.Refused(built["problems"][0]["text"])
            row.update(memory=built["memory"], notes=[x["sort"] for x in built["notes"]], instructions=built["loops"][0]["instructions"] if built["loops"] else None, vector=bool(built["loops"] and built["loops"][0]["vector"]))
            row["timing"] = {k: v for k, v in e.timing(b, built).items() if k in ("kind", "cycles", "most", "complete", "calls", "warn", "own", "table", "low", "model", "elements", "each", "each_most", "text_cycles", "text_each", "call_count")}
        except e.Refused as err:
            row["error"] = str(err)
        out.append(row)
    # Cheapest first. One with only a lower bound comes after those with a time, since its real place isn't known.
    return {"rows": sorted(out, key=lambda r: (0, r["timing"]["each"] or 0) if (t := r.get("timing")) and t["each"] and t["each_most"] else (1, t["each"]) if t and t["each"] else (2, 0))}


def lower(body):
    import providers                    # the server has put lower/ on the path
    a = _args(body)
    name = body.get("name") if isinstance(body.get("name"), str) else None
    key = json.dumps([a, name], sort_keys=True)
    with LOCK:
        if key in LOWERED:
            LOWERED.move_to_end(key)
            return LOWERED[key]
    got = providers.load("embedded").compiled(a["source"], a["board"], a["flags"], a["lang"], name)
    with LOCK:
        LOWERED[key] = got
        while len(LOWERED) > 4:
            LOWERED.popitem(last=False)
    return got


API = {"state": state, "compile": compile_, "timing": timing, "run": run, "share": share, "compare": compare, "lower": lower}
