"""The kinds of hardware the tool knows: one folder each, found by looking. Nothing here names any of them.

A backend is `perf/backends/NAME/` with `backend.py` and `planted/cases.json`. `perf/ADDING_HARDWARE.md` says how to write one, and
`python3 perf/check.py NAME` says what is still missing.
"""
from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
NEEDS = {"TITLE": str, "SUFFIXES": tuple, "ready": "()", "targets": "()", "why": "(request)"}


@dataclass
class Request:
    """What to explain. A backend fills in what is None and says so in the record."""
    path: Path | None                       # the source file, or with a command the program it starts (None when that can't be found)
    function: str | None = None
    target: str | None = None               # an id from targets()
    inputs: dict = field(default_factory=dict)      # argument name -> value or length
    threads: int | None = None              # how many parallel units; None for what the program does itself
    may_spend: bool = False                 # True only when the person has approved a cost. Never set it yourself
    options: dict = field(default_factory=dict)     # anything only this hardware has
    command: tuple = ()                     # a whole program to run and explain as it is, with its arguments, in the current folder


@dataclass
class Ready:
    """Whether a backend can run here. `setup` is a command or a sentence; `cost` says what running it bills, or is empty."""
    ok: bool
    why: str = ""
    setup: str = ""
    cost: str = ""


# How sure a backend is that it can explain programs written in a language.
STATES = ("proven", "untested", "no")       # a planted program in it passes the grade; it should work and nobody checked; it can't, and `note` says why


def languages(mod) -> list[dict]:
    """What a backend says of each source language: [{name, state, note}]. Empty when it says nothing."""
    rows = [{"name": str(r["name"]), "state": r["state"], "note": str(r.get("note", ""))} for r in getattr(mod, "LANGUAGES", ())]
    for r in rows:
        if r["state"] not in STATES:
            raise ValueError(f"LANGUAGES: {r['name']} is {r['state']!r}, not one of {', '.join(STATES)}")
        if r["state"] == "no" and not r["note"]:
            raise ValueError(f"LANGUAGES: {r['name']} needs a note that says why not")
    return rows


def planted(folder, case) -> Request:
    """The request for one row of cases.json: a file and function, or with `run` a whole program started in that folder."""
    run = tuple(str(folder / x[2:]) if x.startswith("./") else x for x in case.get("run", ()))
    return Request(path=folder / case["file"], function=case.get("function"), threads=case.get("threads"), inputs=dict(case.get("inputs") or {}), command=run)


def names() -> list[str]:
    return sorted({p.parent.name for p in HERE.glob("*/backend.py")} | {p.stem for p in _whole("*")})


def _whole(name) -> list[Path]:
    """Whole programs on this computer's own processor are one thing for every language, so they have a folder of their own, perf/whole. A file there
    has the name of the backend it gives them to, and stands in for that backend while it has no backend.py."""
    return list((HERE.parent / "whole" / "backends").glob(f"{name}.py"))


def load(name: str):
    """The backend's module. One that is broken raises here and stops nobody else."""
    if name not in names():
        raise LookupError(f"There is no backend called {name}. There are: {', '.join(names()) or 'none'}.")
    key = f"perf_backend_{name}"
    if key not in sys.modules:
        file, whole = HERE / name / "backend.py", _whole(name)
        if not file.exists():
            file = whole.pop()
        spec = importlib.util.spec_from_file_location(key, file, submodule_search_locations=[str(file.parent)])
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            del sys.modules[key]
            raise
        if whole:
            _add_whole(mod, whole[0])
    return sys.modules[key]


def _add_whole(mod, file) -> None:
    """Give a backend that explains functions the whole programs of another file, unless it explains them itself."""
    if getattr(mod, "PROGRAMS", False):
        return
    spec = importlib.util.spec_from_file_location(f"{mod.__name__}_whole", file)
    more = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(more)
    one = mod.why
    mod.why = lambda request: more.why(request) if request.command else one(request)
    targets = mod.targets
    mod.targets = lambda: targets() + more.PROGRAM_TARGETS
    mod.PROGRAMS, mod.ONCE, mod.RUNS, mod.WINDOW, mod.ATTACH = True, more.ONCE, more.RUNS, getattr(more, "WINDOW", False), getattr(more, "ATTACH", False)
    mod.DEFAULT, mod.OWN_ENERGY = getattr(more, "DEFAULT", False), getattr(more, "OWN_ENERGY", False)


def settle(fits, path) -> list[str]:
    """Of several backends that take a suffix, the one that knows the file by what is in it (`mine(path)`), else those that don't say it isn't theirs."""
    says = {}
    for n in fits:
        try:
            says[n] = getattr(load(n), "mine", lambda _: None)(Path(path))
        except Exception:  # noqa: BLE001 - a file that can't be read is refused later, with a reason
            says[n] = None
    sure = [n for n in fits if says[n]]
    return sure if len(sure) == 1 else [n for n in fits if says[n] is not False]


def for_file(path) -> list[str]:
    """The backends that take this file, by its suffix, and by what is in it where several do."""
    out = []
    for n in names():
        try:
            if Path(path).suffix.lower() in load(n).SUFFIXES:
                out.append(n)
        except Exception:  # noqa: BLE001 - a half-written backend must not break the others
            continue
    return settle(out, path) if len(out) > 1 else out


def why(request: Request, name: str | None = None) -> dict:
    """The checked record for a request, from the named backend or the only one that takes the file."""
    import record
    if name is None and request.command:
        raise LookupError("Name the hardware to explain a running program.")
    if name is None:
        fits = for_file(request.path)
        if len(fits) != 1:
            raise LookupError(f"Choose the hardware for {Path(request.path).name}: {', '.join(fits or names())}.")
        name = fits[0]
    mod = load(name)
    state = mod.ready()
    if not state.ok:
        raise RuntimeError(f"{mod.TITLE} can't run here: {state.why} {state.setup}".strip())
    if state.cost and not request.may_spend:
        raise PermissionError(f"{mod.TITLE} costs money: {state.cost}. Ask first.")
    if request.command and not getattr(mod, "PROGRAMS", False):
        raise LookupError(f"{mod.TITLE} can't explain a whole running program yet. It takes {' '.join(mod.SUFFIXES)}.")
    rec = mod.why(request)
    if "energy" not in rec and getattr(mod, "ENERGY_NEEDS", ""):
        import energy
        rec["energy"] = energy.unknown(mod.ENERGY_NEEDS)
    bad = record.problems(rec)
    if rec.get("backend") != name:
        bad.append(f"backend is {rec.get('backend')!r}, not {name!r}")
    if bad:
        raise ValueError(f"{name} returned a bad record: " + "; ".join(bad))
    return rec
