"""Who can say what forms a file takes: every folder of the project with a lower.py, found by looking. Nothing here names any of them.

lower/ADDING.md says what such a file holds.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import lowering

ROOT = Path(__file__).resolve().parents[1]
NEEDS = ("TITLE", "SUFFIXES", "OPTIONS", "Refused", "ready", "targets", "lower")


class Refused(Exception):
    """Something the person or agent can act on. The text says how."""


def names() -> list[str]:
    return sorted(p.parent.name for p in ROOT.glob("*/lower.py"))


def load(name: str):
    """The provider's module. One that is broken raises here and stops nobody else."""
    if name not in names():
        raise Refused(f"There is no provider called {name}. There are: {', '.join(names()) or 'none'}.")
    key = f"lower_provider_{name}"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, ROOT / name / "lower.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        try:
            spec.loader.exec_module(mod)
            gone = [n for n in NEEDS if not hasattr(mod, n)]
            if gone:
                raise Refused(f"{name}/lower.py has no {', '.join(gone)}. lower/ADDING.md says what they are.")
        except BaseException:
            del sys.modules[key]
            raise
    return sys.modules[key]


def choose(path, on=None) -> str:
    """The provider for a file: the named one, or the only one that takes it."""
    suffix = Path(path).suffix.lower()
    fits, known, broken = [], [], []
    for n in [on] if on else names():
        try:
            mod = load(n)
        except Exception as err:  # noqa: BLE001 - a half-written provider must not hide the others
            if on:
                raise Refused(f"{on} doesn't load: {err}") from err
            broken.append(f"{n} ({type(err).__name__}: {err})")
            continue
        known.append(f"{n} takes {' '.join(mod.SUFFIXES)}")
        if suffix in mod.SUFFIXES or on and suffix in getattr(mod, "NAMED", ()):
            fits.append(n)
    if len(fits) == 1:
        return fits[0]
    if fits:
        raise Refused(f"More than one takes {Path(path).name}. Choose with --on: {', '.join(fits)}.")
    raise Refused(f"Nothing here takes {suffix or 'a file with no suffix'}: {'; '.join(known) or 'nothing loads'}."
                  + (f" Not loading: {', '.join(broken)}." if broken else ""))


def lower(path, on=None, target=None, options=None) -> dict:
    """The checked document for a file."""
    path = Path(path)
    if not path.is_file():
        raise Refused(f"There is no file {path}.")
    name = choose(path, on)
    mod, options = load(name), dict(options or {})
    fine, why = mod.ready()
    if not fine:
        raise Refused(f"{mod.TITLE} can't do this here: {why}")
    for k in options:
        if k not in mod.OPTIONS:
            raise Refused(f"{mod.TITLE} has no option {k}. It has: {', '.join(mod.OPTIONS) or 'none'}.")
    ids = mod.targets(path.suffix.lower())
    if target and target not in ids:
        raise Refused(f"{mod.TITLE} has no target {target} for this file. It has: {', '.join(ids)}.")
    try:
        doc = mod.lower(path, target or next(iter(ids)), options)
    except mod.Refused as err:
        raise Refused(str(err)) from err
    bad = lowering.problems(doc)
    if bad:
        raise Refused(f"{name} made a document with mistakes in it: " + "; ".join(bad[:5]))
    return doc
