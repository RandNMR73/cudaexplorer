"""The calls of the /forensics/ page."""
from __future__ import annotations

import json

import forensic
import forensic_read
import forensic_time


def brief(d):
    levels = forensic.catalogue()["levels"]
    core = next((k for k in ("sm", "gpu_core", "cu", "tensix", "core") if k in d["design"]), None)
    return {"id": d["id"], "name": d["name"], "maker": d["maker"], "family": d["family"], "count": d["design"][core][0] if core else None, "of": levels[core][1] if core else "",
            "products": [p["name"] for p in d["products"]]}


def full(d):
    """The die with every source written out."""
    said = lambda part: {k: {"n": n, "source": forensic.source(s)} for k, (n, s) in part.items()}          # noqa: E731
    return {**d, "design": said(d["design"]), "products": [{**p, "on": said(p["on"])} for p in d["products"]],
            "disputes": [{**x, "values": [{"n": n, "source": forensic.source(s)} for n, s in x["values"]]} for x in d["disputes"]]}


def state(_):
    return {"here": forensic.verdict(forensic_read.here(), forensic_time.saved()), "dies": [brief(d) for d in forensic.catalogue()["dies"]], "levels": forensic.catalogue()["levels"]}


def one(body):
    return full(forensic.die(str(body.get("id", ""))[:40]))


def opened(body):
    """A reading saved on another computer."""
    try:
        return forensic.verdict(forensic_read.parse(str(body.get("text", ""))))
    except json.JSONDecodeError:
        raise forensic.Refused(f"This file is neither a reading nor a Tenstorrent cluster descriptor. {forensic.MAKE}") from None


API = {"state": state, "die": one, "open": opened}
