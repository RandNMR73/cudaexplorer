"""The chips in the terminal, for other programs, and for the browser page.

    python3 explorer.py chips                         every chip there are facts about
    python3 explorer.py chips apple_m3                its units with sizes, latencies, rates and limits, and where each comes from
    python3 explorer.py chips apple_m3 --unit l1d     one unit and what is in it (--kind measured, --find latency)
    python3 explorer.py ask 'add x4, x4, x5'          how long instructions take on this Mac, measured now
    python3 explorer.py ask 'ldr x0, [x1, x0]' --size 16K..64M                     for a range of memory sizes
    python3 explorer.py ask 'ldr x4, [x1]; .rept {n}; nop; .endr' --sweep n=0..64:8     for a range of any number in the text
    python3 explorer.py ask --help                    all it takes

Add --json for other programs. chips/FORMAT.md says how to add a chip.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path


def beside(name):
    """A module of this folder under a name of its own: other folders have a cli.py and a check.py too."""
    full = "chips_" + name
    if full not in sys.modules:
        spec = importlib.util.spec_from_file_location(full, Path(__file__).resolve().parent / f"{name}.py")
        sys.modules[full] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules[full])
    return sys.modules[full]


book, ask = beside("book"), beside("ask")


class Refused(ValueError):
    pass


def atlas():
    """The instruction atlas's engine, for links."""
    if "isa_engine" not in sys.modules:
        spec = importlib.util.spec_from_file_location("isa_engine", Path(__file__).resolve().parents[1] / "isa/engine.py")
        sys.modules["isa_engine"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules["isa_engine"])
    return sys.modules["isa_engine"]


# ---------------------------------------------------------------- for the browser page and for agents

def question(body):
    """ask() with the arguments of a request, each of the type it must be."""
    def text(k):
        v = body.get(k)
        if v is not None and not isinstance(v, (str, int)) or isinstance(v, bool):
            raise Refused(f"{k} must be text or a whole number.")
        return None if v in (None, "") else str(v)
    copies = text("copies")
    if copies and (not copies.isdigit() or not int(copies)):
        raise Refused("copies must be a whole number.")
    put = body.get("set") or {}
    if not isinstance(put, dict) or not all(isinstance(v, (int, str)) for v in put.values()):
        raise Refused("set must be names with numbers.")
    return ask.ask(text("code") or "", text("setup") or "", swept(text("sweep")), text("size"), text("step"), int(copies) if copies else None, text("cores") or "PE",
                   {k: ask.number(v) for k, v in put.items()}, anyway=body.get("anyway") is True)


def swept(text):
    """{"name", "values"} of name=values."""
    if not text:
        return None
    name, eq, values = text.partition("=")
    if not eq:
        raise Refused("Write a sweep as name=values, such as n=1,2,4 or n=100..800:50.")
    return {"name": name.strip().strip("{}"), "values": values}


def _call(f):
    def go(body):
        try:
            return f(body)
        except (book.Refused, ask.Refused) as err:
            raise Refused(str(err)) from None
    return go


def whole(body):
    id, doc = book.find(body.get("id") or "")
    return {**doc, "id": id, "sections": book.sections(doc), **book.family(id, doc)}


API = {"about": _call(lambda _: {**book.listing(), "here": ask.here(), "examples": ask.EXAMPLES}), "chip": _call(whole), "ask": _call(question)}


# ---------------------------------------------------------------- text

def n2(x):
    if x is None:
        return "not known"
    if isinstance(x, str):
        return x
    return f"{x:,}" if isinstance(x, int) else f"{x:,.4g}" if abs(x) < 1000 else f"{x:,.0f}"


def size(n):
    for k, u in ((30, "GB"), (20, "MB"), (10, "KB")):
        if n >= 1 << k and n * 4 % (1 << k) == 0:
            return f"{n / (1 << k):g} {u}"
    return f"{n:,} bytes"


def one_of(unit):
    return unit not in ("ns", "us", "ms", "ps") and unit.replace(" ", "").isalpha() and unit.endswith("s") and not unit.endswith("ss")


def amount(f):
    v, u = f["value"], f.get("unit_of")
    return n2(v) if v is None or isinstance(v, str) or not u else size(v) if u == "bytes" and isinstance(v, int) else f"{n2(v)} {u[:-1] if v == 1 and one_of(u) else u}"


def say_chip(doc, out):
    out += [f"{doc['name']} ({doc['maker']})" + (f"\n{doc['about']}" if doc.get("about") else ""), ""]
    kids = {}

    def where(f):
        on = book.elsewhere(f, doc["name"])
        return f"  ({on})" if on else ""

    def say(unit, pad):
        for f in [f for f in doc["facts"] if f["unit"] == unit]:
            out.append(f"{pad}{f['name']}: {amount(f)}{where(f)}" + (f" ({n2(f['spread'][0])} to {n2(f['spread'][1])})" if f.get("spread") else "") + f"  [{f['kind']}{', weak source' if f.get('weak') else ''}]" + (f"  {f['note']}" if f["value"] is None and f.get("note") else ""))
        for c in [c for c in doc.get("curves", []) if c["unit"] == unit]:
            out.append(f"{pad}{c['name']}" + (f", {c['series']}" if c.get("series") else "") + f": {len(c['points'])} points, {c['x']} to {c['y']}  [{c['kind']}]  (--json has them)")

    for u in doc["units"]:
        kids.setdefault(u["parent"] if any(x["id"] == u["parent"] for x in doc["units"]) else None, []).append(u)

    def one(u, deep):
        pad = "  " * deep
        out.append(f"{pad}{u['name']} [{u['id']}]" + (f", {n2(u['count'])} of them" if u["count"] not in (None, 1) else ""))
        say(u["id"], pad + "  ")
        for k in kids.get(u["id"], []):
            one(k, deep + 1)
    say(None, "")
    for u in kids.get(None, []):
        one(u, 0)
    for s in book.sections(doc):
        out += ["", s["name"]]
        for r in s["rows"]:
            out.append(f"  {r['name']} [{r['id']}]" + (f", {r['what']}" if r["what"] else "") + (f", then {', '.join(r['next'])}" if r["next"] else ""))
            for f in r["facts"]:
                out.append(f"    {f['name']}: " + (f"{f['bound']} " if f.get("bound") else "") + amount(f) + where(f) + (f" ({n2(f['spread'][0])} to {n2(f['spread'][1])})" if f.get("spread") else "") + f"  [{f['kind']}]"
                           + (f"  {f['note']}" if f["note"] and (f["value"] is None or "Worked out from" in f["note"]) else ""))
    out += ["", "--json has every source, date and note."]


def say_answer(d, out):
    out += ["; ".join(d["code"]), f"Measured on this {d['chip']}, {d['when']}. " + d["unit_of"][0].upper() + d["unit_of"][1:] + ", the middle of all samples, with where 8 in 10 of them lay."]
    name = d["sweep"]["name"] if d["sweep"] else None
    show = lambda x: size(x) if name in ("size", "step") else str(x)  # noqa: E731
    for c, got in d["cores"].items():
        out += ["", f"{ask.CORES[c].capitalize()} core, at {got['ghz']} GHz while it ran"]
        for p in got["points"]:
            out.append(f"  {show(p['x']) + ':':>12} " * bool(name) + f"{p['cycles']:>9.2f}  ({p['low']:.2f} to {p['high']:.2f})" + "" * p["steady"] + ("" if p["steady"] else "  didn't hold still"))
        for j in got["jumps"]:
            out.append(f"  From {show(j['from'])} to {show(j['to'])} it goes from {j['cycles'][0]:.1f} to {j['cycles'][1]:.1f} cycles.")
    for w in d["warnings"]:
        out.append(("" if out[-1] == "" else "\n") + ("Don't trust this: " if not d["trusted"] else "Note: ") + w + ".")
    out += ["", f"Other programs kept {d['busy']:.0%} of the cores busy." + (f" Busiest: {', '.join(d['busiest'])}." if d["busiest"] else ""), "Again: " + d["again"]]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    verb, rest = (argv[0], argv[1:]) if argv[:1] in (["chips"], ["ask"]) else ("chips", argv)
    out = []
    try:
        if verb == "ask":
            p = argparse.ArgumentParser(prog="explorer.py ask", description=ask.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
            p.add_argument("code", nargs="+", help="the instructions, with ; between them")
            p.add_argument("--setup", help="instructions to run once before the loop")
            p.add_argument("--sweep", help="a number in the text and its values: n=1,2,4 or n=100..800:50 (steps) or n=1..64 (doubling)")
            p.add_argument("--size", help="how much memory x1 points to, or a range: 16K..64M (16K when left out)")
            p.add_argument("--step", help="how far apart the places in the ring are, or a range (a cache line when left out)")
            p.add_argument("--copies", help="copies of the instructions in one pass (enough for 96 when left out)")
            p.add_argument("--set", action="append", default=[], metavar="NAME=NUMBER", help="another number in the text")
            p.add_argument("--cores", help="P, E or PE (both when left out)")
            p.add_argument("--anyway", action="store_true", help="answer even when the Mac is too busy to trust it")
            p.add_argument("--json", action="store_true")
            a = p.parse_args(rest)
            if any("=" not in x for x in a.set):
                raise Refused("Write --set NAME=NUMBER.")
            d = API["ask"]({**{k: getattr(a, k) for k in ("setup", "sweep", "size", "step", "copies", "cores", "anyway")}, "code": "\n".join(a.code), "set": dict(x.split("=", 1) for x in a.set)})
            if not a.json:
                say_answer(d, out)
        else:
            p = argparse.ArgumentParser(prog="explorer.py chips", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
            p.add_argument("chip", nargs="?")
            p.add_argument("--unit", help="only this unit and what is in it")
            p.add_argument("--kind", help="only what is measured, documented, modelled or unknown")
            p.add_argument("--find", help="only facts with these words")
            p.add_argument("--json", action="store_true")
            a = p.parse_args(rest)
            if a.chip:
                id, doc = book.find(a.chip)
                d = book.part(doc, a.unit, a.kind, a.find)
                if not a.json:
                    say_chip(d, out)
            else:
                if a.unit or a.kind or a.find:
                    raise Refused("Name a chip as well: chips ID --find WORDS.")
                d = book.listing()
                if not a.json:
                    wide = max([len(c["id"]) for c in d["chips"]], default=0)
                    out += [f"{c['id']:<{wide}}  {c['name']}, {c['maker']}: " + ", ".join(f"{n} {k}" for k, n in c["facts"].items()) for c in d["chips"]] or ["There are no chips here yet."]
                    out += [f"{f} can't be read: {why}" for f, why in d["broken"].items()]
    except (Refused, book.Refused, ask.Refused) as err:
        raise SystemExit(str(err)) from None
    try:
        print(json.dumps(d, ensure_ascii=False, indent=1) if a.json else "\n".join(out))
    except BrokenPipeError:
        sys.stderr.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
