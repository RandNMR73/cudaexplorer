"""How deep the profiler goes for a processor, by any name: `explorer.py hardware NAME`. Standard library only.

Five depths: 1 any program that runs, 2 a recording of another tool, 3 an instruction set a compiler knows, 4 the processor's own counters, 5 what is inside it.
The claims are the backends' own (`DEPTHS` in backend.py), each with the tests that back it; perf/tests/test_depths.py checks them. processors.json only says
what a name is. A name nobody knows gets the ways that work for anything, with what each needs, and never a claim about that chip.
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import backends

ROOT = Path(__file__).resolve().parents[1]
DEPTHS = {1: "any program that runs", 2: "a recording from another tool", 3: "an instruction set a compiler knows", 4: "its own counters", 5: "what is inside it"}
STATES = {"measured": "measured on that hardware here", "simulated": "from an emulator, a simulator or a model, never a time of the chip", "untested": "never checked on the real hardware",
          "recorded": "real files of some tools were read here, the others' formats only from their documentation"}
NEEDS = ("depth", "names", "state", "can", "cannot", "do", "next", "proof")
GIVES = ("linux", "topdown")
LONGEST = 200               # of a name somebody types
UNKNOWN = {
    1: "that programs run on it under Linux", 2: "that its maker's tool, or the framework that drives it, can save a file in a format that is read here",
    3: "that LLVM has a timing table for it and that it is in cpu/processors: `python3 explorer.py hardware` lists those under model, and ADDING.md there says how to add one"}


def rows(mod) -> list[dict]:
    got = getattr(mod, "DEPTHS", ())
    return list(got() if callable(got) else got)


def claims() -> list[dict]:
    """What every backend that loads says of itself. One that says nothing claims nothing."""
    out = []
    for name in backends.names():
        try:
            out += [{**r, "backend": name} for r in rows(backends.load(name))]
        except Exception:  # noqa: BLE001 - a half-written backend must not hide the others; `hardware` shows its fault
            continue
    return out


def kinds() -> list[dict]:
    return json.loads((Path(__file__).resolve().parent / "processors.json").read_text(encoding="utf-8"))["kinds"]


def plain(name) -> str:
    """A name as people type it: small letters, single spaces, no marks such as (R) and (TM)."""
    return " ".join(re.sub(r"\((r|tm|c)\)|[®™_,;:/()\[\]]", " ", str(name)[:LONGEST].lower()).split())


def inside(name) -> list[dict]:
    """The chips in chips/ whose name is in what was asked, or is asked for by its number: what is known of their inside."""
    out = []
    for f in sorted((ROOT / "chips").glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            title, facts = str(d["name"]), sum(len(d.get(k) or ()) for k in ("facts", "memory", "pipeline", "work", "curves"))
        except (OSError, ValueError, KeyError, TypeError):
            continue
        short = re.sub(r"^(amd|intel|nvidia|apple|arm|tenstorrent) (instinct |radeon |geforce )?|\s*\(.*\)$", "", title.lower()).strip()
        if short and facts and re.search(rf"(?<![\w.-]){re.escape(short)}(?![\w.]| (pro|max|ultra)\b)", name):
            out.append({"id": d.get("id", f.stem), "name": title, "facts": facts})
    return out


def look(asked) -> dict:
    """{asked, known, what, depth, sure, ways, inside, next, says} for one name. `depth` is the deepest that works today for that chip, or null when the name is unknown."""
    name, all_ = plain(asked), claims()
    if not str(asked).strip():
        raise ValueError("Name a processor, such as: python3 explorer.py hardware \"EPYC 9654\"")
    by_id = name in backends.names()
    fits = [r for r in all_ if (r["backend"] == name if by_id else r["names"] not in ("", ".") and re.search(r["names"], name))]
    if not by_id:                                   # of one backend's rows for one depth, the first that fits is the nearest
        seen = set()
        fits = [r for r in fits if not ((r["backend"], r["depth"]) in seen or seen.add((r["backend"], r["depth"])))]
    what = [] if by_id else [k for k in kinds() if re.search(k["names"], name)]
    known = bool(fits or what)
    gives = {g for k in what for g in k["gives"]}
    general = [r for r in all_ if r["names"] == "" and set(r.get("for", ())) & gives and r not in fits]
    file = [r for r in all_ if r["names"] == "." and r not in fits]
    ways = [way(r) for r in fits + general]
    if not by_id:
        for r in file:
            tool = next((k["tool"] for k in what if k.get("tool")), "")
            ways.append({**way(r), "needs": tool or "a file from its maker's tool or from the framework in use, in a format that is read here"})
    if not known:
        ways += [{**way(r), "needs": UNKNOWN[1]} for r in all_ if "linux" in r.get("for", ())]
        ways += [{**way(r), "needs": UNKNOWN[3]} for r in all_ if r["depth"] == 3 and r["backend"] == "model"]
        for w in ways:
            if w["depth"] == 2:
                w["needs"] = UNKNOWN[2]
    ways.sort(key=lambda w: (w["depth"], w["backend"]), reverse=known)
    facts = [] if by_id else inside(name)
    # a way that needs a file from a tool this project can't vouch for isn't what works today
    sure = [w for w in ways if not w.get("needs")]
    best = max(sure, key=lambda w: w["depth"], default=None) if known else None
    notes = [k["note"] for k in what if k.get("note")]
    further = next((k["next"] for k in what if k.get("next")), None) or (best["next"] if best else None) or (
        "Save one recording with its own tool and try it: python3 explorer.py why FILE --on trace. If the format isn't read, perf/ADDING_HARDWARE.md says how to add a backend; nothing outside its folder changes." if known else
        "Find out three things: does it run Linux, what can its profiler save, and which instruction set does it have. Each opens the way of that number above.")
    return {"asked": str(asked)[:LONGEST], "known": known, "what": next((k["what"] for k in what if k["what"]), "") if what else backends.load(name).TITLE if by_id else "a processor a backend here names" if fits else None,
            "depth": best["depth"] if best else None, "ways": ways, "inside": facts, "notes": notes, "next": further, "says": says(str(asked)[:LONGEST], known, best, ways, facts)}


def way(r) -> dict:
    return {k: r[k] for k in ("depth", "backend", "state", "can", "cannot", "do", "next", "needs") if k in r}


def says(asked, known, best, ways, facts) -> str:
    if not known:
        return f"Nothing here knows the name {asked}, so nothing is claimed about it. These ways don't depend on the name: each says what it needs."
    if not best:
        return f"There is no way into {asked} that works by itself today. A file from its own tool can be read, if it is in a format this knows."
    return f"For {asked} this goes to depth {best['depth']} today, {DEPTHS[best['depth']]}: {best['can']}. " + {"untested": "It was never checked on the real hardware.", "measured": "That was measured on that hardware here.",
        "recorded": "Real files of some tools were read here; the others' formats only from their documentation."}.get(best["state"], f"That is {STATES[best['state']]}.") + (f" What is inside it is written down too ({len(facts)} in chips/)." if facts else "")


def unbacked(name) -> list[str]:
    """What a backend claims in DEPTHS that its code and tests don't show, in words."""
    mod, bad = backends.load(name), []
    folder = backends.HERE / name
    cases = folder / "planted" / "cases.json"
    planted = json.loads(cases.read_text(encoding="utf-8")) if cases.exists() else []
    sources = {t["source"] for t in mod.targets()}
    proven = [x for x in backends.languages(mod) if x["state"] == "proven"]
    for i, r in enumerate(rows(mod)):
        w = f"DEPTHS[{i}]"
        gone = [k for k in NEEDS if k not in r or k not in ("names",) and not r[k]]
        if gone:
            bad.append(f"{w} has no {', '.join(gone)}")
            continue
        if r["depth"] not in DEPTHS or r["state"] not in STATES:
            bad.append(f"{w}: depth is 1 to 5 and state one of {', '.join(STATES)}")
            continue
        try:
            re.compile(r["names"])
        except re.error as err:
            bad.append(f"{w}.names: {err}")
        if not r["names"] and not set(r.get("for", ())) <= set(GIVES) or not r["names"] and not r.get("for"):
            bad.append(f"{w} names no processor")
        for p in r["proof"]:
            if not test_exists(p):
                bad.append(f"{w}.proof: there is no test {p}")
        if r["state"] == "measured":
            if "measured" not in sources:
                bad.append(f"{w} says measured, and no target of this backend is")
            if len(planted) < 10:
                bad.append(f"{w} says measured, with only {len(planted)} planted programs")
            if backends.languages(mod) and not proven:
                bad.append(f"{w} says measured, and none of its languages is proven")
        if r["state"] == "recorded" and "recorded" not in sources:
            bad.append(f"{w} says recorded, and no target of this backend is")
        if r["state"] == "simulated" and not sources & {"simulated", "modelled"}:
            bad.append(f"{w} says simulated, and no target of this backend is")
        if r["state"] == "untested" and not (r["cannot"] or "").strip():
            bad.append(f"{w} is untested and doesn't say what that leaves open")
        if r["depth"] == 1 and not (getattr(mod, "PROGRAMS", False) or mod.SUFFIXES):
            bad.append(f"{w} says any program, and it takes neither a command nor a recording")
        if r["depth"] == 2 and not mod.SUFFIXES:
            bad.append(f"{w} says recordings, and it takes no file")
        if r["depth"] == 4 and not planted:
            bad.append(f"{w} says causes from counters, with no planted program")
    return bad


def test_exists(where) -> bool:
    """`path/from/the/root.py::Class.test_name` is a test, by its source."""
    file, _, rest = str(where).partition("::")
    cls, _, test = rest.partition(".")
    f = ROOT / file
    if not f.is_file() or not test.startswith("test"):
        return False
    tree = ast.parse(f.read_text(encoding="utf-8"))
    return any(isinstance(c, ast.ClassDef) and c.name == cls and any(isinstance(x, ast.FunctionDef) and x.name == test for x in c.body) for c in tree.body)
