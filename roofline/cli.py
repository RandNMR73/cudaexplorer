"""`explorer.py roofline`: whether arithmetic or memory limits a piece of code, how far it is from that limit, and what to do next."""
from __future__ import annotations

import argparse
import json
import sys
import textwrap
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ceilings  # noqa: E402
import reading  # noqa: E402
import roofline_api as api  # noqa: E402
from ceilings import Refused  # noqa: E402

DESCRIPTION = """Whether arithmetic or memory limits a piece of code, how far it is from that limit, and what to do next.

  python3 explorer.py roofline                          the page, on an example
  python3 explorer.py roofline FILE.c[:FUNCTION]        count and time a C or C++ function and each of its loops on this Mac
  python3 explorer.py roofline FILE.cl --chip gfx942    an OpenCL or HIP kernel in AMD's emulator: counts, and no time
  python3 explorer.py roofline particles                a recorded launch of a CUDA kernel: a file, an id or an example of `launch`
  python3 explorer.py roofline REPORT_FOLDER            a Tenstorrent performance report, an operation at a time
  python3 explorer.py roofline POINTS.json              points counted elsewhere (roofline/FORMAT.md)
  python3 explorer.py roofline --answer last            what a saved answer of `why` is about
  python3 explorer.py roofline --compare BEFORE AFTER   two attempts, by their ids from --list
  python3 explorer.py roofline --ceilings [CHIP]        the most a chip can do, and where each number comes from
  python3 explorer.py roofline --list                   the results kept here

Add --text or --json to print it instead of opening the page. Each result is kept, so that the next attempt can be compared with it.
Every number says whether it was measured, counted, published by the maker, modelled or simulated, or that nobody knows. docs/ROOFLINE.md explains how to read it."""


def wrap(text, by="  "):
    return textwrap.wrap(str(text), 110, initial_indent=by, subsequent_indent=by)


def big(x, unit):
    if x is None:
        return "not known"
    for size, name in ((1e15, "P"), (1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k")):
        if x >= size:
            return f"{x / size:.3g} {name}{unit}"
    return f"{x:.3g} {unit}"


def spent(p):
    if p.get("seconds") is None:
        return "no time"
    if p.get("unit") == "cycles":
        return f"{p['seconds']:,.0f} cycles"
    for size, name in ((1, "s"), (1e-3, "ms"), (1e-6, "us")):
        if p["seconds"] >= size:
            return f"{p['seconds'] / size:.3g} {name}"
    return f"{p['seconds'] * 1e9:.3g} ns"


def show_point(p, chip) -> list:
    r = p["reading"]
    head = f"{p['name']}: {spent(p)}" + (f", {p['share']:.0%} of the whole" if p.get("share") is not None else "") + (f", {big(p['rate'], 'op/s')}" if p.get("rate") else "")
    out = ["", head, *wrap(r["says"])]
    if r["limits"]:
        out.append("  Its limits, closest first")
        for x in r["limits"]:
            out.append(f"    {min(9.99, x['share']):>6.1%}  {x['what']}   [count {x['count']}, ceiling {' and '.join(x['ceiling_source']) or 'not known'}]")
    if r["steps"]:
        out.append("  What to go after, in order")
        for i, s in enumerate(r["steps"], 1):
            most = f" At most {reading._times(s['most'])}" + (f", if {s['if']}" if s["if"] else ".") if s["most"] else f" How much it gives isn't known{', and only if ' + s['if'] if s['if'] else '.'}"
            out += wrap(f"{i}. {s['do']}{most}", "    ")
    for name, rows in (("Certain", r["certain"]), ("Not certain", r["uncertain"])):
        if rows:
            out.append(f"  {name}")
            out += [y for x in rows for y in wrap("- " + x, "    ")]
    inten = ", ".join(f"{v:.3g} at {ceilings.level_said(chip, k)}" for k, v in p["intensity"].items())
    if inten:
        out.append(f"  Operations a byte: {inten}")
    return out


def show(doc) -> str:
    scope = next((s["name"] for s in doc["chip"]["scopes"] if s["id"] == doc["cores"]), None)
    out = [f"{doc['title']}, on {doc['on']}" + (f", {scope}" if scope else "") + (f", n = {doc['n']:,}" if doc.get("n") else "")]
    for p in doc["points"]:
        out += show_point(p, doc["chip"])
    if doc["log"]:
        out += ["", f"Over time: {len(doc['log'])} stretches"]
        for x in doc["log"][:12]:
            out.append(f"  {x['start'] * 1e3:>9.3f} ms  {x['name']:<30} {min(9.99, x['share'] or 0):>6.1%} of {x['what'] or 'nothing known'}")
        if len(doc["log"]) > 12:
            out.append(f"  and {len(doc['log']) - 12} more: --json --all has them")
    if doc["notes"]:
        out += ["", "Notes"] + [y for n in doc["notes"] for y in wrap("- " + n)]
    return "\n".join(out + ["", f"Kept as {doc['id']}. After a change: {api.PROG} FILE --text, then {api.PROG} --compare {doc['id']} last"])


def show_compare(c) -> str:
    out = [f"Before: {c['titles'][0]} ({c['before']})", f"After:  {c['titles'][1]} ({c['after']})"]
    for p in c["points"]:
        out += ["", f"{p['name']}: {p['says']}"] + [y for x in p["changes"] for y in wrap("- " + x)]
    return "\n".join(out + ([""] + [y for n in c["notes"] for y in wrap(n, "")] if c["notes"] else []))


def show_chip(chip) -> str:
    out = [f"{chip['name']}: the most it can do"]
    for s in chip["scopes"]:
        rows = [c for c in chip["ceilings"] if c["cores"] == s["id"]]
        if rows:
            out += ["", s["name"][:1].upper() + s["name"][1:]]
        for c in sorted(rows, key=lambda c: (c["kind"], [x["id"] for x in chip["levels"]].index(c["level"]) if c["kind"] == "bytes" else 0, -c["value"])):
            name = c["name"] if c["kind"] == "arithmetic" else f"{ceilings.level_said(chip, c['level'])}, {c['mix']}"
            out.append(f"  {big(c['value'], 'op/s' if c['kind'] == 'arithmetic' else 'B/s'):>12}  {name}   [{c['source']}: {c['from']}]")
    return "\n".join(out + ["", "Not known"] + [y for u in chip["unknown"] for y in wrap(f"- {u['id']}: {u['why']}")])


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    argv = argv[1:] if argv[:1] == ["roofline"] else argv
    ap = argparse.ArgumentParser(prog="explorer.py roofline", description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="?", metavar="FILE", help="FILE or FILE:FUNCTION, a report's folder, a recorded launch, or the id of a kept result")
    ap.add_argument("--answer", metavar="ID", help="instead of FILE: a saved answer of `why`, or last")
    ap.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"), help="two kept results")
    ap.add_argument("--ceilings", nargs="?", const="", metavar="CHIP", help="a chip's ceilings alone; without CHIP, this Mac's")
    ap.add_argument("--list", action="store_true", help="the results kept here")
    ap.add_argument("--function", metavar="NAME", help="the function, when the file has several")
    ap.add_argument("--n", type=int, help="the size to run with. Where a function stands depends on it: data that fits a cache never reaches memory")
    ap.add_argument("--chip", metavar="CHIP", help="for .cl and .hip: gfx90a, gfx942, gfx950, gfx1100 or gfx1201")
    ap.add_argument("--flags", help="the compiler's flags; -O3 without")
    ap.add_argument("--compiler", help="for C and C++: clang, or another that `explorer.py` lists")
    ap.add_argument("--text", action="store_true", help="print it instead of opening the page")
    ap.add_argument("--json", action="store_true", help="the same as data")
    ap.add_argument("--all", action="store_true", help="with --json: the time axis, the source and every ceiling too")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--no-browser", action="store_true", help="only print the page's address")
    a = ap.parse_args(argv)
    if a.n is not None and a.n < 1:
        ap.error("--n must be 1 or more")
    printing, place = a.text or a.json, ""
    try:
        if a.list:
            s = api.kept()
            print(json.dumps(s, indent=1) if a.json else "\n".join([f"{x['id']:<52} {time.strftime('%Y-%m-%d %H:%M', time.localtime(x['when']))}  {x['title']}, on {x['on']}" for x in s] or [f"Nothing is kept yet. Start with: {api.PROG} FILE.c --text"]))
            return 0
        if a.ceilings is not None:
            chip = ceilings.load(a.ceilings or ceilings.here() or "this computer")
            print(json.dumps(chip, indent=1) if a.json else show_chip(chip))
            return 0
        if a.compare:
            two = [api.find(x) for x in a.compare]
            c = api.compare(*two)
            if printing:
                print(json.dumps(c, indent=1) if a.json else show_compare(c))
                return 0
            place = f"before={two[0]['id']}&id={two[1]['id']}"
        elif a.what or a.answer:
            if a.what and a.answer:
                raise Refused("Give a file or --answer, not both.")
            doc = asked(a)
            if printing:
                print(json.dumps(doc if a.all else api.brief(doc), indent=None if a.all else 1) if a.json else show(doc))
                return 0
            place = f"id={doc['id']}"
        elif printing:
            raise Refused(f"Say what to look at, such as {api.PROG} FILE.c --text")
    except (Refused, OSError) as err:
        raise SystemExit(str(err)) from None
    sys.path.append(str(Path(__file__).resolve().parents[1] / "cpu"))
    import control
    port = control.ensure(a.port or control.PORT)["port"]
    url = f"http://127.0.0.1:{port}/roofline/" + (f"#{place}" if place else "")
    print(url)
    control.say_outdated()
    if not a.no_browser:
        webbrowser.open(url)
    return 0


def asked(a) -> dict:
    more = {"function": a.function, "chip": a.chip, "n": a.n, "flags": a.flags, "compiler": a.compiler}
    if a.answer:
        return api.make({"answer": a.answer, **more})
    what = a.what
    if not Path(what).exists() and ":" in what:
        what, _, more["function"] = what.rpartition(":")
    if Path(what).exists():
        return api.make({"file": str(Path(what).resolve()), **more})
    if "/" in what or Path(what).suffix in (*api.C, *api.AMD, ".cu", ".csv"):
        raise Refused(f"There is no file {what}.")
    try:
        return api.find(what)
    except Refused as mine:
        try:
            return api.make({"launch": what, **more})
        except Refused as err:
            raise Refused(f"{mine} {err}") from None


if __name__ == "__main__":
    raise SystemExit(main())
