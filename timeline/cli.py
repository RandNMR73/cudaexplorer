"""`explorer.py timeline`: a saved timeline, or a saved answer that kept one, on the page or as text."""
from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import timeline_api  # noqa: E402
from timeline_view import WAIT, WORK, Refused, open_file, open_record, span  # noqa: E402

SAID = {WORK: "working", WAIT: "waiting", "gap": "between stages", "before": "before the first stage"}


def show(v, most=12) -> str:
    p = v.page()
    lines = [v.answer, *([p["untried"]] if p["untried"] else []), "", f"  {p['title']}: {len(p['places'])} x {p['place']}, {len(p['workers'])} x {p['kind']}, {p['pieces']:,} pieces, {span(p['ns'])}"
             + (" (MADE UP, for testing)" if p["made"] else f" ({p['source']} by {p['tool']})")]
    lines += ["", f"  {'Stage':<28}{'working':>9}{'waited for':>12}{'pieces':>8}{'median':>10}{'longest':>10}   halving it saves"]
    for s in sorted(p["stages"], key=lambda s: -s["share"])[:most]:
        saves = "not known" if not s["saves"] else "{:.0%}".format(s["saves"]["low"]) + (" to {:.0%}".format(s["saves"]["high"]) if s["saves"]["high"] - s["saves"]["low"] >= 0.005 else "") + ", modelled"
        lines.append(f"  {s['name'][:27]:<28}{s['work']:>9.1%}{format(s['held'], '.1%') if s['held'] is not None else '-':>12}{s['count']:>8,}{span(s['median']) if s['median'] is not None else '-':>10}"
                     f"{span(s['longest']['ns']) if s['longest'] else '-':>10}   {saves}")
    lines.append("  Waited for: how much of the run the others stood still for that stage. Both are averages over all, and more than one can be waited for at once.")
    if p["chain"]:
        lines += ["", "  What set the run's length " + ("(by the file's links from each call to the work it started)" if p["linked"] else "(worked out from the times: the file doesn't say what ended a wait)")]
        lines += [f"    {r['share']:>6.1%}  {span(r['ns']):>8}  {SAID[r['state']]}{' in ' + r['stage'] if r['stage'] else ''}" for r in p["chain"]["by"][:most]]
    if p["blockers"]:
        lines += ["", "  What the others waited for (all their waiting added up)"]
        for b in p["blockers"][:most // 2]:
            x = p["workers"][b["worker"]]
            lines.append(f"    {span(b['held']):>8}  in {b['waits']:,} wait{'s' if b['waits'] != 1 else ''} for {b['stage'] or 'no stage'} on {x['name']}, {x['place']}: it took {span(b['end'] - b['start'])}, "
                         f"and the median {span(b['median'])}")
    if p["waits"]:
        lines += ["", "  Longest waits"]
        for w in p["waits"][:most // 2]:
            x = p["workers"][w["worker"]]
            by = w["by"] and p["workers"][w["by"][0]["worker"]]
            ended = f"probably ended by {by['name']} on {by['place']}, in {w['by'][0]['stage'] or 'no stage'}" + (f", and {len(w['by']) + w['others'] - 1} more" if len(w["by"]) > 1 else "") if by else (
                "nobody else finished anything during it" if v.whole else "what ended it can't be told")
            lines.append(f"    {span(w['end'] - w['start']):>8}  {x['name']} on {x['place']}, in {w['stage'] or 'no stage'}, from {span(w['start'])}: {ended}")
    return "\n".join(lines + ["", "  Keep in mind"] + [f"    - {c}" for c in p["caveats"]])


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    argv = argv[1:] if argv[:1] == ["timeline"] else argv
    ap = argparse.ArgumentParser(prog="explorer.py timeline", description="Every SM, warp or thread over time: its stages and waits, what probably ended each wait, and the chain that set the run's length.")
    ap.add_argument("what", nargs="?", help="a Helion, Intra-Kernel Profiler, Megakernels (.mkprof), PyTorch, Nsight Systems (.sqlite) or other Chrome trace; an id from `history`, or `last`; nothing for the page's examples")
    ap.add_argument("--text", action="store_true", help="print it instead of opening the page")
    ap.add_argument("--json", action="store_true", help="the same as data; times are in ns")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--no-browser", action="store_true", help="only print the page's address")
    a = ap.parse_args(argv)
    try:
        file = a.what and Path(a.what)
        if a.text or a.json:
            if not a.what:
                raise Refused("Say which file, or an id from: python3 explorer.py history")
            if file.is_file():
                v = open_file(file)
            else:
                cli = timeline_api.history()
                try:
                    v = open_record(cli.find(a.what))
                except cli.Refused as err:
                    raise Refused(f"{a.what} is no file here. {err}") from None
            print(json.dumps(v.page()) if a.json else show(v))
            return 0
    except (Refused, OSError) as err:
        raise SystemExit(str(err)) from None
    sys.path.append(str(Path(__file__).resolve().parents[1] / "cpu"))
    import control
    port = control.ensure(a.port or control.PORT)["port"]
    place = ""
    if a.what:
        got = control.ask("open", {"path": str(file.resolve())} if file.is_file() else {"record": a.what}, page="timeline")
        if not got:
            raise SystemExit("The explorer stopped answering.")
        place = "#" + urllib.parse.urlencode({"open": got[1]["id"]})
    url = f"http://127.0.0.1:{port}/timeline/{place}"
    print(url)
    control.say_outdated()
    if not a.no_browser:
        webbrowser.open(url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
