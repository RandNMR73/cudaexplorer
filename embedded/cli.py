"""One kernel on a Raspberry Pi or a microcontroller, as text. Nothing is sent anywhere, and no board is needed.

    python3 explorer.py embedded FILE --board pi5     build it, time its main loop, hold it against the chip, run it in QEMU
    python3 explorer.py embedded FILE --all           the same kernel on every board, side by side; nothing runs
    python3 explorer.py embedded boards [ID]          the boards, or everything known about one, with sources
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

SHARED = ("id", "name", "maker", "kind", "page", "units", "facts", "curves")


def size(x):
    return "unknown" if x is None else f"{x / 1048576:.3g} MB" if x >= 1048576 else f"{x / 1024:.3g} KB" if x >= 1024 else f"{x} B"


def part(x, whole):
    return f"{x:,} B" + (f", {x / whole:.1%} of {size(whole)}" if whole else "")


def show(b, out):
    built, m = out["build"], out["build"]["memory"]
    print(f"{b['name']}: {b['core']} at {e.value(b, 'core', 'clock') / 1e6:,.0f} MHz   ({built['command']})")
    t = out.get("timing")
    if t:
        span = e.tidy(t["cycles"]) + (f" to {e.tidy(t['most'])}" if t["most"] != t["cycles"] else "")
        print(f"  {t['kind']:<11}{span} cycles an iteration of the main loop ({t['instructions']} instructions, line {out['loop']['lines'][0] if out['loop']['lines'] else '?'})" + ("" if t["complete"] else ", without its calls"))
        print(f"  {'':<11}{t['text']}" if t["text"] and not t["complete"] else f"  {'':<11}{t['limit']['text']}" if t.get("limit") else f"  {'':<11}{t['text']}")
        for x in t.get("low", ()):
            print(f"  {'':<11}{x['text']}")
        if t["warn"]:
            print(f"  {'':<11}{t['warn']}")
    else:
        print(f"  {'no time':<11}{out['timing_error']}")
    print(f"  {'code':<11}{part(m['code'] + m['constants'], m['flash_size'])}" + (f", with {m['constants']} B of constants" if m["constants"] else ""))
    k = m["stack"].get("kernel")
    print(f"  {'stack':<11}{k['bytes'] if k else '?'} B in the kernel itself" + ("" if not k or k["fixed"] else ", and more that depends on the input"))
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
    print(f"  {'':<11}{'right' if r['mac']['ok'] else 'WRONG'} against this Mac at n = {r['n']:,}: {same(r['mac'])}" + (f"; against its reference: {same(r['reference'])}{'' if r['reference']['ok'] else ', WRONG'}" if r["reference"] else ""))
    c = r["ran"]
    print(f"  {'':<11}{c['kernel'] + c['library']:,} instructions ran at n = {c['n']}{' before it was cut off' if c['cut'] else ''}: {c['kernel']:,} in the kernel, {c['library']:,} in library routines"
          + (f" ({', '.join(x['name'] for x in c['library_parts'][:4])})" if c["library_parts"] else ""))
    print(f"  {'':<11}{r['stack']:,} B of stack were touched")
    for n in [*r["notes"], *([c["note"]] if c["note"] else [])]:
        print(f"  {'':<11}{n}")


def one(args):
    path = Path(args.file)
    source, lang = path.read_text(encoding="utf-8"), "c++" if path.suffix in (".cc", ".cpp", ".cxx") else "c"
    if args.all:
        sys.path.append(str(Path(__file__).resolve().parents[1] / "lower"))
        import emapi
        rows = emapi.compare({"source": source, "lang": lang})["rows"]
        if args.json:
            print(json.dumps(rows, indent=1))
            return 0
        print(f"{'board':<14}{'core':<16}{'main loop, cycles':<46}{'code':>8}{'stack':>8}{'data':>10}  calls software for")
        for r in rows:
            if "memory" not in r:
                print(f"{r['board']:<14}{r['core']:<16}{r['error']}")
                continue
            t, m = r.get("timing"), r["memory"]
            said = (e.tidy(t["cycles"]) + (f" to {e.tidy(t['most'])}" if t["most"] != t["cycles"] else "") + f", {t['kind']}" + ("" if t["complete"] else ", without its calls") + (", too low" if t.get("low") else "") + (f" ({t['table']}'s table)" if t.get("own") is False else "")) if t else "none: it calls a routine" if "calls" in r["error"] else "none"
            print(f"{r['board']:<14}{r['core']:<16}{said:<46}{m['code'] + m['constants']:>6} B{m['stack'].get('kernel', {}).get('bytes', 0):>6} B{size(m['buffers']):>10}  {', '.join(r['notes']) or '-'}")
        print("\nCompilers unroll and vectorize differently for each core, so one iteration isn't the same work everywhere. Nothing ran.")
        return 0
    b = e.board(args.board)
    built = e.compile_kernel(source, args.board, args.flags, lang)
    if not built["ok"]:
        raise SystemExit("\n".join(f"{args.file}:{x['line']}:{x['col']}: {x['text']}" for x in built["problems"]))
    out = {"board": args.board, "build": built, "loop": built["loops"][0] if built["loops"] else None}
    try:
        out["timing"] = e.timing(b, built)
    except e.Refused as err:
        out["timing_error"] = str(err)
    if args.no_run:
        out["run_error"] = "You asked for no run."
    else:
        try:
            out["run"] = emrun.run(source, args.board, args.flags, lang, args.n)
        except e.Refused as err:
            out["run_error"] = str(err)
    if args.json:
        print(json.dumps(out, indent=1))
    else:
        show(b, out)
    r = out.get("run")
    return 1 if r and not (r["mac"]["ok"] and (r["reference"] or {"ok": True})["ok"]) else 0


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


def chips():
    """The shared format's own fields of each board, for the page that shows every chip."""
    where = e.HERE.parent / "chips"
    where.mkdir(exist_ok=True)
    for ident, b in e.boards().items():
        (where / f"{ident}.json").write_text(json.dumps({k: b[k] for k in SHARED}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {len(e.boards())} files in {where}")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["embedded"]:
        argv = argv[1:]
    ap = argparse.ArgumentParser(prog="explorer.py embedded", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", help="a .c or .cpp file, or boards, check or chips")
    ap.add_argument("ident", nargs="?", help="with boards: one of them")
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
        if args.file == "check":
            return check()
        if args.file == "chips":
            return chips()
        return one(args)
    except (e.Refused, FileNotFoundError, IsADirectoryError, UnicodeDecodeError) as err:
        raise SystemExit(str(err)) from err


if __name__ == "__main__":
    raise SystemExit(main())
