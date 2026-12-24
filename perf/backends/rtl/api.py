"""The calls of the RTL page (rtl/web). Each takes and gives plain JSON; what a person got wrong comes back as Refused, in words."""
from __future__ import annotations

import re
import threading
from pathlib import Path

from . import build, chip, design, explain, view

RUNNING = threading.Lock()


class Refused(ValueError):
    """A sentence for the page."""


def said(call):
    """Turn what a person can put right into Refused. Anything else is a bug and goes on to the server's log."""
    def go(body):
        try:
            return call(body)
        except Refused:
            raise
        except (build.Unavailable, build.Failed, design.Wrong, LookupError, ValueError) as err:
            if isinstance(err, KeyError):
                raise
            raise Refused(str(err)) from err
    return go


def text(body, name, default=""):
    v = body.get(name, default)
    if not isinstance(v, str):
        raise Refused(f"{name} must be text.")
    return v


def whole(body, name, default=None):
    v = body.get(name, default)
    if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
        raise Refused(f"{name} must be a whole number.")
    return v


def state(_):
    try:
        ready, why = bool(build.version()), ""
    except build.Unavailable as err:
        ready, why = False, str(err)
    out = []
    for d in view.described():
        if d["ok"]:
            d["examples"] = [{"name": f.name, "source": f.read_text()} for f in examples(d["name"])]
        out.append(d)
    return {"ready": ready, "why": why, "designs": out}


def examples(name):
    """The programs a design has to show: its own kernels, or the planted ones that end in its suffix."""
    d = design.load(name)
    own = sorted((d.folder / "kernels").glob("*.*")) if (d.folder / "kernels").is_dir() else []
    return own or sorted(f for s in d.get("SUFFIXES", ()) for f in (Path(__file__).parent / "planted").glob("*" + s) if not f.stem.endswith("_fixed"))


def opened(note):
    return {"run": view.overview(note), "strip": view.strip(note), "record": explain.record_of(note)}


def run(body):
    name, source = Path(text(body, "name", "program")).name, text(body, "source")
    if not re.fullmatch(r"[\w.-]{1,80}", name) or name.startswith("."):
        raise Refused("The file's name may have letters, digits, dots and dashes.")
    folder = build.home() / "page"
    folder.mkdir(parents=True, exist_ok=True)
    if not RUNNING.acquire(blocking=False):
        raise Refused("A program is already running. Wait for it to finish.")
    try:
        (folder / name).write_text(source)
        return opened(explain.run(folder / name, target=text(body, "target") or None))
    finally:
        RUNNING.release()


def reopen(body):
    return opened(explain.kept(text(body, "id")))


def rows(body):
    return view.rows(explain.kept(text(body, "id")), whole(body, "from", 0), whole(body, "to", 200), text(body, "unit") or None)


def signals(body):
    names = body.get("names")
    if not isinstance(names, list) or len(names) > 200 or not all(isinstance(n, str) for n in names):
        raise Refused("names must be a list of signals, 200 at most.")
    return view.signals(explain.kept(text(body, "id")), names, whole(body, "from", 0), whole(body, "to", 200))


def longest(body):
    return {"found": view.longest(explain.kept(text(body, "id")), whole(body, "line"), whole(body, "pc"), text(body, "cause") or None)}


def chip_run(body):
    """The chip designer's page (chip/web): one version on one matrix multiply."""
    settings = body.get("settings", {})
    if not isinstance(settings, dict):
        raise Refused("settings must be an object of parameters.")
    if not RUNNING.acquire(blocking=False):
        raise Refused("A program is already running. Wait for it to finish.")
    try:
        return chip.run(body.get("work"), settings)
    finally:
        RUNNING.release()


def chip_stops(body):
    """Where a sweep that the page ran, value by value, stops helping."""
    points, name = body.get("points"), text(body, "param")
    if name not in chip.params() or not isinstance(points, list) or not all(isinstance(p, dict) and {"value", "cycles", "loss"} <= set(p) for p in points):
        raise Refused("stops needs a param, and points with value, cycles and loss.")
    got = {"param": name, "stops": chip.stops(points)}
    return {**got, "text": chip.show_stops(got)}


API = {k: said(v) for k, v in {"chip_state": lambda _: chip.state(), "chip_run": chip_run, "chip_stops": chip_stops, "state": state, "run": run, "open": reopen, "rows": rows, "signals": signals, "longest": longest}.items()}
