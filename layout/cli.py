"""`explorer.py layout`, `data` and `parallel`: how structs lie in memory, which data a program waits for, and whether a loop's turns depend on each other."""
from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout_api as api  # noqa: E402
import layout_loop  # noqa: E402
import layout_shapes  # noqa: E402
from layout_run import called, percent, size  # noqa: E402
from layout_shapes import Refused  # noqa: E402

ABOUT = {"layout": """Every struct of a source file or a built program: offsets, holes, the cache lines its fields sit on, and a better order. Runs nothing.

  python3 explorer.py layout FILE...                   .c, .cpp, .rs or .swift files, or one built program with debug information
  python3 explorer.py layout FILE --struct NAME        only this one, whole""",
         "data": """Which data a program waits for, by variable and field, and what another layout would do.

  python3 explorer.py data FILE...                     a program: .c, .cpp, .rs or .swift files with a main. It is built, run and recorded here, without a network
  python3 explorer.py data SCRIPT.py                   a script's NumPy arrays: strides, order, copies, and the time of each operation
  python3 explorer.py data RECORDING.json.gz           a recorded launch of a CUDA kernel (a file, an id or an example of `launch`)
  python3 explorer.py data --list                      examples and the answers kept here

The addresses are recorded. Caches and every "what if" are modelled, and marked so.""",
         "parallel": """Do the turns of a loop depend on each other? For the inputs that run, not for every input. C and C++.

  python3 explorer.py parallel FILE:LINE               the line where the for or while stands. The file needs a main"""}


def table(rows, head, left=1):
    rows = [head, *[[str(c) for c in r] for r in rows]]
    wide = [max(len(r[i]) for r in rows) for i in range(len(head))]
    return ["  " + "  ".join(c.ljust(w) if i < left or i == len(head) - 1 and not c[:1].isdigit() else c.rjust(w) for i, (c, w) in enumerate(zip(r, wide))).rstrip() for r in rows]


def picture(fields, total, width=64, most=6):
    """A struct over its cache lines, a character for every two bytes: # used most, + used, . never, a space for a hole."""
    top, out = max((f.get("reads", 0) + f.get("writes", 0) for f in fields), default=0), []
    for line in range(min(most, (total + 127) // 128)):
        row = []
        for b in range(line * 128, min(total, line * 128 + 128), 128 // width):
            f = next((f for f in fields if f["at"] <= b < f["at"] + max(1, f["bytes"])), None)
            n = f.get("reads", 0) + f.get("writes", 0) if f else 0
            row.append(" " if f is None else "." if not n else "#" if n > top / 2 else "+")
        out.append(f"  line {line}  |{''.join(row)}|")
    return out + ([f"  … {(total + 127) // 128 - most} lines more"] if total > most * 128 else [])


def advice(doc):
    out = []
    for i, n in enumerate(doc["next"]):
        most = f" At most {percent(n['at_most'])} of the time" + (" (modelled)." if n["source"] == "modelled" else ".") if n["at_most"] is not None else ""
        out += [f"  {i + 1}. {n['try']}", f"     {n['why']}{most}"] + [f"     Careful: {c}" for c in n["careful"][:3]]
    return ["", "What to try"] + out if out else ["", "Nothing to change was found."]


def notes(doc):
    return ["", "Good to know"] + [f"  - {n}" for n in doc["notes"]]


def show_layout(doc, only=None):
    out = []
    for s in doc["structs"]:
        spot = f"  {Path(s['file']).name}:{s['line']}" if s["file"] and s["line"] else ""
        out += [f"{s['kind']} {s['name']}, {s['bytes']} bytes on {s['lines']} cache line{'s' * (s['lines'] != 1)}, {s['lost']} lost to holes{spot}"]
        if only or s["lost"] or s["better"] or len(doc["structs"]) <= 6:
            rows = [(f["at"], [f["at"], f["bytes"] if f["bits"] is None else f"{f['bits']} bits", f["name"], f["type"]]) for f in s["fields"]] + [(h["at"], [h["at"], h["bytes"], "(hole)", ""]) for h in s["holes"]]
            out += table([r for _, r in sorted(rows, key=lambda x: x[0])], ["at", "bytes", "field", "type"], 0)
        if s["better"]:
            out += [f"  Better: {', '.join(s['better']['order'])}. {s['better']['bytes']} bytes, {s['bytes'] - s['better']['bytes']} fewer." if s["changeable"] else f"  Another order would take {s['better']['bytes']} bytes, but it can't be changed safely:"]
        out += [f"  {'Fixed' if a['stops'] else 'Careful'}: {a['why']}" for a in s["against"] if s["better"] or a["stops"]] + ([f"  {s['note']}"] if s.get("note") else []) + [""]
    return "\n".join([*out, *([f"{doc['left_out']} structs from headers and libraries are left out."] if doc["left_out"] else []), *notes(doc)[1:]])


def show_data(doc):
    out = [doc["answer"], ""]
    if doc["kind"] == "arrays":
        out += table([[s["line"], s["text"][:44], percent(s["share"]), s["times"], "–" if s["line_use"] is None else percent(s["line_use"]), size(s["copied"]) if s["copied"] else "–"] for s in doc["sites"][:14]], ["line", "operation", "time", "times", "of a line used", "copied"], 2)
        return "\n".join(out + advice(doc) + notes(doc))
    if doc["kind"] == "launch":
        out += table([[a["name"], a["element"], percent(a["used"]), percent(a["line_used"]), ", ".join(f["name"] for f in a["fields"] if f["reads"] + f["writes"])[:40] or "–"] for a in doc["arrays"]], ["array", "bytes apart", "of a sector used", "of a line used", "fields used"])
        for a in doc["arrays"]:
            if a["aos"]:
                out += ["", f"{a['name']}, one element"] + picture(a["fields"], a["element"])
        out += ["", *table([[s["name"], s["accesses"], size(s["bytes"]), percent(s["sector_use"])] for s in doc["spaces"]], ["memory", "accesses", "bytes touched", "of its sectors used"])]
        return "\n".join(out + advice(doc) + notes(doc))
    out += table([[called(o)[:70], percent(o["wait"]), "–" if o["line_use"] is None else percent(o["line_use"]), f"{o['l1_misses']:,}", f"{o['accesses']:,}"] for o in doc["objects"][:10]], ["data", "of the waiting (modelled)", "of a line used", "first-cache misses (modelled)", "accesses (recorded)"])
    for o in [o for o in doc["objects"][:4] if o["fields"] and (o["wait"] >= 0.03 or o["taken"])]:
        out += ["", f"{o['type']}, {o['element']} bytes, as {o['name']} uses it (# most, + some, . never)"] + picture(o["fields"], o["element"])
        used = [f for f in sorted(o["fields"], key=lambda f: -f["reads"] - f["writes"]) if f["reads"] + f["writes"]]
        out += ["  " + ", ".join(f"{f['name']} {f['reads'] + f['writes']:,}" for f in used[:8]) + (f". Never used: {', '.join(o['unused'][:8])}" if o["unused"] else "")]
        if o["together"]:
            out += [f"  {percent(t['share'])} of the visits use {', '.join(t['fields'][:8]) or 'only padding'}" for t in o["together"][:3]]
        out += [f"  {p['file']}:{p['line']}  {percent(p['wait'])} of the waiting, {'writes' if p['writes'] else 'reads'} {', '.join(p['fields'][:3]) or o['name']}, {p['step']}" for p in o["places"][:3] if p["line"]]
    for f in [f for f in doc["fights"] if f["false"]][:3]:
        side = lambda s: f"{s['name']}[{s['element']}]{'.' + s['field'] if s['field'] else ''} ({s['who']})"  # noqa: E731
        out += ["", f"On one cache line, but not the same bytes: {side(f['mine'])} and {side(f['theirs'])}. Taken {f['times']:,} times (modelled)."]
    out += advice(doc)
    no = [t for t in doc["tried"] if t["verdict"] != "better"]
    if no:
        out += ["", "Tried in the model and turned down"] + [f"  - {t['name']}: {t['what']}. The waiting would be {percent(t['waiting'])} of what it is." for t in no[:6]]
    return "\n".join(out + notes(doc))


def show_loop(doc):
    out = [doc["answer"], "", f"  {doc['turns']:,} turns in {doc['entries']:,} time{'s' * (doc['entries'] != 1)}; {percent(doc['share'])} of the program's loads and stores."]
    if doc["stops"]:
        out += ["", "In the way"] + [f"  - {s['what']}: {s['why']} ({s['source']})" for s in doc["stops"][:10]]
    if doc["needs"]:
        out += ["", "To take care of"] + [f"  - {s['what']}: {s['how']}. {s['why'][:1].upper()}{s['why'][1:]} ({s['source']})" for s in doc["needs"][:10]]
    return "\n".join(out + (["", "Next"] + [f"  {n}" for n in doc["next"]] if doc["next"] else []) + notes(doc))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    what = argv.pop(0) if argv[:1] and argv[0] in ABOUT else "data"
    ap = argparse.ArgumentParser(prog=f"explorer.py {what}", description=ABOUT[what], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", metavar="FILE")
    ap.add_argument("--json", action="store_true", help="the same as data")
    ap.add_argument("--flags", default="", help='the compiler\'s flags, such as "-O3 -lm"')
    ap.add_argument("--page", action="store_true", help="open the page on it")
    ap.add_argument("--no-browser", action="store_true", help="with --page: only print its address")
    ap.add_argument("--port", type=int, default=None)
    if what == "layout":
        ap.add_argument("--struct", metavar="NAME")
    else:
        ap.add_argument("--args", default="", help="the program's own arguments, in quotes")
        ap.add_argument("--seconds", type=int, default=None, help="how long the plain program may take (60)")
        ap.add_argument("--room", type=int, default=None, help="how many stretches of a million loads and stores to keep, 16 MB each. A longer run is sampled evenly")
    if what == "data":
        ap.add_argument("--list", action="store_true", help="examples and the answers kept here")
    if what == "parallel":
        ap.add_argument("--line", type=int, help="the loop's line, instead of FILE:LINE")
    a = ap.parse_args(argv)
    try:
        flags = shlex.split(a.flags)
        if what == "data" and a.list:
            s = api.state({})
            print(json.dumps(s, indent=1) if a.json else "\n".join(["Examples"] + [f"  {x['id']:<12}{x['title']}. {x['what']}" for x in s["examples"]] + ["Kept here"] + ([f"  {x['id']:<22}{x['title']}" for x in s["kept"]] or ["  none yet"])))
            return 0
        doc = None
        if not a.files and not a.page:
            ap.print_help()
            return 2
        if a.files:
            if what == "layout":
                doc = layout_shapes.shapes(a.files, flags, a.struct)
            elif what == "parallel":
                m = re.fullmatch(r"(.+):(\d+)", a.files[0])
                line = a.line or (int(m[2]) if m else None)
                if not line:
                    raise Refused("Say at which line the loop begins: FILE:LINE")
                doc = layout_loop.loop([m[1] if m else a.files[0], *a.files[1:]], line, shlex.split(a.args), flags, **{k: v for k, v in (("room", a.room), ("seconds", a.seconds)) if v})
            else:
                files = a.files
                if len(files) == 1 and re.fullmatch(r"(data|arrays|launch)-[0-9a-f]{10}", files[0]):
                    doc = api.saved(files[0])
                elif len(files) == 1 and files[0] in api.EXAMPLES and not Path(files[0]).exists():
                    files = [api.asked({"example": files[0]})[0][0]]
                doc = doc or api.answer(files, shlex.split(a.args), flags, seconds=a.seconds, room=a.room)
    except (Refused, OSError, ValueError) as err:
        raise SystemExit(str(err)) from None
    if a.page:
        ident = api.keep(doc) if doc else None
        sys.path.append(str(Path(__file__).resolve().parents[1] / "cpu"))
        import control
        port = control.ensure(a.port or control.PORT)["port"]
        url = f"http://127.0.0.1:{port}/data/" + (f"#{ident}" if ident else "")
        print(url)
        control.say_outdated()
        if not a.no_browser:
            webbrowser.open(url)
        return 0
    print(json.dumps(doc, indent=1) if a.json else {"layout": lambda d: show_layout(d, a.struct if what == "layout" else None), "data": show_data, "parallel": show_loop}[what](doc))
    return 1 if doc.get("failed") else 0


if __name__ == "__main__":
    raise SystemExit(main())
