"""The pipelines somebody has filled in: from chips/ID.json and core/chips/ID.json (FORMAT.md). Loaded by file, as `chips` is a common name here."""
from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
FOLDERS = (HERE.parent / "chips", HERE / "chips")


class Unknown(ValueError):
    pass


def same(x):
    return re.sub(r"[\W_]+", "_", str(x).lower()).strip("_")


def _files():
    out = {}
    for folder in FOLDERS:
        for f in sorted(folder.glob("*.json")) if folder.is_dir() else ():
            try:
                x = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue                                    # check.py says what is wrong with it
            if isinstance(x, dict) and x.get("id"):
                out.setdefault(same(x["id"]), []).append(x)
    return out


def _join(into, rows, key):
    at = {key(x): x for x in into}
    for x in rows or ():
        if key(x) in at:
            at[key(x)].update(x)
        else:
            into.append(dict(x))
            at[key(x)] = into[-1]


def put_together(files, name=""):
    out = {"id": files[0]["id"], "name": files[0].get("name", name), "kind": None, "about": "", "cores": [], "pipeline": [], "work": [], "curves": [], "notes": [], "twice": [], "programs": None}
    for x in files:
        for k in ("name", "kind", "about", "programs"):
            out[k] = x.get(k) or out[k]
        out["notes"] += [n for n in x.get("notes", []) if isinstance(n, str) and x.get("pipeline")]
        out["curves"] += [c for c in x.get("curves", []) if c.get("part")]
        ids = [p.get("id") for p in x.get("pipeline") or ()]
        out["twice"] += sorted({str(i) for i in ids if ids.count(i) > 1})
        _join(out["cores"], x.get("cores"), lambda c: c["id"])
        _join(out["pipeline"], x.get("pipeline"), lambda p: p["id"])
        _join(out["work"], x.get("work"), lambda w: (w.get("core"), w["id"]))
    out["cores"] = out["cores"] or [{"id": None, "name": "Core"}]
    return out


def load(chip):
    files = _files().get(same(chip))
    if not files or not any(x.get("pipeline") for x in files):
        raise Unknown(f"Nobody has filled in the pipeline of {chip}. There are: {', '.join(x['id'] for x in every()) or 'none yet'}.")
    return put_together(files, chip)


def every():
    return [{"id": x["id"], "name": x["name"], "kind": x["kind"], "cores": [{"id": c["id"], "name": c["name"]} for c in x["cores"]], "programs": x["programs"]} for x in (put_together(f) for f in _files().values() if any(y.get("pipeline") for y in f))]


def value(part, key, default=None):
    """The value the model uses: the first one written. None and unknown give the default."""
    v = part.get(key)
    v = v.get("value") if isinstance(v, dict) else v
    return default if v is None else v
