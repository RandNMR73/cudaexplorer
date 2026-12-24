"""`explorer.py launch`: one recorded launch of a CUDA kernel looked at closely, on the page, as text or as data."""
from __future__ import annotations

import argparse
import json
import sys
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import launch_api as api  # noqa: E402
import launch_view as view  # noqa: E402
from launch_view import KINDS, VIEWS, Refused  # noqa: E402

DESCRIPTION = """One recorded launch of a CUDA kernel, looked at closely.

  python3 explorer.py launch                           the page, on an example
  python3 explorer.py launch FILE [VIEW]               a recording (a file, an id or an example) on the page
  python3 explorer.py launch FILE --text               what each view found, in a sentence each. --json for the same as data
  python3 explorer.py launch FILE VIEW --json          one view: warps, lanes, memory, caches, registers, units or slots
  python3 explorer.py launch FILE --row 9 --json       what every view says of instruction #9
  python3 explorer.py launch --answer ID               the recording of the kernel a saved answer of `why` is about (last for the newest)
  python3 explorer.py launch --list                    the examples and the recordings kept here
  python3 explorer.py launch take KERNEL.cu            record one on an L4 in your Modal workspace. It costs 2 to 4 cents and asks first

Everything but `take` runs nothing and costs nothing. Every number says whether it was measured, read from the compiled code, modelled, or isn't known.
A recording you open is also kept in ~/.cache/kernel-explorer/launches, so that answers of `why` about the same kernel lead to it."""


def sources(v, gpu) -> list:
    return ["", "Where the numbers come from"] + [f"  {KINDS[n['kind']].format(gpu=gpu) + ':':<30} {n['number']}. {n['how'][:1].upper()}{n['how'][1:]}" for n in v["numbers"]]


def show(run, v) -> str:
    """A view as text: its sentence, the table gpu/look.py prints, and where the numbers come from."""
    import contextlib
    import io
    out = [v["headline"]] + ([v["checked"]] if v["checked"] else [])
    if v["missing"]:
        return "\n".join(out + [v["missing"]])
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        view.look().VIEWS[v["view"]][1](v)
    return "\n".join(out + ["", said.getvalue().rstrip()] + [f"  note: {n}" for n in v["notes"]] + sources(v, run["gpu"]))


def title(run, got) -> str:
    where = f"{run['function']} in {run['file']}, on an {run['gpu']}"
    return where + (" (MADE UP, for a test)" if run["made"] else "" if got["launched"] else " (nothing about this kernel's run is measured)")


def show_all(run, got) -> str:
    out = [title(run, got), ""]
    for g in got["glance"]:
        out += [f"  {g['title']:<10} {g['missing'] or g['headline']}"]
    if got["answers"]:
        out += ["", "Saved answers about this kernel"]
        out += [f"  {a['id']}: {a['answer']}" + ("" if a["same_inputs"] else " (with other inputs)") + (f"\n    Its timeline: python3 explorer.py timeline {a['id']}" if a["timeline"] else "") for a in got["answers"]]
    return "\n".join(out + ["", "Look closer: add a view's name, such as memory, or --row N for one instruction."])


def show_row(run, r) -> str:
    out = [f"#{r['row']}  {r['sass']}" + (f"   line {r['line']}" if r["line"] else "")]
    out += [f"  {f['name']:<24} {f['value']}   [{KINDS[f['kind']].format(gpu=run['gpu'])}{'; ' + f['how'] if f['how'] else ''}]" for f in r["facts"]]
    out += [f"  waits for                #{w['row']} {w['sass']}" + (" of the turn before" if w["from_the_turn_before"] else "") + "   [Read from the compiled code]" for w in r["waits_for"]]
    return "\n".join(out if r["facts"] else out + ["  No view has anything on it."])


def take(argv) -> int:
    """gpu/look.py's `take`, which asks a person before it spends anything. The recording is kept, and written to -o FILE when one is given."""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        given = next((argv[i + 1] for i, x in enumerate(argv[:-1]) if x == "-o"), None)
        out = given or str(Path(d) / "launch.json")
        done = view.look().main(["take", *argv, *([] if given else ["-o", out])])
        if done:
            return done
        ident = api.keep(view.load(Path(out).read_bytes(), out))
    print(f"Kept as {ident}. Open it: python3 explorer.py launch {ident}")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    argv = argv[1:] if argv[:1] == ["launch"] else argv
    if argv[:1] == ["take"]:
        return take(argv[1:])
    ap = argparse.ArgumentParser(prog="explorer.py launch", description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="?", metavar="FILE", help="a recording: a file, an id from --list, or an example")
    ap.add_argument("view", nargs="?", metavar="VIEW", help=", ".join(VIEWS) + ". It can also come before FILE")
    ap.add_argument("--answer", metavar="ID", help="instead of FILE: a saved answer of `why`, or last")
    ap.add_argument("--list", action="store_true", help="the examples and the recordings kept here")
    ap.add_argument("--row", type=int, metavar="N", help="what every view says of one instruction")
    ap.add_argument("--text", action="store_true", help="print it instead of opening the page")
    ap.add_argument("--json", action="store_true", help="the same as data")
    ap.add_argument("--all", action="store_true", help="with a view's --json: every row and every warp. Without it, lists are cut to 40 and the answer says how many are left out")
    ap.add_argument("--sm", type=int, metavar="N", help="warps: only this SM")
    ap.add_argument("--warps", type=int, metavar="N", help="slots: this many warps, 1 to 48")
    ap.add_argument("--answered", choices=("l1", "l2", "memory"), default="l1", help="slots: where every load of device memory is taken to be answered")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--no-browser", action="store_true", help="only print the page's address")
    a = ap.parse_args(argv)
    if a.what in VIEWS and a.view not in VIEWS:
        a.what, a.view = a.view, a.what
    if a.view and a.view not in VIEWS:
        ap.error(f"there is no view {a.view}. There are: {', '.join(VIEWS)}")
    try:
        if a.list:
            s = api.state({})
            if a.json:
                print(json.dumps(s, indent=1))
                return 0
            print("\n".join(["Examples"] + [f"  {x['key'][8:]:<24}{x['title']}. {x['what']}" for x in s["examples"]] + ["Kept here"]
                            + ([f"  {x['key'][7:]:<24}{x['title']} on an {x['gpu']}, {time.strftime('%Y-%m-%d %H:%M', time.localtime(x['when']))}" + (" (MADE UP)" if x["made"] else "") for x in s["kept"]] or ["  none yet"])))
            return 0
        if a.answer and a.what:
            raise Refused("Give a recording or --answer, not both.")
        if (a.text or a.json or a.row is not None) and not (a.what or a.answer):
            raise Refused("Say which recording. List them with: python3 explorer.py launch --list")
        key = None
        if a.answer:
            key = api.for_answer(a.answer)
        elif a.what:
            file = Path(a.what)
            key = "launch=" + api.keep(view.load(file.read_bytes(), file.name)) if file.is_file() else api.named(a.what)
        if a.text or a.json or a.row is not None:
            run = api.get(key)
            head = {"key": key, "gpu": run["gpu"], "file": run["file"], "function": run["function"], "made": run["made"]}
            if a.row is not None:
                r = view.instruction(run, a.row)
                print(json.dumps({**head, **r}, indent=1) if a.json else show_row(run, r))
                return 0
            if not a.view:
                got = api.opened(key)
                print(json.dumps(got, indent=1) if a.json else show_all(run, got))
                return 0
            v = view.view(run, a.view, a.sm, a.warps, a.answered)
            print(json.dumps({**head, **(v if a.all else view.brief(v))}, indent=None if a.all else 1) if a.json else f"{title(run, {'launched': run['time'] or run['trace']})}\n{show(run, v)}")
            return 1 if v["missing"] else 0
    except (Refused, OSError) as err:
        raise SystemExit(str(err)) from None
    sys.path.append(str(Path(__file__).resolve().parents[1] / "cpu"))
    import control
    port = control.ensure(a.port or control.PORT)["port"]
    place = "&".join(([key] if key else []) + ([f"view={a.view}"] if a.view else []))
    url = f"http://127.0.0.1:{port}/launch/" + (f"#{place}" if place else "")
    print(url)
    control.say_outdated()
    if not a.no_browser:
        webbrowser.open(url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
