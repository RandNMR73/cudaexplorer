"""explorer.py chip: the chip design suite, from Verilog to a layout, on a folder of your own.

    chip designs                        the designs this computer knows of
    chip new FOLDER [--like DESIGN]     a new folder with a small working design, or a copy of another
    chip add FOLDER                     put a folder of Verilog on the page's list; chip forget DESIGN takes it off
    chip show DESIGN                    what was read from it: top, clock, reset, files, and what is wrong
    chip stages [DESIGN]                every stage, whether it can run here, and its last result. --check finds faults in the stages' own code
    chip check DESIGN                   errors and warnings at their lines
    chip simulate DESIGN                run its testbench: this runs the design's own code
    chip STAGE DESIGN [NAME=VALUE ...]  any other stage of `chip stages`, with its options
    chip result STAGE DESIGN            the last result again, without running
    chip output STAGE DESIGN FILE       a file that a result names
    chip open [DESIGN]                  the page
    chip agent TOOL JSON                an agent's tools, which perf/mcp.py offers too: designs, run_stage, stage_job, stage_result, compare_runs, change_design.
                                        chip agent alone describes them. They can leave a run going, stop it, and say what a change did to the numbers

DESIGN is a folder, or the name of one in `chip designs`. Edit its files with anything: every command reads them afresh. --json gives data. Exit code 0 is a pass, 1 a fail,
2 that it settled nothing or couldn't run. docs/CHIP_SUITE.md has the format of a design.

The accelerator Abacus has commands of its own (docs/CHIP.md):

    chip run 64x64x64 [GRID=16 ...]     run it on a matrix multiply, and say what holds it up
    chip compare | sweep | commands     versions side by side, every value of a parameter, its list of commands
    chip show [GRID=16 ...]             its parameters; chip source FILE its Verilog; chip open 64x64x64 its page
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import webbrowser
from pathlib import Path

from . import Refused, typed, agent, folder, jobs, stages, verilator

ABACUS = ("run", "compare", "sweep", "commands", "source")
OWN = ("designs", "new", "add", "forget", "show", "stages", "result", "output", "open")
WORK = re.compile(r"\d+x\d+x\d+|\w+=[\w,]+")


def design_of(text) -> folder.Folder:
    p = Path(text).expanduser()
    return folder.Folder(p) if p.is_dir() else folder.find(text)


def main(argv) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if argv[0] == "agent":
        return for_agent(argv[1:])
    if argv[0] == "_job":                                               # jobs.start runs this
        return jobs.work(argv[1], int(argv[2]))
    rest = [a for a in argv[1:] if not a.startswith("-")]
    if argv[0] in ABACUS or argv[0] == "show" and (not rest or WORK.fullmatch(rest[0])) or argv[0] == "open" and rest and WORK.fullmatch(rest[0]):
        return verilator.rtl("chip").main(argv)
    p = argparse.ArgumentParser(prog="explorer.py chip " + argv[0], add_help=False)
    p.add_argument("--json", action="store_true")
    if argv[0] == "new":
        p.add_argument("--like")
    if argv[0] == "stages":
        p.add_argument("--check", action="store_true")
    if argv[0] == "open":
        p.add_argument("--no-browser", action="store_true")
    p.add_argument("words", nargs="*")
    a = p.parse_args(argv[1:])
    try:
        return go(argv[0], a)
    except Refused as err:
        print(json.dumps({"error": str(err)}) if a.json else str(err), file=sys.stdout if a.json else sys.stderr)
        return 2


def for_agent(words) -> int:
    """One tool, its arguments as JSON (- reads them from stdin), its answer as JSON. Exit code 0 is an answer, whatever it says of the design, and 2 a refusal."""
    if not words:
        print(json.dumps(list(agent.TOOLS.values()), indent=1, ensure_ascii=False))
        return 0
    try:
        try:
            args = json.loads(sys.stdin.read() if words[1:] == ["-"] else " ".join(words[1:]) or "{}")
        except ValueError:
            raise Refused("The arguments must be a JSON object, such as '{\"design\": \"fifo\"}'.") from None
        print(json.dumps(agent.call(words[0], args), ensure_ascii=False))
        return 0
    except Refused as err:
        print(json.dumps({"error": str(err)}, ensure_ascii=False))
        return 2


def need(a, *names) -> list[str]:
    if len(a.words) != len(names):
        raise Refused(f"Give: {' '.join(names) or 'nothing more'}.")
    return a.words


def go(verb, a) -> int:
    def give(data, text):
        print(json.dumps(data) if a.json else text)
        return 0
    if verb not in OWN:
        return stage(verb, a)
    if verb == "designs":
        got = [f.described() for f in folder.known()]
        return give(got, "\n".join(f"{d['title']:<20} {d['path']}{'  (comes with the explorer)' if d['shipped'] else ''}" for d in got))
    if verb in ("new", "add"):
        at = str(Path(need(a, "FOLDER")[0]).expanduser().absolute())
        f = folder.create(at, design_of(a.like) if a.like else None) if verb == "new" else folder.add(at)
        return give(f.described(), f"{f.title}: {f.path}\n" + show(f))
    if verb == "forget":
        f = design_of(need(a, "DESIGN")[0])
        folder.forget(f.key)
        return give({"forgotten": str(f.path)}, f"{f.title} is off the list. Its files are untouched.")
    if verb == "show":
        f = design_of(need(a, "DESIGN")[0])
        return give(f.described(), show(f))
    if verb == "stages":
        if a.check:
            bad = [s.fault for s in stages.every() if s.fault]
            print(json.dumps(bad) if a.json else "\n".join(bad) or "Every stage's description is right.")
            return 1 if bad else 0
        f = design_of(a.words[0]) if a.words else None
        got = [{**s.described(), "result": stages.kept(f, s.id) if f else None} for s in stages.every()]
        return give(got, "\n".join(f"{s['title']:<18} chip {s['id']:<13} " + (last(s["result"]) if s["result"] else "ready" if s["ready"] else s["why"]) + ("" if s["ready"] else f"\n{'':<18} It would show: {s['shows']}")
                                   for s in got))
    if verb == "result":
        ident, which = need(a, "STAGE", "DESIGN")
        f = design_of(which)
        got = stages.kept(f, stages.find(ident).id)
        if not got:
            raise Refused(f"{ident} hasn't run on {f.title} yet.")
        return tell(got, a)
    if verb == "output":
        ident, which, name = need(a, "STAGE", "DESIGN", "FILE")
        file = stages.output(design_of(which), ident, name)
        return give({"path": str(file)}, str(file))
    f = design_of(a.words[0]) if a.words else None
    if f and not f.shipped:
        folder.add(f.path)
    started = subprocess.run([sys.executable, str(folder.ROOT / "explorer.py"), "start"], capture_output=True, text=True, timeout=120)
    if started.returncode:
        raise Refused(started.stderr.strip())
    url = started.stdout.strip().rsplit("/cpu/", 1)[0] + "/chip/" + (f"#d={f.key}" if f else "")
    if not a.no_browser:
        webbrowser.open(url)
    return give({"url": url}, url)


def stage(ident, a) -> int:
    if ident not in {s.id for s in stages.every()}:
        raise Refused(f"There is no command {ident}. The stages are: {', '.join(s.id for s in stages.every())}. python3 explorer.py chip --help has the rest.")
    if not a.words:
        raise Refused(f"Give a design: chip {ident} FOLDER.")
    options = {}
    for w in a.words[1:]:
        k, eq, v = w.partition("=")
        if not eq:
            raise Refused(f"{w} should be NAME=VALUE.")
        options[k] = v
    return tell(stages.run(ident, design_of(a.words[0]), options), a)


def last(r) -> str:
    return f"{r['status']}{', but the files have changed since' if r['stale'] else ''}: {r['answer']}"


def show(f) -> str:
    out = [f"  top        {f.top or 'not known'}", f"  clock      {f.clock or 'none'}", f"  reset      {f.reset or 'none'}{', active low' if f.reset_low else ''}",
           f"  files      {' '.join(f.files) or 'none'}", f"  testbench  {' '.join(f.bench_files) or 'none'}"]
    if f.parameters:
        out.append("  parameters " + " ".join(f"{k}={v}" for k, v in f.parameters.items()))
    if f.guessed:
        out.append(f"  Guessed: {', '.join(f.guessed)}. chip.json can say otherwise.")
    return "\n".join([*out, *(f"  Wrong: {m['file'] or ''}{':' + str(m['line']) if m['line'] else ''} {m['text']}" for m in f.wrong)])


def tell(r, a) -> int:
    code = {"pass": 0, "fail": 1}.get(r["status"], 2)
    if a.json:
        print(json.dumps(r))
        return code
    out = [r["answer"] + ("  (The files have changed since this ran.)" if r["stale"] else "")]
    for m in r["messages"]:
        at = ":".join(str(x) for x in (m["file"], m["line"], m["column"]) if x)
        out.append(f"{at + ': ' if at else ''}{m['level']}: {m['text']}{typed(m.get('help'))}" + (f" [{m['code']}]" if m.get("code") else "") + (f" (cycle {m['cycle']:,})" if "cycle" in m else "") + (f"\n    {m['more']}" if m.get("more") else ""))
    if r["printed"]:
        out += ["", "It printed:", r["printed"][:4000]]
    if r["numbers"]:
        out += ["", *(f"  {n['name']:<28} {n['value']:>12,} {n.get('unit', '')}" .rstrip() if isinstance(n["value"], (int, float)) else f"  {n['name']:<28} {n['value']}" for n in r["numbers"])]
        out += [f"  {b}" for b in dict.fromkeys(f"Estimated for {n['basis']}" for n in r["numbers"] if n["source"] == "estimated")]
    cell = lambda c: str(c["text"] if isinstance(c, dict) else c)       # noqa: E731
    for t in r["tables"]:
        rows = [t["columns"], *([cell(c) for c in row] for row in t["rows"][:40])]
        wide = [max(len(str(row[i])) for row in rows) for i in range(len(t["columns"]))]
        out += ["", t["title"] + (f", estimated for {t['basis']}" if t["source"] == "estimated" else f", {t['source']}"), *("  " + "  ".join(f"{str(c):<{w}}" for c, w in zip(row, wide)).rstrip() for row in rows)]
        if len(t["rows"]) > 40:
            out.append(f"  and {len(t['rows']) - 40} more: --json has them all")
    out += ["", *r["caveats"], *([f"What this shows: {r['proves']}"] if r["status"] == "pass" else []), f"What it can't: {r['proves_not']}"]
    out += [f"Follow it: python3 explorer.py rtl longest {r['data']['recording']}, or rtl open {r['data']['recording']}"] if r.get("data", {}).get("recording") else []
    out += [f"{o['about']}: python3 explorer.py chip output {r['stage']} {r['path']} {o['file']}" for o in r["outputs"]]
    print("\n".join(out))
    return code
