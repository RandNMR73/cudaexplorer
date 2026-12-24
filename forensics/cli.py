"""`explorer.py forensics`: which chip is this really, and which parts of it are switched off."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import forensic  # noqa: E402
import forensic_read  # noqa: E402
import forensic_time  # noqa: E402

MARK = {"read": "read", "measured": "measured", "documented": "documented", "inferred": "inferred"}


def show(v):
    lines = []
    if not v["chips"]:
        return "No chip here that this can read. It reads Apple silicon Macs, and on Linux AMD and Intel processors, AMD GPUs and NVIDIA GPUs. For a Tenstorrent card, give it the file that tt-umd's `topology -f FILE` writes."
    for c in v["chips"]:
        title = c["name"] or c["die_name"] or "An unknown chip"
        lines += ["", f"{title}" + (f": die {c['die_name']}" if c["die_name"] and c["die_name"] != title else "")]
        if v["example"]:
            lines.append("  MADE-UP ANSWERS, for testing. Not a real chip.")
        lines.append(f"  How sure: {c['sure']}" + (f" {c['scope']}" if c["sure"] in ("high", "medium") else "") + f". {c['why']}")
        lines += ["", f"  {'':<26}{'on':>6}{'full':>7}{'off':>6}   where the two numbers come from"]
        for r in c["levels"]:
            if r["on"] is None and r["full"] is None:
                continue
            cell = lambda x: "?" if x is None else str(x)       # noqa: E731
            why = f"on: {r['on_kind'] or 'not read'}; full: {r['full_kind'] or 'not known'}" + (f" ({r['full_source']['text']})" if r["full_source"] and r["full_kind"] != "read" else "")
            lines.append(f"  {r['many']:<26}{cell(r['on']):>6}{cell(r['full']):>7}{cell(r['off']):>6}   {why}")
        lines += ["", "  Which ones are off"]
        for o in c["off"]:
            if not o["slots"] and not o["missing"]:
                lines.append(f"    {o['one']}: none. Every bit of the mask is set.")
            else:
                by = [f"group {i}: {', '.join(str(b) for a, b in o['slots'] if a == i)}" for i in sorted({a for a, _ in o["slots"]})]
                by += ["all of group " + ", ".join(map(str, o["missing"]))] if o["missing"] else []
                lines.append(f"    {o['one']} (counted from 0): {'; '.join(by)}")
        if not c["off"]:
            lines.append("    This chip's software gives counts, not places.")
        fits, named = [p for p in c["products"] if p["fits"]], [p for p in c["products"] if p["named"]]
        if c["products"]:
            lines += ["", f"  Products with these counts: {', '.join(p['name'] for p in fits) or 'none in the catalogue'}" + (". The counts can't tell them apart." if len(fits) > 1 else "")]
            others = [p for p in c["products"] if not p["fits"]]
            if others:
                lines.append(f"  Also cut from this die: {', '.join(p['name'] for p in others)}")
            if named and not named[0]["fits"]:
                lines.append(f"  It calls itself {named[0]['name']}.")
        lines += ["", "  Evidence"] + [f"    {MARK[e['kind']]:<11}{e['text']}" for e in c["evidence"]]
        for head, each in (("Evidence that disagrees", c["disagreements"]), ("Notes", c["notes"])):
            if each:
                lines += ["", f"  {head}"] + [f"    {x}" for x in each]
        for x in c["disputes"]:
            lines += ["", f"  Sources disagree: {x['what']}"] + [f"    {val}: {forensic.source(s)['text']}" for val, s in x["values"]] + [f"    {x['note']}"]
    return "\n".join(lines).strip("\n")


def show_die(d):
    levels = forensic.catalogue()["levels"]
    lines = [f"{d['name']} ({d['maker']}, {d['family']}), one {d['per']}", ""]
    keys = [k for k in levels if k in d["design"] or any(k in p["on"] for p in d["products"])]
    wide = max([len(p["name"]) for p in d["products"]] + [15]) + 2
    lines.append("  " + " " * wide + "  ".join(f"{levels[k][1][:18]:>8}" for k in keys))

    def row(name, vals):
        return f"  {name:<{wide}}" + "  ".join(f"{str(vals[k][0]) + ('*' if vals[k][1].startswith('inferred') else '') if k in vals else '?':>{max(8, len(levels[k][1][:18]))}}" for k in keys)
    lines += [row("The full design", d["design"])] + [row(p["name"], p["on"]) for p in d["products"]]
    lines += ["", "  * worked out, not stated by a source"] + [f"  {x}" for x in d["notes"]]
    for x in d["disputes"]:
        lines += ["", f"  Sources disagree: {x['what']}"] + [f"    {v}: {forensic.source(s)['text']}" for v, s in x["values"]] + [f"    {x['note']}"]
    used = dict.fromkeys(s for part in (d["design"], *(p["on"] for p in d["products"])) for _, s in part.values() if not s.startswith("inferred"))
    return "\n".join(lines + ["", "  Sources"] + [f"    {forensic.source(s)['text']}: {forensic.source(s)['link'] or 'this project'}" for s in used])


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    argv = argv[1:] if argv[:1] == ["forensics"] else argv
    ap = argparse.ArgumentParser(prog="explorer.py forensics", description="Which die is this chip, how many units does the full design hold, and which are switched off here.",
                                 epilog="Also: `forensics dies [ID]` shows the catalogue, `forensics export` writes chips/die-*.json. Only reads. Never shows or saves serial numbers or other numbers of one unit.")
    ap.add_argument("what", nargs="?", help="a reading saved on another computer, a Tenstorrent cluster descriptor, or the word dies or export; nothing for this computer")
    ap.add_argument("id", nargs="?", help="with dies: which one")
    ap.add_argument("--json", action="store_true", help="the same as data")
    ap.add_argument("--time", action="store_true", help="also measure: core to core, and cache sizes (about a minute, macOS)")
    ap.add_argument("--save", metavar="FILE", help="write the reading to a file, to be looked at on another computer")
    a = ap.parse_args(argv)
    try:
        if a.what == "dies":
            if a.id:
                print(json.dumps(forensic.die(a.id), indent=1, ensure_ascii=False) if a.json else show_die(forensic.die(a.id)))
            elif a.json:
                print(json.dumps(forensic.catalogue(), ensure_ascii=False))
            else:
                for d in forensic.catalogue()["dies"]:
                    print(f"{d['id']:<12}{d['maker']:<13}{d['name']:<20}{', '.join(p['name'] for p in d['products'])}")
            return 0
        if a.what == "export":
            to = Path(__file__).resolve().parents[1] / "chips"
            to.mkdir(exist_ok=True)
            for d in forensic.catalogue()["dies"]:
                (to / f"die-{d['id']}.json").write_text(json.dumps(forensic.export(d), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"{len(forensic.catalogue()['dies'])} files in {to}")
            return 0
        if a.what:
            reading, timing = forensic_read.parse(Path(a.what).read_text(encoding="utf-8")), None
        else:
            reading, timing = forensic_read.here(), forensic_time.measure() if a.time else forensic_time.saved()
        reading = forensic.clean(reading)
        if a.save:
            Path(a.save).write_text(json.dumps(reading, indent=1) + "\n", encoding="utf-8")
        got = forensic.verdict(reading, timing)
    except (forensic.Refused, OSError, ValueError) as err:
        raise SystemExit(str(err)) from None
    print(json.dumps(got, indent=1, ensure_ascii=False) if a.json else show(got))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
