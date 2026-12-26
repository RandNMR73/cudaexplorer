"""Points for a saved answer of `why` (perf/FORMAT.md), of any backend: what no source of its own can count is read from the answer's own limits.

A record says how many bytes each path moved and the most it could have, and the shortest time its whole work could take. Those are ceilings, of that
program: an RTL design's own cache port or issue slots, a TPU's memory, a board's bus. They have no operations a byte, so there is no chart of them: they
are read the same way, as shares of the time.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class Refused(Exception):
    """Something the person or agent can act on. The text says how."""


def history():
    """perf/cli.py, by its file: many folders have a cli.py."""
    if "roofline_history" not in sys.modules:
        sys.path.append(str(ROOT / "perf"))
        spec = importlib.util.spec_from_file_location("roofline_history", ROOT / "perf/cli.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sys.modules["roofline_history"] = mod
    return sys.modules["roofline_history"]


def find(ident):
    h = history()
    try:
        kept = h.find(ident)
    except h.Refused as err:
        raise Refused(str(err)) from None
    return kept


def own(rec) -> list:
    """The record's limits as least times: [{"id", "what", "seconds", ...}]."""
    m = rec["metric"]
    cycles = m.get("unit") == "cycles"                   # a simulated design has no seconds: its limits are kept in cycles, and only shares are said
    if not cycles and m.get("unit") not in ("s", "seconds"):
        return []
    T, out = m["value"], []
    for i, x in enumerate(rec.get("moves") or []):
        if cycles and x.get("busy"):
            out.append({"id": f"move{i}", "what": f"the path from {x['from']} to {x['to']}", "seconds": x["busy"] * T, "certain": x.get("source") in ("measured", "simulated"), "count": x.get("source") or "unknown", "ceiling": [], "ceiling_source": ["the part of the run it was in use"],
                        "bytes": x.get("bytes"), "notes": []})
        elif not cycles and x.get("limit") and x.get("bytes"):
            out.append({"id": f"move{i}", "what": f"the path from {x['from']} to {x['to']}", "seconds": x["bytes"] / x["limit"], "certain": x.get("source") == "measured", "count": x.get("source") or "unknown", "ceiling": [], "ceiling_source": ["the answer's own limit"],
                        "rate": x["limit"], "bytes": x["bytes"], "notes": []})
    limit = rec.get("limit") or {}
    if limit.get("value") and limit.get("unit") == m.get("unit") and limit["value"] <= T * 1.05:
        out.append({"id": "whole", "what": f"the shortest time for the same work ({limit.get('reason') or 'no reason given'})".replace("..)", ".)"), "seconds": limit["value"], "certain": False, "count": limit.get("source") or "modelled", "ceiling": [], "ceiling_source": [limit.get("source") or "modelled"], "notes": []})
    return out


def points(kept):
    rec = kept["record"]
    limits = own(rec)
    if not limits:
        raise Refused(f"This {rec.get('backend')} answer has no limits of its own, so a roofline has nothing to compare its time with.")
    point = {"id": "whole", "name": (rec.get("subject") or {}).get("name") or "the program", "line": None, "seconds": rec["metric"]["value"], "unit": rec["metric"]["unit"], "cycles": None, "time": rec["metric"].get("source") or "unknown", "ops": {}, "ops_source": "unknown", "bytes": {}, "own": limits}
    return {"points": [point], "log": [], "chip": None, "function": point["name"], "source": None,
            "notes": [f"This answer comes from the {rec.get('backend')} backend, which doesn't count operations on data. So there is no chart: these are the limits the answer has, read the same way."]}
