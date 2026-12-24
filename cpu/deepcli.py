"""`cycles FILE:FUNCTION` and `memory FILE:FUNCTION`: the two close-up views as text, or everything they know as JSON."""
from __future__ import annotations

import json
from pathlib import Path

import core
import deep

VERBS = ("cycles", "memory")


def add(sub):
    c = sub.add_parser("cycles", help="a loop cycle by cycle: what each instruction waited for, the longest chain, what limits it (modelled)")
    m = sub.add_parser("memory", help="every load and store of one call: strides, lines, pages, reuse, lines two threads both write (measured)")
    for p in (c, m):
        p.add_argument("where", metavar="FILE[:FUNCTION]", help="kernel, unless you name another function")
        p.add_argument("--target", default="arm-native", choices=list(core.TARGETS))
        p.add_argument("--compiler", default="clang" if (core.LLVM / "clang").exists() else "apple-clang")
        p.add_argument("--flags", default="-O3", help="written --flags=-O2")
        p.add_argument("--json", action="store_true")
    c.add_argument("--loop", type=int, help="which loop, by the number this prints; 1 is the busiest guess")
    c.add_argument("--line", type=int, help="the loop with this source line in it")
    c.add_argument("--cpu", help="a chip LLVM has a table for, such as neoverse-v2 or znver4. Without it: this Mac's measured costs")
    c.add_argument("--first", type=int, default=0, help="the first turn to show, counted from 0")
    c.add_argument("--turns", type=int, default=3)
    c.add_argument("--run", action="store_true", help="measure the call too, and put its cycles a turn beside the model's")
    m.add_argument("-n", type=int, help="the size, instead of the file's own")
    m.add_argument("--first", type=int, default=0, help="the first access to list one by one")
    m.add_argument("--count", type=int, default=0, help="how many to list, 4,096 at most a thread")
    m.add_argument("--warm", action="store_true", help="record a second call, with the caches as the first one left them")


def do(args):
    file, function = deep.parts(args.where)
    source = Path(file).read_text()
    if file.endswith(".py"):
        raise core.Refused("These two views are for C and C++. For Python: explorer.py asm FILE.")
    how = {"compiler": args.compiler, "target": args.target, "flags": args.flags, "lang": deep.language(file)}
    return (cycles_ if args.verb == "cycles" else memory_)(args, source, function, how)


def tag(kind):
    return f"{kind:<11}"


def cycles_(args, source, function, how):
    import cycles
    if function != "kernel":
        try:                                                # built inside the caller the harness needs: a static function then stays a function
            source = deep.as_kernel(source, function)
        except core.Refused:
            if args.run:
                raise
    built = deep.listing(source, function, **how)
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
    cpu = args.cpu or (cycles.OWN if core.on_this_mac(built["target"]) else core.TARGETS[built["target"]].get("cpu") or "sapphirerapids")
    got = cycles.look(built, pick["start"], pick["end"], cpu, max(0, args.first), max(1, min(args.turns, 24)))
    got["loops"] = [{"loop": i + 1, "start": x["start"], "lines": x["lines"], "instructions": x["instructions"]} for i, x in enumerate(loops)]
    if args.run:
        got["check"] = cycles.compare({"source": source, **how}, built, pick["start"], pick["end"], got)
    if args.json:
        print(json.dumps(got, indent=1))
        return 0
    at = {r["row"]: r for r in got["rows"]}
    print(f"{function}, the loop at line {pick['lines'][0] if pick['lines'] else '?'} ({loops.index(pick) + 1} of {len(loops)}), {built['command']}")
    print(f"{tag('modelled')}{got['cycles']:.2f} cycles a turn on {got['cpu']['label']}, {got['instructions']} instructions")
    for text in [got["limit"]["text"], *got.get("doubts", [])]:
        print(f"{'':<11}{text}")
    if "check" in got:
        c = got["check"]
        print(f"{tag('measured')}{c['cycles']:.2f} cycles a turn. {c['text']}" if "cycles" in c else f"{'':<11}{c['error']}")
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
