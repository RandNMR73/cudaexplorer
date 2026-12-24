"""The memory levels of every chip somebody has filled in: from chips/ID.json and cache/chips/ID.json (FORMAT.md)."""
from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
FOLDERS = (HERE.parent / "chips", HERE / "chips")


class Unknown(ValueError):
    pass


def _same(x):
    return re.sub(r"[\W_]+", "_", str(x).lower()).strip("_")


def _files():
    """id -> the files that speak of it. A file that can't be read is left out here; check.py says what is wrong with it."""
    out = {}
    for folder in FOLDERS:
        for f in sorted(folder.glob("*.json")) if folder.is_dir() else ():
            try:
                x = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            if isinstance(x, dict) and x.get("id"):
                out.setdefault(_same(x["id"]), []).append(x)
    return out


def load(chip):
    """{"id", "name", "about", "memory", "curves", "notes"} of one chip, its files put together. Of two levels with one id, the later file's fields win."""
    files = _files().get(_same(chip))
    if not files or not any(x.get("memory") for x in files):
        have = ", ".join(x["id"] for x in every()) or "none yet"
        raise Unknown(f"Nobody has filled in the memory levels of {chip}. There are: {have}.")
    out = {"id": files[0]["id"], "name": files[0].get("name", chip), "kind": None, "about": "", "start": None, "memory": [], "curves": [], "notes": []}
    at = {}
    for x in files:
        for k in ("name", "kind", "about", "start"):
            out[k] = x.get(k) or out[k]
        out["notes"] += [n for n in x.get("notes", []) if isinstance(n, str)]
        out["curves"] += [c for c in x.get("curves", []) if x.get("memory") and re.search(r"latency|bandwidth|read|written|prefetch|step", c.get("name", ""), re.I)]
        for level in x.get("memory") or []:
            if level["id"] in at:
                at[level["id"]].update(level)
            else:
                at[level["id"]] = dict(level)
                out["memory"].append(at[level["id"]])
    return out


def every():
    """[{"id", "name", "kind"}] of the chips whose memory levels are filled in."""
    return [{"id": x["id"], "name": x["name"], "kind": x["kind"]} for x in (load(files[0]["id"]) for files in _files().values() if any(f.get("memory") for f in files))]


def here(brand):
    """The chip this computer has, by the name its system gives, or None."""
    return next((x["id"] for x in every() if _same(x["id"]) == _same(brand)), None)
