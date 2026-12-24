"""core/model.py's in-order cores against timings other people measured and published, with the code they timed.

    python3 embedded/published.py predict NAME     write the model's prediction beside each sequence of embedded/published/NAME.json that has none
    python3 explorer.py embedded published [NAME]  every one of them, hits and misses

The prediction is written and committed before the published number is read, so it can't be bent to fit. That is weaker than timing a board of our own: nobody here saw the board.
A prediction is never changed afterwards. Once a source has been used to correct a core's file, its own file says so in `used`, and what the model says now stands beside each row as `now`. That is no test: it was made to agree.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE, HERE.parent / "core"):
    if str(p) not in sys.path:
        sys.path.append(str(p))
import emcore as e  # noqa: E402
import pairing  # noqa: E402

NEAR = 0.05                                                 # cycles: closer than this is the same


def every():
    return {f.stem: json.loads(f.read_text(encoding="utf-8")) for f in sorted((HERE / "published").glob("*.json"))}


def predict(core, arch, code):
    """{"cycles", "slower": [why it may really take longer], "faster": [why it may take less]} for one sequence repeated without end, or {"cycles": None, "why"}."""
    import model
    x = e.inside({"core": core})
    chip = dict(x, id=core, curves=[])
    work = {w["id"]: w for w in x["work"]}
    classes = {k: w.get("example", "") for k, w in work.items()}
    turn = []
    try:
        for t in code:
            t = re.sub(r"^(\s*v\w+)\.d\b", r"\1.f64", re.sub(r"^(\s*v\w+)\.f\b", r"\1.f32", t))
            op = pairing.read(t, arch, classes)
            listed = re.search(r"\{(.*)\}", t)
            if listed and op["class"] in ("load", "store") and len(op["defs"] if op["class"] == "load" else op["uses"]) > 2 + (op["class"] == "store"):
                return {"cycles": None, "why": "The model has no rule for a load or store of more than two registers."}
            turn.append(op)
        got = model.run(chip, x["cores"][0]["id"], turn, 200)
    except (e.Refused, model.Refused) as err:
        return {"cycles": None, "why": str(err)}
    slower, faster = ([s for s in got["left_out"] if test(s)] for test in (lambda s: s.startswith("Whether "), lambda s: "how many there are isn't known" in s))
    return {"cycles": round(got["cycles"], 2), "slower": slower, "faster": faster}


def verdict(s):
    """hit, "limit" (off to the side where the prediction said that it might be), "miss", or None when either number is missing."""
    want, said = s.get("published"), s.get("predicted")
    if want is None or said is None:
        return None
    if abs(want - said) <= NEAR:
        return "hit"
    return "limit" if s.get("slower" if want > said else "faster") and not s.get("other_reason") else "miss"        # other_reason: it is off to that side, but not for the reason given


WORDS = {"hit": "same", "limit": "off, as allowed", "miss": "wrong"}


def compared(core=None):
    """For the page and the command: each source with its rows, and how many were the same, off to the side the prediction allowed for, or wrong. Only sequences somebody timed: never a program of the reader's."""
    out = []
    for ident, d in every().items():
        if core and d["core"] != core:
            continue
        rows = [dict({k: s.get(k) for k in ("name", "code", "predicted", "published", "slower", "faster", "why", "said")}, verdict=verdict(s), **({"now": predict(d["core"], d["arch"], s["code"])["cycles"]} if d.get("used") else {})) for s in d["sequences"]]
        out.append(dict({k: d.get(k) for k in ("title", "author", "source", "weak", "core", "measured_on", "method", "blind", "used")}, id=ident, rows=rows, counts={k: sum(r["verdict"] == k for r in rows) for k in WORDS}, without=sum(r["verdict"] is None for r in rows)))
    return out


def write(name):
    f = HERE / "published" / f"{name}.json"
    doc = json.loads(f.read_text(encoding="utf-8"))
    for s in doc["sequences"]:
        if "predicted" in s:
            continue
        if s.get("published") is not None:
            raise SystemExit(f"{name}, {s['code']}: the published number is there already, so this would be no prediction.")
        got = predict(doc["core"], doc["arch"], s["code"])
        s.update(predicted=got["cycles"], **{k: got[k] for k in ("slower", "faster", "why") if got.get(k)})
    f.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return doc


if __name__ == "__main__":
    if sys.argv[1:2] != ["predict"] or len(sys.argv) != 3:
        raise SystemExit(__doc__)
    for s_ in write(sys.argv[2])["sequences"]:
        print(f"{s_['predicted'] if s_['predicted'] is not None else '-':>6}  {'>' if s_.get('slower') else ' '}{'<' if s_.get('faster') else ' '} {' ; '.join(s_['code'])}" + (f"   {s_['why']}" if s_.get("why") else ""))
