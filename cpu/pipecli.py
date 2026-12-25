"""`core [CHIP] [FILE:FUNCTION]`: inside a processor core as text, or everything the view knows as JSON."""
from __future__ import annotations

import json
from pathlib import Path

import core
import deep
import deepcli

STAGES = (("front", "Front end"), ("middle", "Middle"), ("back", "Back end"), ("end", "End"))
VALUES = (("count", "how many"), ("size", "holds"), ("width", "a cycle"), ("packs", "each packs"), ("latency", "cycles"), ("rate", "each starts"), ("jumps", "taken jumps among them"), ("shared_by", "shared by"))


def said(f, chip, short=True):
    """A value, how it is known, and the chip it is about if that isn't `chip`."""
    if f.get("value") is None:
        return "not known"
    v = f["value"]
    return f"{'weak source: ' if f.get('weak') else ''}{'at least ' if f.get('least') else 'at most ' if f.get('most') else ''}{f'{v:,.2f}'.rstrip('0').rstrip('.') if isinstance(v, float) else f'{v:,}' if isinstance(v, int) else v}{' ' + f['unit'] if f.get('unit') else ''} ({', '.join(x for x in ('model' if f['kind'] == 'modelled' else f['kind'][0], deepcli.elsewhere(f, chip, short)) if x)})"


def chip_(got, which):
    name = got["name"]
    for c in got["cores"]:
        if which and c["id"] != which:
            continue
        print(f"\n{got['name']}, {c['name'].lower()}   (m) measured here, (model) fitted with the model, (d) published, (u) not known")
        for stage, name in STAGES:
            parts = [p for p in got["pipeline"] if p.get("core") == c["id"] and p["stage"] == stage]
            if parts:
                print(f"  {name}")
            for p in parts:
                print(f"    {p['id']:<15}{p['name'][:34]:<35}{', '.join(f'{n} {said(p[k], name)}' for k, n in VALUES if isinstance(p.get(k), dict))}{'  takes ' + ', '.join(p['takes']) if p['kind_of'] == 'unit' else ''}")


def part_(got, id_):
    p = next((p for p in got["pipeline"] if p["id"] == id_), None)
    if not p:
        raise core.Refused(f"{got['name']} has no part {id_}. It has: {', '.join(p['id'] for p in got['pipeline'])}.")
    name = got["name"]
    print(f"{p['name']}. {p['about']}")
    for k, n in VALUES:
        if isinstance(p.get(k), dict):
            for f in (p[k], *p[k].get("others", [])):
                s = f.get("spread")
                print(f"  {n:<13}{said(f, name, False):<34}  {f['kind']}{' by ' + f['by'] if f.get('by') else ''}{f', {s[0]:g} to {s[1]:g}' if s and s[0] != s[1] else ''}. {f['source']}")
                if f.get("note"):
                    print(f"  {'':<13}{f['note']}")
    for c in p.get("cases", []):
        print(f"  {c['text']:<28}{c['says']:<10}{c['kind']:<11}{c.get('note', '')}")
    if p.get("note"):
        print(p["note"])
    for c in got["curves"]:
        if c["part"] == id_:
            top = max(y for _, y in c["points"]) or 1
            print(f"\n{c['kind']}  {c['name']}: {c['y']} by {c['x']}{', the step is at ' + format(c['at'], ',') if c.get('at') else ''}")
            for x, y in c["points"]:
                print(f"  {x if isinstance(x, str) else format(x, ','):>24} {y:>9.2f} {'#' * round(44 * y / top)}")


def do(args):
    import pipe
    words = list(args.where)
    name = words.pop(0) if words and not Path(deep.parts(words[0])[0]).exists() and "." not in words[0] else None
    if len(words) > 1:
        raise core.Refused("Give a chip, a file, or a chip and then a file.")
    got = pipe.chip(name)
    if args.part:
        part_(got, args.part)
        return 0
    if not words:
        if args.json:
            print(json.dumps(got, indent=1))
            return 0
        print(got["about"])
        chip_(got, None if args.core in (None, "all") else args.core)
        for n in got["notes"]:
            print(n)
        print(f"\n`--part ID` shows everything known of one part, with its curve. Add a file to follow a loop through it.")
        return 0
    file, function = deep.parts(words[0])
    if file.endswith(".py"):
        raise core.Refused("This view is for C and C++. For Python: explorer.py asm FILE.")
    source = core.near(file)
    how = {"compiler": args.compiler, "target": args.target, "flags": args.flags, "lang": deep.language(file)}
    built = deep.listing(source, function, **how)
    asked, function = function, built["function"]["name"]
    loops = deep.loops_of(built)
    if not loops:
        raise core.Refused(f"{function} has no loop in this build. The compiler may have turned it into straight code or a library call.")
    pick = loops[0]
    if args.line:
        pick = next((x for x in loops if args.line in x["lines"]), None)
        if not pick:
            raise core.Refused(f"No loop of {function} has line {args.line} in it.")
    elif args.loop:
        if not 1 <= args.loop <= len(loops):
            raise core.Refused(f"{function} has {len(loops)} loops. Choose from 1.")
        pick = loops[args.loop - 1]
    call = {"source": source, "function": asked, **how}
    results = []
    for which in ([c["id"] for c in got["cores"]] if args.core == "all" else [args.core]):
        g = pipe.look(built, pick["start"], pick["end"], got["id"], which, max(0, args.first), max(1, min(24, args.turns)), call, args.real, args.wrong)
        if args.run:
            g["check"] = pipe.compare(call, built, pick["start"], pick["end"], g) if not g["unchecked"] else {"error": g["unchecked"]}
            if g["check"].get("state", int(g["behind"])) != int(g["behind"]):                          # show the state the run was in
                g = {**pipe.look(built, pick["start"], pick["end"], got["id"], which, max(0, args.first), max(1, min(24, args.turns)), call, args.real, args.wrong, True), "check": g["check"]}
                g["check"].update(pipe.weigh(g["check"], g))
        results.append(g)
    if args.json:
        print(json.dumps(results[0] if len(results) == 1 else results))
        return 0
    for g in results:
        text(got, g, f"{function}, the loop at line {pick['lines'][0] if pick['lines'] else '?'} ({loops.index(pick) + 1} of {len(loops)})")
    return 0


def pipe_full(name):
    return f"{name} {'all taken' if 'registers' in name else 'full'}"


def cause(c, names):
    return "used" if c == "used" else "unexplained" if c == "unexplained" else "wrong guesses" if c == "guess" else {"result": "waits for a result", "unit": "waits for a unit", "pair": "can't start together"}[c[5:]] if c.startswith("wait:") else "after a jump" if c == "front:jump" else "a branch changed its way" if c == "front:change" else "front end empty" if c.startswith("front") else pipe_full(names[c[5:]])


def times(g):
    return " or ".join(f"{x:.2f}" for x in g["states"]["cycles"]) if g["states"] else f"{g['cycles']:.2f}"


def text(got, g, title):
    names = g["names"]
    print(f"{title}, on the {next(c['name'] for c in got['cores'] if c['id'] == g['core']).lower()} of {got['name']}")
    print(f"modelled   {times(g)} cycles a turn, {g['instructions']} instructions, {g['ipc']} a cycle")
    c = g.get("check")
    if c:
        print(f"measured   {c['cycles']:.2f} cycles a turn. {c['says']}" if "cycles" in c else f"           {c['error']}")
        for n in c.get("notes", []):
            print(f"           {n}")
    elif g["unchecked"]:
        print(f"           {g['unchecked']}")
    if g["states"]:
        print(f"           {g['states']['text']}")
        print(f"           Shown below: {'once it has fallen behind' if g['behind'] else 'while it keeps up'}.")
    print(f"           {g['headline']}")
    for d in g["doubts"]:
        print(f"           {d}")
    total = g["slot_total"]
    extra = c["unexplained"] / g["cycles"] * total if c and c.get("unexplained") else 0
    print(f"\nWhere every slot went ({g['width']} a cycle, over {g['settled'][1] - g['settled'][0]:,} settled cycles)")
    for k, v in sorted(g["slots"].items(), key=lambda x: (x[0] != "used", -x[1])):
        why = [b for b in g["because"] if b["cause"] == k]
        print(f"  {v / (total + extra):6.1%} {'#' * round(30 * v / (total + extra)):<31}{cause(k, names):<30}{why[0]['text'] if why else ''}")
        for b in why[1:3]:
            print(f"  {'':<38}{'':<30}{b['text']}")
    if extra:
        print(f"  {extra / (total + extra):6.1%} {'#' * round(30 * extra / (total + extra)):<31}{'unexplained':<30}The run took longer than the model has a reason for.")
    print("\nThe least a turn could take, by each limit alone")
    for x in g["least"][:6]:
        print(f"  {x['cycles']:>7.2f}  {x['text']}")
    print(f"\nHow full each queue gets. {names[g['first']['queue']] + ' stops the core first, in cycle ' + format(g['first']['cycle'], ',') if g['first'] else 'None ever stops the core'}.")
    for q in sorted(g["queues"], key=lambda q: -q["lost"]):
        if q["most"]:
            marks = "".join(" .:-=+*#%@"[min(9, round(9 * v / q["size"]))] for v in q["over"][:: max(1, len(q["over"]) // 60)][:60])
            print(f"  {q['name'][:32]:<33}{q['usual']:>7.0f} usually {q['most']:>6,} at most of {q['size']:>6,}  |{marks}|{'  stops the core' if q['lost'] else ''}")
    print("\nBy instruction, in cycles on average: waiting for a place, for data, for a unit; from its place to leaving; slots lost behind it")
    for r in g["rows"]:
        where = "never ran" if r["how"] == "never ran" else "joined to the one before" if r["how"] == "joined" else "needs no unit" if r["how"] == "removed" else ", ".join(f"{u} {v:.0%}" for u, v in sorted(r["units"].items(), key=lambda x: -x[1])[:3])
        if 0 < r.get("runs", 1) != 1:
            where += f"   ran {r['runs']:.2f} times a turn"
        print(f"  {r['line'] or '?':>4}  {r['text'].replace(chr(9), ' ')[:34]:<35}{r['wait_place']:>7.1f}{r['wait_result']:>7.1f}{r['wait_unit']:>7.1f}{r['in_flight']:>7.0f}{r['lost']:>8.1%}  {where}")
    at = {r["row"]: r for r in g["rows"]}
    print(f"\nLife of turn {g['from'] + 1}" + (f" to {g['life'][-1]['turn'] + 1}" if g["life"] and g["life"][-1]["turn"] != g["from"] else "") + ": decoded, placed, data there, started, done, left")
    for s in g["life"]:
        nums = "".join(f"{'-' if s[k] is None or s['how'] != 'run' and k in ('ready', 'issued') else s[k]:>6}" for k in ("decoded", "renamed", "ready", "issued", "done", "retired"))
        print(f"  {at[s['row']]['text'].replace(chr(9), ' ')[:34]:<35}{nums}  {'; '.join(w['text'] for w in s['waits'])}")
    print()
    for x in g["sources"].values():
        print(f"{x['kind']:<11}{x['source']}")
    for t in [g["note"], *g["left_out"]]:
        print(t)
    print()
