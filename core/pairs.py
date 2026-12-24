"""Which instructions an in-order core starts in the same cycle, read from the chip's own data.

A case of any part of the core (FORMAT.md) becomes a rule once it names what it is about:
    "first", "second"            classes from `work`, or ["all"]: the one that starts first, and the one beside it
    "first_like", "second_like"  a pattern the instruction's text must match as well
    "both"                       true: it holds in either order
    "only"                       what it also depends on, in words, when neither class nor text shows that
`says` is "joined" when the two start together and "kept" when they don't.

One plain "kept" is enough to refuse a pair. Where the sources leave it open, a source is weak, or nothing is said at all, the pair starts,
so the time stays a lower limit, and a sentence in `left` says so.
"""
from __future__ import annotations

import re


def _fits(case, side, op):
    like = case.get(side + "_like")
    return (case[side] == ["all"] or op["class"] in case[side]) and (not like or re.search(like, op.get("text") or "") is not None)


def rules(chip, core):
    """The core's cases that name both sides, those that hold in either order twice."""
    out = []
    for p in chip["pipeline"]:
        if p.get("core") != core:
            continue
        for c in p.get("cases", []):
            if c.get("first") and c.get("second"):
                out.append(c)
                if c.get("both"):
                    out.append({**c, **{a + k: c.get(b + k) for a, b in (("first", "second"), ("second", "first")) for k in ("", "_like")}})
    return out


def says(cases, first, second):
    """("joined" | "kept" | "open", the case that decides or None) for two instructions in program order."""
    mine = [c for c in cases if _fits(c, "first", first) and _fits(c, "second", second)]
    firm = [c for c in mine if c["says"] in ("joined", "kept") and not c.get("weak") and not c.get("only")]
    for want in ("kept", "joined"):
        hit = next((c for c in firm if c["says"] == want), None)
        if hit and (want == "kept" or len(firm) == len(mine)):
            return want, hit
    return "open", next((c for c in mine if c not in firm), None)


def rule(chip, core, left):
    """For core/model.py: a function (mates, op) that tells whether op may start beside the ones that started this cycle, or None when the chip has no rules."""
    cases, known = rules(chip, core), {}
    if not any(w.get("feeds") for w in chip["work"] if w.get("core") == core):
        left.append("The chip's data names no shortcuts between classes, so every result arrives after its class's full latency here.")
    if not cases:
        left.append("Which instructions start together isn't known for this core, so any two may here.")
        return None

    def one(a, b):
        key = a["class"], a.get("text"), b["class"], b.get("text")
        if key not in known:
            known[key], case = says(cases, a, b)
            if known[key] == "open":
                why = "the only source is weak" if case and case.get("weak") else f"it holds only {case['only']}" if case and case.get("only") else "the sources leave it open" if case else "no source says"
                line = f"Whether {a.get('text') or a['class']} and {b.get('text') or b['class']} start together isn't sure: {why}. Here they do."
                if line not in left:
                    left.append(line)
        return known[key] != "kept"

    return lambda mates, op: all(one(m, op) for m in mates)
