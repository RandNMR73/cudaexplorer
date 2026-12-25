"""How a script's NumPy arrays lie in memory: strides and order of every operand, copies and temporaries made, and how long each operation took. Then, for operands that aren't
side by side, the same operation timed on ones that are.

    arrays(SCRIPT, args) -> dict
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import layout_run as run
from layout_run import Refused, percent, size

HERE = Path(__file__).resolve().parent


def python():
    """(a Python with NumPy, the folders it loads modules from)"""
    for p in dict.fromkeys([os.environ.get("LAYOUT_PYTHON"), sys.executable, "python3", "/usr/bin/python3"]):
        if p:
            try:
                r = subprocess.run([p, "-c", "import numpy, sys, json; print(json.dumps([sys.executable, [x for x in sys.path if x]]))"], capture_output=True, text=True, timeout=60)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if r.returncode == 0:
                return json.loads(r.stdout)
    raise Refused("No Python here has NumPy. Name one that does: LAYOUT_PYTHON=/path/to/python")


def arrays(script, args=(), seconds=run.SECONDS):
    script = Path(script).resolve()
    if not script.is_file():
        raise Refused(f"There is no file {script}.")
    exe, folders = python()
    with tempfile.TemporaryDirectory(prefix="layout-") as tmp:
        out = Path(tmp) / "arrays.json"
        guard = run.fence([script, HERE / "arrays_run.py"], args, tmp, [f for f in folders if f.startswith("/Users")]) if sys.platform == "darwin" else []
        env = {"PYTHONDONTWRITEBYTECODE": "1", "MPLCONFIGDIR": tmp}
        code0, said0, err0, plain = run.run_it([*guard, exe, str(script), *args], str(script.parent), env, seconds)
        if code0 is None:
            raise Refused(f"The script didn't end within {seconds} seconds. Give it less to do, or --seconds.")
        code, said, err, took = run.run_it([*guard, exe, str(HERE / "arrays_run.py"), str(out), str(script), *args], str(script.parent), env, seconds * 20)
        if not out.exists():
            raise Refused("The script stopped before anything could be noted: " + (err.strip().splitlines() or ["no reason given"])[-1])
        doc = json.loads(out.read_text())
    failed = {"code": code0 or code, "says": f"The script ended with exit code {code0 or code}, so this is about a run that failed.", "stderr": (err0 if code0 else err).strip()[-600:]} if code0 or code else None
    return shaped(doc, script, args, plain, took, failed, said == said0)


def shaped(doc, script, args, plain, took, failed, same):
    rows = script.read_text(encoding="utf-8").splitlines()
    total = doc["seconds"] or 1e-9
    sites = []
    for s in doc["sites"]:
        text = rows[s["line"] - 1].encode()[s["column"]:s["end_column"] if s["end"] == s["line"] else None].decode(errors="replace")
        worst = min(s["in"], key=lambda a: (a["line_use"], -a["bytes"]), default=None)
        sites.append({**s, "text": text[:120], "share": round(s["seconds"] / total, 4), "line_use": worst and worst["line_use"], "worst": worst})
    sites.sort(key=lambda s: -s["seconds"])
    nxt = []
    for s in sites:
        t, w = s["tried"] or {}, s["worst"]
        if t and w and t["in_order"] < 0.8 * t["as_is"]:
            save = s["seconds"] * (1 - t["in_order"] / t["as_is"])      # what its line really took, by the measured ratio
            by_field = w["dtype"].startswith("[") or w["step"] > w["item"] and any(x["kind"] == "index" and x["line"] <= s["line"] and x["in"] and "(" in x["in"][0]["dtype"] and x["in"][0]["item"] == w["step"] for x in sites)
            what = (f"Give the field that line {s['line']} uses an array of its own: it lies in records of {w['step']} bytes." if by_field else
                    f"Lay out the array of line {s['line']} the way it is used: its values are {w['step']:,} bytes apart" + (", so make it with order=\"F\", or swap its axes." if len(w["shape"]) == 1 else ". Copy it once with np.ascontiguousarray if it is used more than once."))
            worth = save if s["times"] == 1 else save - t["copy"]
            if worth < 0.03 * total:
                continue
            nxt.append({"try": what, "why": f"Measured: `{s['text']}` took {_ms(t['as_is'])} as it is and {_ms(t['in_order'])} on the same values side by side. Copying them takes {_ms(t['copy'])}.", "at_most": s["share"], "predicted": None, "source": "measured", "object": s["text"], "id": "order", "careful": [], "line": s["line"]})
        if s["copied"] >= 1 << 20 and s["times"] >= 2 or s["copied"] >= 64 << 20:
            how = "An index of numbers or of true and false copies; a slice doesn't." if s["kind"] == "index" else f"{s['name']} copies here."
            nxt.append({"try": f"Look whether line {s['line']} needs its copies.", "why": f"`{s['text']}` copied {size(s['copied'])} in {s['times']:,} {'time' if s['times'] == 1 else 'times'}. {how}", "at_most": s["share"], "predicted": None, "source": "measured", "object": s["text"], "id": "copy", "careful": [], "line": s["line"]})
        if s["elements"] >= 10000:
            nxt.append({"try": f"Do line {s['line']} on whole arrays instead of one value at a time.", "why": f"`{s['text']}` took single values {s['elements']:,} times, and each goes through Python.", "at_most": s["share"], "predicted": None, "source": "measured", "object": s["text"], "id": "elements", "careful": [], "line": s["line"]})
        kinds = {a["dtype"] for a in s["in"] if a["dtype"].startswith("float") and a["shape"]}
        if len(kinds) > 1 and s["bytes_in"] > 1 << 20:
            nxt.append({"try": f"Use one kind of number at line {s['line']}.", "why": f"`{s['text']}` mixes {' and '.join(sorted(kinds))}, so NumPy converts one of them in pieces each time.", "at_most": s["share"], "predicted": None, "source": "measured", "object": s["text"], "id": "mixed", "careful": [], "line": s["line"]})
    for line in sorted({s["line"] for s in sites if s["temporary"]}):
        t = [s for s in sites if s["line"] == line and s["temporary"]]
        made = sum(s["new"] for s in t)
        if made >= 16 << 20:
            nxt.append({"try": f"Compute line {line} into arrays that exist: np.add(a, b, out=c), or in blocks that fit the cache.", "why": f"Its {len(t)} intermediate result{'s' * (len(t) > 1)} took {size(made)} of new memory. NumPy can sometimes use one again by itself, and that isn't seen here.", "at_most": None, "predicted": None, "source": "measured", "object": f"line {line}", "id": "temporary", "careful": [], "line": line})
    nxt.sort(key=lambda n: -(n["at_most"] or 0))
    nxt = [n for n in nxt if n["at_most"] is None or n["at_most"] >= 0.03][:8]
    inside = sum(s["seconds"] for s in sites) / total
    if failed:
        answer = failed["says"]
        nxt = [{"try": "Make the script end well first.", "why": failed["stderr"] or failed["says"], "at_most": None, "predicted": None, "source": "measured", "object": None, "id": "failed", "careful": []}]
    elif not sites:
        answer = "The script's own lines never touch a NumPy array."
    elif nxt and nxt[0]["id"] == "order":
        answer = f"Line {nxt[0]['line']} walks an array across its order. {nxt[0]['why']}"
    elif nxt:
        answer = f"{nxt[0]['why']}"
    else:
        top = sites[0]
        answer = f"The arrays lie well. The slowest operation is `{top['text']}` in line {top['line']}, {percent(top['share'])} of the time, and it reads values that are side by side." if top["line_use"] == 1 else f"No layout tried here would save much. The slowest operation is `{top['text']}` in line {top['line']}, {percent(top['share'])} of the time."
    return {"kind": "arrays", "format": 1, "source": "measured", "files": [script.name], "paths": [str(script)], "args": list(args), "answer": answer, "sites": sites[:60], "sites_all": len(sites), "copied": sum(s["copied"] for s in sites), "new": sum(s["new"] for s in sites if s["temporary"]),
            "seconds": round(total, 4), "plain_seconds": round(plain, 4), "in_numpy": round(min(1.0, inside), 4), "python": doc["python"], "numpy": doc["numpy"], "failed": failed, "next": nxt,
            "notes": ["Strides, order, copies and times are measured, in a run of the script with a check at each operator, call and subscript.", "An operation's time is its own: what it is given was worked out, and timed, before. A function of yours isn't listed, only what it does with arrays.",
                      "The part of a line that is used is worked out from the strides, for a line of 128 bytes.", "Only the script itself is looked at, not modules it imports, nor `a[i] = x` and `a += b`.",
                      *(["The run that was looked at printed something else than the plain one, as a script does that prints times."] if not same and not failed else [])]}


def _ms(s):
    return f"{s * 1000:.3g} ms" if s >= 1e-3 else f"{s * 1e6:.3g} µs"
