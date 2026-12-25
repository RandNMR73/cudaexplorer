"""`cycles FILE:FUNCTION` and `memory FILE:FUNCTION`: the two close-up views as text, or everything they know as JSON."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import core
import deep

VERBS = ("cycles", "memory", "cache", "core")


def add(sub):
    c = sub.add_parser("cycles", help="a loop cycle by cycle: what each instruction waited for, the longest chain, what limits it (modelled)")
    m = sub.add_parser("memory", help="every load and store of one call: strides, lines, pages, reuse, lines two threads both write (measured)")
    k = sub.add_parser("cache", help="a chip's cache levels, and one call of a program through them: what each level found, and why the rest missed (modelled)")
    r = sub.add_parser("core", help="what is inside a processor core, front end to retirement; and one loop in it: where every slot of every cycle went (modelled)")
    r.add_argument("where", metavar="[CHIP] [FILE[:FUNCTION]]", nargs="*", help="a chip by its id, a file, or both. Without a file: the core alone. Without a chip: this Mac's")
    r.add_argument("--core", help="which kind of core, by id, such as e; the first when left out. --core all shows each")
    r.add_argument("--part", help="everything known of one part, by id, with the curve behind it")
    r.add_argument("--target", default="arm-native", choices=list(core.TARGETS))
    r.add_argument("--compiler", default="clang" if (core.LLVM / "clang").exists() else "apple-clang")
    r.add_argument("--flags", default="-O3", help="written --flags=-O2")
    r.add_argument("--loop", type=int, help="which loop, by its number; 1 is the busiest guess")
    r.add_argument("--line", type=int, help="the loop with this source line in it")
    r.add_argument("--first", type=int, default=0, help="the first turn whose instructions are listed, counted from 0")
    r.add_argument("--turns", type=int, default=1)
    r.add_argument("--real", action="store_true", help="use the addresses one call really touches and the way its branches really go, recorded here")
    r.add_argument("--wrong", type=int, metavar="N", help="what if a branch of the loop is guessed wrong once in N turns")
    r.add_argument("--run", action="store_true", help="measure the call too, and say how much of its time the model can't explain")
    r.add_argument("--json", action="store_true")
    for p in (c, m, k):
        p.add_argument("where", metavar="FILE[:FUNCTION]", nargs="?" if p is k else None, help="kernel or the only function, unless you name another" + (". Left out: the chip alone" if p is k else ""))
        p.add_argument("--target", default="arm-native", choices=list(core.TARGETS))
        p.add_argument("--compiler", default="clang" if (core.LLVM / "clang").exists() else "apple-clang")
        p.add_argument("--flags", default="-O3", help="written --flags=-O2")
        p.add_argument("--json", action="store_true")
    c.add_argument("--loop", type=int, help="which loop, by the number this prints; 1 is the busiest guess")
    c.add_argument("--line", type=int, help="the loop with this source line in it")
    c.add_argument("--cpu", help="apple_m3 or apple_m3:e for a core known part by part, a chip LLVM has a table for, such as neoverse-v2 or znver4, or measured-costs for the simpler model of this Mac. Without it: the best there is for this Mac")
    c.add_argument("--first", type=int, default=0, help="the first turn to show, counted from 0")
    c.add_argument("--turns", type=int, default=3)
    c.add_argument("--run", action="store_true", help="measure the call too, and put its cycles a turn beside the model's")
    m.add_argument("-n", type=int, help="the size, instead of the file's own")
    m.add_argument("--first", type=int, default=0, help="the first access to list one by one")
    m.add_argument("--count", type=int, default=0, help="how many to list, 4,096 at most a thread")
    m.add_argument("--warm", action="store_true", help="record a second call, with the caches as the first one left them")
    k.add_argument("--chip", help="whose caches, by id; this Mac's when left out. --chip list names them")
    k.add_argument("--core", help="the level a core's loads go to first, on a chip with several kinds, such as e_l1d")
    k.add_argument("-n", type=int, help="the size, instead of the file's own")
    k.add_argument("--warm", action="store_true", help="count a second call, with the caches as the first one left them")
    k.add_argument("--set", action="append", default=[], metavar="LEVEL.FIELD=VALUE", help="what if: another size, line, ways and so on, such as p_l1d.size=256K")


def do(args):
    if args.verb == "core":
        import pipecli
        return pipecli.do(args)
    if args.verb == "cache" and (args.chip == "list" or not args.where):
        return chip_(args)
    file, function = deep.parts(args.where)
    source = core.near(file)
    if file.endswith(".py"):
        raise core.Refused("These two views are for C and C++. For Python: explorer.py asm FILE.")
    how = {"compiler": args.compiler, "target": args.target, "flags": args.flags, "lang": deep.language(file)}
    return {"cycles": cycles_, "memory": memory_, "cache": cache_}[args.verb](args, source, function, how)


def tag(kind):
    return f"{kind:<11}"


def cycles_(args, source, function, how):
    import cycles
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
    cpu = args.cpu or (None if core.on_this_mac(built["target"]) else core.TARGETS[built["target"]].get("cpu") or "sapphirerapids")
    got = cycles.view(built, pick["start"], pick["end"], cpu, max(0, args.first), max(1, min(args.turns, 24)))
    got["loops"] = [{"loop": i + 1, "start": x["start"], "lines": x["lines"], "instructions": x["instructions"]} for i, x in enumerate(loops)]
    if args.run:
        got["check"] = cycles.beside({"source": source, "function": asked, **how}, built, pick["start"], pick["end"], got)
    if args.json:
        print(json.dumps(got, indent=1))
        return 0
    at = {r["row"]: r for r in got["rows"]}
    print(f"{function}, the loop at line {pick['lines'][0] if pick['lines'] else '?'} ({loops.index(pick) + 1} of {len(loops)}), {built['command']}")
    each = "{:.2g} to {:.2g}".format(*got["range"]) if got.get("range") else " or ".join(f"{x:.2f}" for x in got["states"]["cycles"]) if got["states"] else f"{got['cycles']:.2f}"
    print(f"{tag('modelled')}{each} cycles a turn on {got['cpu']['label']}, {got['instructions']} instructions")
    print(f"{'':<11}Model: {got['model']}.")
    for text in [got["unchecked"], got["states"] and got["states"]["text"], got["limit"]["text"], *got.get("doubts", [])]:
        if not text:
            continue
        print(f"{'':<11}{text}")
    if "check" in got:
        c = got["check"]
        print(f"{tag('measured')}{c['cycles']:.2f} cycles a turn. {c.get('says') or c['text']}" if "cycles" in c else f"{'':<11}{c['error']}")
        for note in c.get("notes", []):
            print(f"{'':<11}{note}")
    print("\nThe least a turn could take, by each limit alone")
    for b in got["bounds"][:6]:
        print(f"  {b['cycles']:>7.2f}  {b['text']} ({b['kind']})")
    steps = got["steps"]
    begin = min(int(min(s["in"] if got["first"] == 0 else s["start"] for s in steps)), int(min(s["start"] for s in steps)))
    end = min(begin + 110, int(max(max(s["end"], s["start"] + 1) for s in steps)) + 1)
    print("\n  . came in, waits for data    = could start, no unit free    # runs    - done, waits to leave in order    * on the longest chain")
    ruler = "".join(f"{c:<10}" for c in range(begin, end, 10))
    print(f"{'turn line':>10}   {'instruction':<34}{ruler}")
    for s in steps:
        bar = ""
        for c in range(begin, end):
            stop = max(s["end"], s["start"] + 1)
            bar += "#" if s["start"] - 0.5 <= c < stop - 0.5 else " " if c < int(s["in"]) or c > s["out"] else "." if c < s["could"] - 0.5 else "=" if c < s["start"] else "-"
        r = at[s["row"]]
        why = "; ".join(w["text"] for w in s["waits"])
        print(f"{s['turn'] + 1:>4} {r['line'] or '':>5} {'*' if r['chain'] else ' '} {r['text'].replace(chr(9), ' ')[:33]:<34}{bar.rstrip():<{end - begin}}  {why}".rstrip())
    print()
    for x in got["sources"].values():
        print(f"{tag(x['kind'])}{x['source']}")
    print(got["note"])
    return 0


def size(b):
    return f"{b / 1048576:g} MB" if b >= 1048576 else f"{b / 1024:g} KB" if b >= 1024 else f"{b} B"


def memory_(args, source, function, how):
    import memory
    got = memory.trace(source, **how, n=args.n, start=max(0, args.first), count=args.count or (1000 if args.json else 1), warm=args.warm, function=function)
    if args.json:
        print(json.dumps(got))
        return 0
    box = got["machine"]
    function = got["function"]
    if got.get("says"):
        print(got["says"])
    print(f"{function} at n = {got['n']:,}, {got['command']}{', second call' if got['warm'] else ', one call from empty caches'}")
    print(f"{tag('measured')}{got['accesses']:,} loads and stores, {got['lines']:,} lines of {box['line']} bytes, {got['pages']:,} pages of {size(box['page'])}")
    v = got["levels"]
    print(f"{tag('modelled')}{v['l1']:,} in the first cache, {v['l2']:,} in the second, {v['beyond']:,} beyond, {v['first']:,} never touched before")
    print("\nArrays (measured)")
    for a in got["arrays"]:
        use = f"{a['used'] / a['fetched'] * 100:.0f}% of the bytes of its lines used" if a["fetched"] else ""
        print(f"  {a['name']:<16}{size(a['bytes']) if a['bytes'] else '':>9}  {a['reads']:>10,} reads {a['writes']:>10,} writes  {a['lines']:>8,} lines {a['pages']:>6,} pages  {use}")
    print("\nInstructions (counts and steps measured; caches modelled: L1, L2, beyond, first touch)")
    rows = sorted(got["rows"], key=lambda r: -r["count"])
    for r in rows[:24]:
        x = r["levels"]
        print(f"  line {r['line'] or '?':>4}  {r['text'].replace(chr(9), ' ')[:34]:<35}{r['array'][:14]:<15}{r['count']:>10,}x  {r['pattern']['text']:<26}{x['l1']:>9,}{x['l2']:>8,}{x['beyond']:>8,}{x['first']:>8,}")
    if len(rows) > 24:
        print(f"  and {len(rows) - 24} more")
    print(f"\nOther lines touched since this one was last (measured). L1 holds {got['reuse']['l1_lines']:,}, L2 {got['reuse']['l2_lines']:,}")
    top = max([b["touches"] for b in got["reuse"]["bins"]] + [got["reuse"]["first"], 1])
    seen = [b for b in got["reuse"]["bins"] if b["touches"]]
    for b in seen:
        where = "L1" if b["to"] < got["reuse"]["l1_lines"] else "L2" if b["to"] < got["reuse"]["l2_lines"] else "beyond"
        label = f"{b['from']:,}" if b["from"] == b["to"] else f"{b['from']:,} to {b['to']:,}"
        print(f"  {label:>20}  {where:<7}{b['touches']:>11,}  {'#' * round(b['touches'] / top * 40)}")
    print(f"  {'first touch':>20}  {'':<7}{got['reuse']['first']:>11,}  {'#' * round(got['reuse']['first'] / top * 40)}")
    if len(got["threads"]) > 1:
        s = got["shared"]
        print(f"\n{len(got['threads'])} threads. Lines more than one of them writes while they run (measured): {s['other_bytes']:,} at different bytes, which is false sharing, and {s['same_bytes']:,} at the same bytes")
        for x in [x for x in got["sharing"] if x["writers"] > 1][:8]:
            who = "; ".join(f"thread {t['thread']} bytes {t['from']} to {t['to']}, {t['writes']:,} writes" for t in x["threads"])
            where = x["array"] + ("" if x["offset"] is None else f" + {x['offset']:,}")
            print(f"  {where}  {x['kind']}: {who}")
    if args.count:
        names = {r["row"]: r for r in got["rows"]}
        print("\n   access thread  line  instruction                        address           other lines since")
        for t in got["threads"]:
            for at, row, addr, far in t["seen"]:
                r = names[row]
                print(f"{at:>9} {t['id']:>6} {r['line'] or '?':>5}  {r['text'].replace(chr(9), ' ')[:34]:<35}{addr:#x}  {'first touch' if far < 0 else f'{far:,}'}")
    print()
    for n in got["notes"]:
        print(n)
    print(got["rule"])
    for x in got["sources"].values():
        print(f"{tag(x['kind'])}{x['source']}")
    return 0


MARKS = {"measured": "m", "documented": "d", "modelled": "~"}          # one each: measured and modelled share a first letter


def elsewhere(f, name, short=False):
    """chips/book.py's: which other chip a number is about."""
    if "chips_book" not in sys.modules:
        spec = importlib.util.spec_from_file_location("chips_book", Path(__file__).resolve().parents[1] / "chips/book.py")
        sys.modules["chips_book"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules["chips_book"])
    return sys.modules["chips_book"].elsewhere(f, name, short)


def said(level, key, default="?", chip=""):
    """A value with its unit, a mark for how it is known, and the chip it is about if that isn't `chip`."""
    f = level.get(key)
    if not isinstance(f, dict):
        return default
    if f.get("value") is None:
        return "not known"
    v = f["value"]
    return f"{f'{v:,.1f}'.rstrip('0').rstrip('.') if isinstance(v, float) else f'{v:,}' if isinstance(v, int) and not isinstance(v, bool) else v}{' ' + f['unit'] if f.get('unit') else ''} ({', '.join(x for x in (MARKS.get(f['kind'], f['kind']), elsewhere(f, chip, True) if chip else '') if x)})"


def levels_(chip):
    print(", ".join(f"({mark}) {kind}" for kind, mark in MARKS.items()))
    name = chip["name"]
    for x in chip["memory"]:
        s = x.get("shape")
        placing = f"{s['sets']:,} sets of {s['ways']}" if s and x["kind"] != "tlb" else "ways " + said(x, "ways", "not looked for", name) if x["kind"] == "cache" else ""
        late = "latency " + said(x, "latency", chip=name).replace("cycles more when it misses", "cycles a miss") if x.get("latency") else ""
        print(f"  {x['id']:<8} {x['name'][:22]:<22} {said(x, 'size', chip=name):<20} {'line ' + said(x, 'line', chip=name) if x.get('line') else '':<22} {placing:<19} {late:<29} {'then ' + x['next'] if x.get('next') else ''}".rstrip())


def chip_(args):
    import caches
    if args.chip == "list":
        got = caches.chips()
        print(json.dumps(got) if args.json else "\n".join(f"{x['id']:<16}{x['name']}" for x in got) or "None yet.")
        return 0
    got = caches.changed(caches.chip(args.chip), dict(x.split("=", 1) if "=" in x else (x, "") for x in args.set))
    if args.json:
        print(json.dumps(got, indent=1))
        return 0
    print(f"{got['name']}. {got['about']}")
    levels_(got)
    for c in got["curves"]:
        print(f"\n{tag(c['kind'])}{c['name']}{', ' + c['series'] if c.get('series') else ''}: {c['y']} by {c['x']}")
        print("  " + "  ".join(f"{size(x) if c['x'] == 'bytes' else x}: {y:g}" for x, y in c["points"]))
    for n in got["notes"]:
        print(n)
    return 0


WHY = {"first": "first touch", "capacity": "too big", "conflict": "badly placed", "taken": "taken by another core", "pushed": "dropped from below"}


def both(x, key, f=lambda v: f"{v:,}"):
    """A count under both rules: one number when they agree within 1%, else "low to high"."""
    get = lambda t: key(t) if callable(key) else t[key]  # noqa: E731
    a = get(x)
    b = get(x["random"]) if x.get("random") else a
    lo, hi = sorted((a, b))
    return f(a) if hi - lo <= .01 * abs(hi) else f"{f(lo)} to {f(hi)}"


def reasons(x, sep=", "):
    keys = [k for k in WHY if x["reasons"].get(k) or (x.get("random") or x)["reasons"].get(k)]
    return sep.join(f"{both(x, lambda t, k=k: t['reasons'][k])} {WHY[k]}" for k in keys)


def cache_(args, source, function, how):
    import caches
    got = caches.look(args.chip, args.core, dict(x.split("=", 1) if "=" in x else (x, "") for x in args.set), source=source, function=function, n=args.n, warm=args.warm, **how)
    if args.json:
        print(json.dumps(got))
        return 0
    function = got["function"]
    if got["says"]:
        print(got["says"])
    print(f"{function} at n = {got['n']:,}, {got['command']}{', second call' if got['warm'] else ', one call from empty caches'}, on {got['chip']['name']} from {got['start']}{', with ' + ', '.join(args.set) if args.set else ''}")
    print(f"{tag('measured')}{got['accesses']:,} loads and stores")
    print(f"{tag('modelled')}what follows\n")
    for x in got["levels"]:
        if "sets" not in x:
            print(f"  {x['id']:<9}{both(x, 'accesses'):>11} requests, {size(x['bytes_in'])} read, {size(x['bytes_out'])} written")
            continue
        why, found = reasons(x), both(x, lambda t: t["hits"] / max(1, t["accesses"]) * 100, lambda v: f"{v:.1f}")
        print(f"  {x['id']:<9}{both(x, 'accesses'):>11} asked, {found:>5}% found, {both(x, 'misses')} missed{': ' + why if why else ''}")
        if x["used"] is not None and x["fetched"]:
            print(f"  {'':<9}{size(x['bytes_in'])} in, {size(x['bytes_out'])} out. Of what it fetched, {x['used'] / x['fetched'] * 100:.0f}% was used{'. False sharing: ' + format(x['false_sharing'], ',') + ' misses' if x['false_sharing'] else ''}")
    x = next((x for x in got["levels"] if "sets" in x), None)
    if x:
        print(f"\n{x['id']} by line of code")
        for r in x["lines"][:10]:
            print(f"  line {r['line'] or '?':>4}{r['accesses']:>11,} asked  {both(r, 'misses'):>16} missed  {reasons(r)}")
        print(f"{x['id']} by array")
        for r in x["arrays"]:
            print(f"  {r['name'][:18]:<19}{r['accesses']:>9,} asked  {both(r, 'misses'):>16} missed  {reasons(r)}")
        s = x["sets"]
        if s["count"] > 1:
            top = sorted(range(len(s["misses"])), key=lambda i: -s["conflict"][i])[:4]
            crowd = ", ".join(f"set {i * s['each']} with {s['conflict'][i]:,}" for i in top if s["conflict"][i])
            print(f"{x['id']} has {s['count']:,} sets, {sum(1 for a in s['accesses'] if a) * s['each']:,} of them used" + (f". Most crowded: {crowd}" if s["conflict"][top[0]] else ". None is crowded"))
    if got["wait"]:
        print(f"\n{tag('modelled')}{both({'cycles': got['wait']['cycles'], 'random': {'cycles': got['wait'].get('random', got['wait']['cycles'])}}, 'cycles', lambda v: f'{v:,.0f}')} cycles if every access waited for the one before. {got['wait']['says']}")
    if got["sharing"]:
        print("False sharing: " + got["sharing"])
    if got["rules"]:
        print("Ranges: " + got["rules"]["why"])
    print()
    for n in got["notes"] + got["left_out"]:
        print(n)
    for v in got["sources"].values():
        print(f"{tag(v['kind'])}{v['source']}")
    return 0
