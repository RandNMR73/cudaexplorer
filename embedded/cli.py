"""One C or C++ function on a Raspberry Pi or a microcontroller, as text. Nothing is sent anywhere, and no board is needed.

    python3 explorer.py embedded FILE --board pi5     build it, time its main loop, hold it against the chip, run it in QEMU
    python3 explorer.py embedded FILE:FUNCTION        which function, in a file with several; its inputs are made up, and the first line says how
    python3 explorer.py embedded FILE --all           the same function on every board, side by side
    python3 explorer.py embedded boards [ID]          the boards, or everything known about one, with sources
    python3 explorer.py embedded memory ID            its caches, memories and address tables, and where there is no cache
    python3 explorer.py embedded core ID              the inside of its core: widths, pairs, units, hazards, branches
    python3 explorer.py embedded pair ID "ldr x0, [x1]" "add x2, x0, x3"    can these two start in the same cycle, and why not; without them, every kind after every other
    python3 explorer.py embedded published [NAME]     the model of the in-order cores against timings others published: every hit and every miss
    python3 explorer.py embedded check                look for mistakes in the board files
    python3 explorer.py embedded chips                write chips/*.json, the shared format for facts about chips
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import emcore as e  # noqa: E402
import emrun  # noqa: E402
import pairing  # noqa: E402
import published  # noqa: E402

SHARED = ("id", "name", "maker", "kind", "page", "units", "facts", "curves")
INSIDE = ("start", "memory", "cores", "pipeline", "work", "notes")


def size(x):
    return "unknown" if x is None else f"{x / 1048576:.3g} MB" if x >= 1048576 else f"{x / 1024:.3g} KB" if x >= 1024 else f"{x} B"


def part(x, whole):
    return "none" if not x else f"{x:,} B" + (f", {'under 0.01%' if x / whole < .0001 else format(x / whole, '.2%' if x / whole < .01 else '.1%')} of {size(whole)}" if whole else "")


def calls(count, ran, whole=False):
    """What a time leaves out, and how much of the work it is when a run has shown that."""
    text = f"That leaves out {count} call{'s' if count != 1 else ''} to software routines" + ("" if whole else " in each pass") if count else "The software routines"
    if not ran or not ran["library"]:
        return text + "."
    part = ran["library"] / (ran["kernel"] + ran["library"])
    most = "most of the work" if part > .5 else "part of the work"
    return (text + f", {most}: " if count else text + f" are {most}: ") + f"{part:.0%} of the instructions that ran in QEMU were theirs (simulated, with this explorer's own library)."


def show(b, out):
    built, m = out["build"], out["build"]["memory"]
    print(built["plan"]["says"])
    print(f"{b['name']}: {b['core']} at {e.value(b, 'core', 'clock') / 1e6:,.0f} MHz   ({built['command']})")
    t = out.get("timing")
    if t:
        print(f"  {t['kind']:<11}" + (f"{t['text_each']} cycles an element: " if t["text_each"] else "") + f"{t['text_cycles']} " + ("cycles for one call" if t["whole"] else f"for one pass of the loop at line {out['loop']['lines'][0] if out['loop']['lines'] else '?'}")
              + (f", which does {t['elements']} element{'s' if t['elements'] > 1 else ''} in {t['instructions']} instructions" if t["elements"] else ""))
        if not t["complete"]:
            print(f"  {'':<11}" + calls(t["call_count"], (out.get("run") or {}).get("ran"), t["whole"]))
        if t["low"]:
            print(f"  {'':<11}LLVM's table alone gives {e.tidy(t['model'])}.")
        print(f"  {'':<11}{t['text']}" if t["text"] and not t["complete"] else f"  {'':<11}" + " ".join(x["text"] for x in t["low"]) if t["low"] else f"  {'':<11}{t['limit']['text']}" if t.get("limit") else f"  {'':<11}{t['text']}")
        if t["warn"]:
            print(f"  {'':<11}{t['warn']}")
    else:
        print(f"  {'no time':<11}{out['timing_error']}")
        if out.get("run") and out["run"]["ran"]["library"]:
            print(f"  {'':<11}" + calls(None, out["run"]["ran"]))
    print(f"  {'code':<11}{part(m['code'] + m['constants'], m['flash_size'])}" + (f", with {m['constants']} B of constants" if m["constants"] else ""))
    k = m["stack"].get(built["function"])
    print(f"  {'stack':<11}{k['bytes'] if k else '?'} B in {built['function']} itself" + ("" if not k or k["fixed"] else ", and more that depends on the input"))
    print(f"  {'data':<11}{part(m['buffers'] + m['variables'] + m['ram_code'], m['ram_size'])} at n = {m['n']:,}")
    if m["ram_size"] and m["buffers"] + m["variables"] > m["ram_size"]:
        print(f"  {'too big':<11}The buffers at n = {m['n']:,} don't fit the chip's memory.")
    if built["flash"]:
        print(f"  {'flash':<11}{built['flash']['text']}")
    for n in built["notes"]:
        print(f"  {'costly':<11}{n['text']} {n['try']}")
    r = out.get("run")
    if not r:
        print(f"  {'not run':<11}{out['run_error']}")
        return
    same = lambda c: "the same bits" if c["same"] else f"largest difference {c['max']:.2g}" if c["max"] is not None else "not finite"  # noqa: E731
    print(f"  {'simulated':<11}in {r['says']}. Results only: QEMU says nothing about speed")
    print(f"  {'':<11}" + (f"not compared with this Mac: {r['mac']['why']}" if r["mac"]["ok"] is None else f"{'right' if r['mac']['ok'] else 'WRONG'} against this Mac at n = {r['n']:,}: {same(r['mac'])}") + (f"; against its reference: {same(r['reference'])}{'' if r['reference']['ok'] else ', WRONG'}" if r["reference"] else ""))
    c = r["ran"]
    print(f"  {'':<11}{c['kernel'] + c['library']:,} instructions ran at n = {c['n']}{' before it was cut off' if c['cut'] else ''}: {c['kernel']:,} in this file's code, {c['library']:,} in library routines"
          + (f" ({', '.join(x['name'] for x in c['library_parts'][:4])})" if c["library_parts"] else ""))
    print(f"  {'':<11}{r['stack']:,} B of stack were touched")
    for n in [*r["notes"], *([c["note"]] if c["note"] else [])]:
        print(f"  {'':<11}{n}")


def one(args):
    name, function = args.file, None
    if not Path(name).exists() and ":" in name:
        name, _, function = name.partition(":")
        function = function.strip(":") or None                  # C++ writes space::name; the last name is what counts
        function = function and function.split("::")[-1]
    path = Path(name)
    source, lang = path.read_text(encoding="utf-8"), "c++" if path.suffix in (".cc", ".cpp", ".cxx") else "c"
    if args.all:
        sys.path.append(str(Path(__file__).resolve().parents[1] / "lower"))
        import emapi
        got = emapi.compare({"source": source, "lang": lang, "function": function})
        rows = got["rows"]
        if args.json:
            print(json.dumps(got, indent=1))
            return 0
        print(got["says"])
        print(f"{'board':<14}{'core':<16}{'cycles an element':<20}{'cycles a pass':<16}{'does':>5}  {'from':<28}{'code':>8}{'stack':>8}{'data':>10}  calls software for")
        for r in rows:
            if "memory" not in r:
                print(f"{r['board']:<14}{r['core']:<16}{r['error']}")
                continue
            t, m = r.get("timing"), r["memory"]
            said = f"{t['text_each'] or '-':<20}{t['text_cycles']:<16}{t['elements'] or '-':>5}  " + f"{t['kind'] + (', ' + t['table'] + ' table' if t.get('own') is False else ''):<28}" if t else f"{'none: it calls a routine' if 'calls' in r['error'] else 'none':<71}"
            print(f"{r['board']:<14}{r['core']:<16}{said}{m['code'] + m['constants']:>6} B{m['stack'].get(m['function'], {}).get('bytes', 0):>6} B{size(m['buffers']):>10}  {', '.join(r['notes']) or '-'}")
        print("\nAn element is one pass of the innermost loop in your source; `does` is how many of them one pass of the machine code does.\n'At least' leaves out calls to software routines, or an instruction whose time isn't known, so those rows come last. No emulator ran.")
        return 0
    b = e.board(args.board)
    built = e.compile_kernel(source, args.board, args.flags, lang, function)
    if not built["ok"]:
        raise SystemExit("\n".join(f"{name}:{x['line']}:{x['col']}: {x['text']}" for x in built["problems"]))
    out = {"board": args.board, "build": built, "loop": built["loops"][0] if built["loops"] else None}
    try:
        out["timing"] = e.timing(b, built)
    except e.Refused as err:
        out["timing_error"] = str(err)
    if args.no_run:
        out["run_error"] = "You asked for no run."
    else:
        try:
            out["run"] = emrun.run(source, args.board, args.flags, lang, args.n, function)
        except e.Refused as err:
            out["run_error"] = str(err)
    if args.json:
        print(json.dumps(out, indent=1))
    else:
        show(b, out)
    r = out.get("run")
    return 1 if r and not (r["mac"]["ok"] is not False and (r["reference"] or {"ok": True})["ok"]) else 0


def list_boards(ident, as_json):
    got = e.boards()
    if ident:
        got = {ident: e.board(ident)}
    if as_json:
        print(json.dumps(got[ident] if ident else list(got.values()), indent=1))
        return 0
    for b in got.values():
        em = b["emulator"]
        print(f"{b['id']:<14}{b['name']}: {b['core']} at {e.value(b, 'core', 'clock') / 1e6:,.0f} MHz")
        print(f"{'':<14}timing    " + (f"LLVM's {b['timing']['table']} table" + ("" if b["timing"]["own"] else ", another core's") if b["timing"]["by"] == "llvm-mca" else "added up from the maker's manual; LLVM has no table"))
        print(f"{'':<14}emulator  " + (em["says"] if em else "none"))
        for x in b["facts"] if ident else []:
            print(f"{'':<14}{x['unit']} {x['name']}: {'not known' if x['value'] is None else format(x['value'], ',') if isinstance(x['value'], int) else x['value']} {x['unit_of']} ({x['kind']}). {x['note']}\n{'':<16}{x['source']}")
    return 0


def amount(v):
    """A value with its unit, as words. One that isn't known says so."""
    if not isinstance(v, dict) or v["value"] is None:
        return "not known"
    x = v["value"]
    text = {True: "yes", False: "no"}[x] if isinstance(x, bool) else f"{x:,.3g}" if isinstance(x, float) else f"{x:,}" if isinstance(x, int) else str(x)
    unit = v.get("unit") or ""
    if unit in ("cycles", "entries", "instructions", "pages", "cores", "lines", "words", "places") and x == 1:
        unit = {"entries": "entry"}.get(unit, unit[:-1])
    return ("at least " if v.get("least") else "at most " if v.get("most") else "") + text + (f" {unit}" if unit else "") + "".join(f"; {o.get('by') or 'another source'} says {amount(o)}" for o in v.get("others", ()) if o["value"] != x)


FIELDS = ("count", "shared_by", "size", "width", "packs", "sector", "line", "ways", "sets", "banks", "latency", "rate", "bandwidth", "misses_in_flight", "write", "allocate", "inclusive", "replacement", "coherent")
STAGES = {"front": "Front end", "middle": "Issue", "back": "Units", "end": "Finish"}


def fields(x):
    """The numbers of a part, then where each comes from."""
    known = [(k, x[k]) for k in FIELDS if isinstance(x.get(k), dict)]
    for k, v in known:
        print(f"    {k.replace('_', ' '):<18}{amount(v)} ({v['kind']}{' by ' + v['by'] if v.get('by') else ''}{', weak source' if v.get('weak') else ''})")
    for source in dict.fromkeys(v["source"] for _, v in known):
        print(f"      {source}")


def show_inside(ident, what, as_json):
    b = e.board(ident)
    x = e.inside(b)
    if as_json:
        print(json.dumps({k: v for k, v in x.items() if k in (("memory", "start", "notes") if what == "memory" else ("cores", "pipeline", "work", "notes"))}, indent=1, ensure_ascii=False))
        return 0
    if what == "memory":
        print(f"{b['name']}: memory")
        at = {m["id"]: m for m in x["memory"]}
        asked = {m.get("next") for m in x["memory"]}
        for name, go in (x.get("start") or {m["name"]: m["id"] for m in x["memory"] if m["id"] not in asked}).items():
            way = []
            while go and go not in way:
                way.append(go)
                go = at[go].get("next")
            print(f"  {name}: " + " -> ".join(at[i]["name"] for i in way))
        for m in x["memory"]:
            print(f"\n  {m['name']} ({m['kind']}). {m.get('about', '')}")
            fields(m)
    else:
        print(f"{b['name']}: {x['cores'][0]['name']}. {x['cores'][0]['about']}")
        for stage, title in STAGES.items():
            print(f"\n{title}")
            for p in (p for p in x["pipeline"] if p["stage"] == stage):
                print(f"  {p['name']} ({p['kind_of']}). {p.get('about', '')}")
                fields(p)
                for c in p.get("cases", ()):
                    print(f"    {CASES[c['says']]:<18}{c['text']}. {c.get('note', '')} ({c['kind']}{', weak source' if c.get('weak') else ''}) {c['source']}")
        print("\nWhat each kind of work costs")
        for w in x["work"]:
            print(f"  {w['name']:<36}{w.get('example', '')}")
            fields(w)
        got = pairing.shortcuts(b)
        if got["feeds"]:
            print("\nResults that come sooner or later than that")
        for f in got["feeds"]:
            print(f"  {f['from']} to {', '.join(f['to'])}{', as ' + ('the address' if f['as'] == 'address' else 'the data') if f['as'] else ''}: {ready(f['latency'])}  {said(f['latency'])}")
        for f in got["late"]:
            print(f"  To the sum of {f['to']}: it may come {amount(f['late'])} later  {said(f['late'])}")
        if x["cores"][0].get("order") == "in":
            print(f"\nWhich two start together:  python3 explorer.py embedded pair {ident}")
    print()
    for n in x["notes"]:
        print(f"  {n}")
    return 0


def said(v):
    """Where one value comes from, on the same line."""
    return f"({v['kind']}{' by ' + v['by'] if v.get('by') else ''}{', weak source' if v.get('weak') else ''}) {v['source']}"


def ready(v):
    return "in the same cycle" if v["value"] == 0 else f"after {amount(v)}"


def show_pair(ident, two, as_json):
    """One pair with its reasons, or every kind of work after every other."""
    b = e.board(ident)
    if len(two) == 2:
        got = pairing.ask(b, *two)
        if as_json:
            print(json.dumps(got, indent=1, ensure_ascii=False))
            return 0
        print(f"{b['name']}: {got['first']}, then {got['second']}\n{got['says']}.")
        for r in got["reasons"]:
            print(f"  {'' if r['decides'] else 'Also: '}{r['text']}" + (f" {said(r)}" if r.get("source") else ""))
        return 0
    if two:
        raise e.Refused("Give two instructions, each in quotes, or none to see every kind.")
    got = pairing.matrix(b)
    if as_json:
        print(json.dumps(got, indent=1, ensure_ascii=False))
    elif not got:
        core_ = pairing.core_of(b)[1]
        print(f"{b['name']}: the {core_['name']} " + ("starts one instruction a cycle, so no two start together." if core_.get("order") == "in" else "starts whatever is ready, in any order, so there are no rules about pairs."))
    else:
        print(f"{b['name']}: the row starts first, the column beside it. # together, . apart, ? not known for sure. Registers are taken as unrelated.\n")
        names = [k["id"] for k in got["kinds"]]
        for n in range(max(map(len, names))):
            print(f"{'':<11}" + " ".join(k.rjust(max(map(len, names)))[n] for k in names))
        for k, row in zip(names, got["cells"]):
            print(f"{k:<11}" + " ".join({"together": "#", "apart": ".", "open": "?"}[c] for c in row))
        print(f"\nWhy:  python3 explorer.py embedded pair {ident} {names[0]} {names[1]}")
    return 0


def show_published(name, as_json):
    got = [d for d in published.compared() if name in (None, d["id"], d["core"])]
    if not got:
        raise e.Refused(f"There is nothing called {name}. There is {', '.join(published.every())}.")
    if as_json:
        print(json.dumps(got, indent=1, ensure_ascii=False))
        return 0
    print("Predictions of core/model.py for code that others timed on real boards. No board of ours was timed, and this says nothing about your code.")
    for d in got:
        c = d["counts"]
        print(f"\n{d['title']}, by {d['author']}{' (weak source)' if d['weak'] else ''}\n  {d['source']}\n  {d['core']}: {d['measured_on']}. {d['method']}\n  {d['blind']}")
        print(f"  {c['hit']} the same, {c['limit']} off to the side the prediction allowed for, {c['miss']} wrong, {d['without']} without a number to compare")
        if d["used"]:
            print(f"  {d['used']} So \"now\" is no test: it was made to agree.")
        print(f"  {'predicted':>9} {'published':>9}{'now':>7}  cycles" if d["used"] else f"  {'predicted':>9} {'published':>9}  cycles")
        for r in d["rows"]:
            show = lambda x: "-" if x is None else f"{x:g}"    # noqa: E731
            text = " ; ".join(r["code"])
            print(f"  {show(r['predicted']):>9} {show(r['published']):>9}{format(show(r['now']), '>7') if d['used'] else ''}  {published.WORDS.get(r['verdict'], ''):<16}{r['name'] + ': ' if r['name'] else ''}{text if len(text) < 100 else text[:97] + '...'}" + (f"  ({r['why'] or r['said']})" if r["why"] or r["said"] else ""))
    return 0


CASES = {"joined": "together", "removed": "removed", "kept": "apart", "unknown": "not known"}


def check():
    bad = 0
    for f in sorted((e.HERE / "boards").glob("*.json")):
        try:
            b = json.loads(f.read_text(encoding="utf-8"))
            got = e.problems(b) + ([] if b.get("id") == f.stem else ["id must be the file's name"])
        except (ValueError, KeyError, TypeError, AttributeError) as err:
            got = [f"{type(err).__name__}: {err}"]
        bad += bool(got)
        print(f"{f.stem}: " + ("fine" if not got else "; ".join(got)))
    return int(bool(bad))


def shared(b):
    x = e.inside(b)
    return dict({k: b[k] for k in SHARED}, **{k: x[k] for k in INSIDE if k in x})


def chips():
    """The shared format's own fields of each board, for the page that shows every chip."""
    where = e.HERE.parent / "chips"
    where.mkdir(exist_ok=True)
    for ident, b in e.boards().items():
        (where / f"{ident}.json").write_text(json.dumps(shared(b), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {len(e.boards())} files in {where}")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["embedded"]:
        argv = argv[1:]
    ap = argparse.ArgumentParser(prog="explorer.py embedded", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", help="a .c or .cpp file, FILE:FUNCTION, or boards, memory, core, pair, published, check or chips")
    ap.add_argument("ident", nargs="?", help="with boards, memory, core or pair: one of them")
    ap.add_argument("two", nargs="*", help="with pair: two instructions, or two kinds of work")
    ap.add_argument("--board", default="pico", help="which one (boards lists them); pico unless you say")
    ap.add_argument("--all", action="store_true", help="every board, side by side")
    ap.add_argument("--flags", help="the compiler's flags, written --flags=-O3")
    ap.add_argument("-n", type=int, help="the size to run at")
    ap.add_argument("--no-run", action="store_true", help="don't start QEMU")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.file == "boards":
            return list_boards(args.ident, args.json)
        if args.file in ("memory", "core"):
            return show_inside(args.ident or args.board, args.file, args.json)
        if args.file == "pair":
            return show_pair(args.ident or args.board, args.two, args.json)
        if args.file == "published":
            return show_published(args.ident, args.json)
        if args.two:
            raise e.Refused("Only `pair` takes more than one word after it.")
        if args.file == "check":
            return check()
        if args.file == "chips":
            return chips()
        return one(args)
    except (e.Refused, FileNotFoundError, IsADirectoryError, UnicodeDecodeError) as err:
        raise SystemExit(str(err)) from err


if __name__ == "__main__":
    raise SystemExit(main())
