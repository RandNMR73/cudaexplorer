"""explorer.py rtl: hardware designs, and what a run did cycle by cycle, as text or JSON.

    rtl list                            the designs here, and what each still needs
    rtl setup NAME                      fetch a design's source and build its simulator, once
    rtl run FILE [--target T]           simulate a program and keep the recording
    rtl rows ID FROM TO [--unit U]      each instruction's way through the pipeline between two cycles, and what it waited for
    rtl signals ID FROM TO [NAME ...]   signals between two cycles (names with a [letter] or a * match all; none given: the list)
    rtl vcd ID FROM TO [NAME ...]       the same as a VCD file on standard output, for GTKWave or Surfer
    rtl longest ID [--line N] [--cause C]   the longest wait, to know where to look
    rtl forms FILE or DESIGN [--form F] [--all]   every form a program, or the design itself, goes through; --form prints one
    rtl compare FILE TARGET TARGET ...  one program on several designs, or on one with other parameters: tiny+MEM_LATENCY=100
    rtl open ID                         the recording in the page

ID is what `run` and `why` print, or "last". A TARGET is an id from `rtl list` or the path of a design's folder. --json gives data instead of text.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import webbrowser
from pathlib import Path

from . import build, design, explain, forms, view

EXPLORER = Path(__file__).resolve().parents[3] / "explorer.py"


def note_of(ident):
    if ident == "last":
        every = sorted((build.home() / "runs").glob("*/run.json"), key=lambda f: f.stat().st_mtime)
        if not every:
            raise LookupError("Nothing is recorded yet. Start with: python3 explorer.py rtl run FILE")
        ident = every[-1].parent.name
    return explain.kept(ident)


def main(argv) -> int:
    p = argparse.ArgumentParser(prog="explorer.py rtl", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, usage="explorer.py rtl COMMAND ...")
    sub = p.add_subparsers(dest="do", required=True, metavar="COMMAND")

    def command(name, *names, **more):
        c = sub.add_parser(name)
        for n in names:
            c.add_argument(n, type=int if n in ("start", "end") else str)
        c.add_argument("--json", action="store_true")
        return c
    command("list")
    command("setup", "name")
    c = command("run", "file")
    c.add_argument("--target")
    c.add_argument("--function")
    c = command("rows", "id", "start", "end")
    c.add_argument("--unit")
    for n in ("signals", "vcd"):
        command(n, "id", "start", "end").add_argument("names", nargs="*")
    c = command("longest", "id")
    c.add_argument("--line", type=int)
    c.add_argument("--cause")
    c = command("forms", "what")
    c.add_argument("--target")
    c.add_argument("--form", action="append", default=[])
    c.add_argument("--all", action="store_true")
    command("compare", "file").add_argument("targets", nargs="+")
    command("open", "id").add_argument("--no-browser", action="store_true")
    a = p.parse_args(argv)
    try:
        return go(a)
    except (build.Unavailable, build.Failed, design.Wrong, LookupError, ValueError, OSError) as err:
        if isinstance(err, KeyError):
            raise
        raise SystemExit(str(err)) from err


def go(a) -> int:
    def give(data, words):
        print(json.dumps(data) if a.json else words)
        return 0
    if a.do == "list":
        got = view.described()
        lines = []
        for d in got:
            if not d["ok"]:
                lines.append(d["why"])
                continue
            state = "" if d["fetched"] else f"  Its source isn't here yet: python3 explorer.py rtl setup {d['name']}"
            lines.append(f"{d['name']}: {d['title']}. {d['about']}{state}")
            lines += [f"  --target {t['id']:<18} {t['name']}{'' if t['built'] or not d['fetched'] else ' (built on its first run)'}" for t in d["targets"]]
            lines += [f"  +{k}={p['default']:<18} {p['about']}" for k, p in d["params"].items()]
        return give(got, "\n".join([*lines, "", "NVIDIA's and Apple's designs aren't public, so their chips can't be here."]))
    if a.do == "setup":
        d = design.load(a.name)
        build.fetch(d, say=lambda s: print(s, file=sys.stderr))
        took = {t: build.build(d, t)["seconds"] for t in d.get("TARGETS")}
        return give(took, "\n".join(f"{t} is ready. Its simulator took {s} s to build." for t, s in took.items()))
    if a.do == "run":
        note = explain.run(a.file, a.function, a.target)
        rec = explain.record_of(note)
        return give({"id": note["id"], "cycles": note["cycles"], "record": rec},
                    f"{rec['answer']}\n{note['cycles']:,} cycles, simulated{'' if note['done'] else ', not finished'}. Recording {note['id']}." + (f"\n{note['wrong']}" if note["wrong"] else ""))
    if a.do == "forms":
        only = ["all"] if a.all else a.form
        doc = forms.program(a.what, a.target, only=only) if Path(a.what).is_file() else forms.hardware(a.what, a.target, only)
        if a.json or not a.form:
            missing = [m for m in doc["missing"] if "form" not in m]
            return give(doc, "\n".join([*(f"{f['id']:<28} {len(f['text'].splitlines()):>8,} lines  {f['title']}" for f in doc["forms"]), *(f"{m['form']:<28} {'':>8}        {m['title']}" for m in doc["missing"] if "form" in m),
                                        "", *(f"Not here: {m['title']}. {m['why']}" for m in missing), "", "--form NAME prints one."]))
        for f in doc["forms"]:
            if f["id"] in a.form:
                sys.stdout.write(f["text"])
        return 0
    if a.do == "compare":
        got = explain.compare(a.file, a.targets)
        return give(got, "\n".join(f"{g['cycles']:>10,} cycles  {g['ratio']:.2f}x  {g['name']}: " + ", ".join(f"{k} {v:.0%}" for k, v in sorted(g["causes"].items(), key=lambda x: -x[1])[:3]) for g in got))
    note = note_of(a.id)
    if a.do == "rows":
        return give(view.rows(note, a.start, a.end, a.unit), "") if a.json else give(None, view.rows_text(note, a.start, a.end, a.unit))
    if a.do in ("signals", "vcd"):
        if not a.names and a.do == "signals":
            every = view.overview(note)["signals"]
            return give(every, "\n".join(f"{s['name']:<16} {s['bits'] or '?':>3} bits  {s['path']}" for s in every))
        names = view.chosen(note, a.names or list(design.load(note["design"]).ids))
        if a.do == "vcd":
            print(view.vcd(note, names, a.start, a.end), end="")
            return 0
        return give(view.signals(note, names, a.start, a.end) if a.json else None, "" if a.json else view.signals_text(note, names, a.start, a.end))
    if a.do == "longest":
        got = view.longest(note, a.line, None, a.cause)
        if not got:
            return give(None, "No such wait.")
        rule = view.overview(note)["rules"].get(got["rule"]) or {"detail": "working", "cause": "", "signals": []}
        return give({**got, **rule}, f"{got['unit']}, cycles {got['start']:,} to {got['end'] - 1:,}: {rule['detail']}{' (' + rule['cause'] + ')' if rule['cause'] else ''}\n"
                                     f"Signals: {' '.join(rule['signals']) or 'none'}")
    started = subprocess.run([sys.executable, str(EXPLORER), "start"], capture_output=True, text=True, timeout=120)
    if started.returncode:
        raise SystemExit(started.stderr.strip())
    url = started.stdout.strip().rsplit("/cpu/", 1)[0] + f"/rtl/#r={note['id']}"
    print(url)
    if not a.no_browser:
        webbrowser.open(url)
    return 0
