"""Labels, slow moments and locks on the program profiler page. perf/moments.py works them out; this hands them over and starts nothing."""
from __future__ import annotations


def _boxes(parts, t) -> list | None:
    """A tally as [from, to, count] in seconds, for drawing. A box is slow when it begins at `over` or later."""
    if not t or not t["count"]:
        return None
    return [[parts.edges(int(b))[0] / 1e9, parts.edges(int(b))[1] / 1e9, n] for b, n in sorted(t["hist"].items(), key=lambda x: int(x[0]))]


def data(moments, k) -> dict:
    rec = k["record"]
    rows = rec.get("labels") or []
    return {"labels": [{**moments.one(l, 8), "boxes": _boxes(moments.parts, l["time"]), "full": moments.answer(k, l["name"])["label"].get("slow")} for l in rows],
            "locks": rec.get("locks") and {**moments.locks(k, most=40), "times": [r["over_time"] for r in ([x for x in rec["locks"]["rows"] if x["waited"]] or rec["locks"]["rows"])[:40]]}, "how": moments.HOW}


def files(k) -> list[str]:
    """The files the labels and locks name, so their lines can be opened."""
    out = []

    def walk(x):
        if isinstance(x, dict):
            if isinstance(x.get("file"), str) and x["file"].startswith("/"):
                out.append(x["file"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(k["record"].get("labels"))
    walk(k["record"].get("locks"))
    return list(dict.fromkeys(out))
