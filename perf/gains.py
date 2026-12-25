"""What would I gain? Experiments on a whole program: make one line faster in effect, or run it over a range of threads, sizes or any setting.

    python3 explorer.py causal --repeat --run ./program ARGS       which line, made faster, would shorten the run, and by how much
    python3 explorer.py causal --goal rate --at NAME --repeat --run ./program        the same for the time between visits to a mark in the code
    python3 explorer.py causal --goal latency --at NAME --repeat --run ./program     the same for the time from a region's begin to its end
    python3 explorer.py scaling --threads 1..8 --repeat --run ./program {n}          how much more threads help, and what stops it
    python3 explorer.py scaling --size 1000..64000 --repeat --run ./program {n}      how time and memory grow, and which function grows fastest
    python3 explorer.py sweep block=16..4096 --repeat --run ./program --block {block}      any setting: the best value, and where the curve bends
    python3 explorer.py experiments [ID]                           the saved ones, or one again

Each runs the program many times, so --repeat has to be there: it says that this does no harm. Without it, the number of runs is told and nothing is run.
{n} in the command stands for the value; --env NAME={n} puts it in a variable instead. docs/PERF_CAUSAL.md is the guide.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import secrets
import shlex
import shutil
import signal
import sys
import textwrap
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli  # noqa: E402
from cli import Refused  # noqa: E402

VERBS = ("causal", "scaling", "sweep", "experiments")
MOST_LINES, MOST_BLOCKS = 12, 50


# --- kept on disk ---

def home() -> Path:
    return cli.folder().parent / "experiments"


def save(kind, command, folder, sha, result) -> dict:
    now = time.time()
    kept = {"format": 1, "id": time.strftime("%Y%m%d-%H%M%S-", time.localtime(now)) + secrets.token_hex(2), "when": now, "kind": kind,
            "request": {"command": list(command), "folder": folder}, "program_sha256": sha, "result": result}
    try:
        home().mkdir(parents=True, exist_ok=True)
        tmp = home() / f".{kept['id']}.{os.getpid()}"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            json.dump(kept, f)
        os.replace(tmp, home() / f"{kept['id']}.json")
    except OSError as err:
        print(f"Not saved: {err}", file=sys.stderr)
        kept["id"] = None
    return kept


def read(file) -> dict | None:
    try:
        k = json.loads(file.read_text(encoding="utf-8"))
        return k if k["format"] == 1 and k["id"] == file.stem and k["kind"] in VERBS[:3] and isinstance(k["result"], dict) and isinstance(k["request"]["command"], list) and k["when"] >= 0 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def saved():
    """The kept experiments, the newest first."""
    return sorted((k for k in map(read, home().glob("*.json")) if k), key=lambda k: -k["when"])


def find(name) -> dict:
    if name == "last":
        got = saved()[:1]
    else:
        files = [f for f in home().glob("*.json") if name in f.stem]
        if len(files) > 1:
            raise Refused(f"More than one experiment matches {name!r}. {cli.PROG} experiments lists them.")
        got = [k for k in map(read, files) if k]
    if not got:
        raise Refused(f"There is no experiment {name!r}. {cli.PROG} experiments lists them." if name != "last" else f"There is no experiment yet. Begin with: {cli.PROG} causal --repeat --run ./program")
    return got[0]


# --- for `next` ---

def about(kept) -> dict | None:
    """The newest experiment with lines on the same program as a saved answer: the same command, folder and file, not one bit changed."""
    q = kept["request"]
    if not q.get("command") or not kept.get("file_sha256"):
        return None
    return next((k for k in saved() if k["kind"] == "causal" and k["result"]["goal"]["kind"] == "total" and k["request"] == {"command": q["command"], "folder": q.get("folder")}
                 and k["program_sha256"] == kept["file_sha256"]), None)


def tried(experiment, file, line) -> dict | None:
    """What the experiment says of one line: {faster, value, low, high, verdict, id, reliable}, or None when it wasn't tried there."""
    r = next((r for r in (experiment or {"result": {"rows": []}})["result"]["rows"] if (r["file"], r["line"]) == (file, line)), None)
    c = r and r["verdict"] != "unknown" and r["best"]
    return {"faster": c["faster"], **{k: c["gain"][k] for k in ("value", "low", "high")}, "verdict": r["verdict"], "id": experiment["id"], "reliable": experiment["result"]["reliable"], "source": "experiment"} if c else None


def said(x) -> str:
    """One experiment's word on a line, for `next`."""
    got = ("gains nothing that can be told from noise" if x["verdict"] == "nothing" else f"{'makes the run longer' if x['value'] < 0 else 'shortens the whole run'} by {cli.part(abs(x['value']))} ({cli.part(x['low'])} to {cli.part(x['high'])})")
    return f"By experiment, this line {x['faster']}% faster {got}." + ("" if x["reliable"] else " The Mac was busy then, so this is unsure and doesn't change the order.")


# --- asking ---

def program(command) -> tuple[list, str]:
    if not command:
        raise Refused(f"Give --run last, with the command after it: {cli.PROG} causal --repeat --run ./program its arguments")
    found = shutil.which(command[0])
    if not found:
        raise Refused(f"There is no program {command[0]} here. Check the name, or start it with ./ when it is in this folder.")
    return [found, *command[1:]], cli.sha(found)


def progress(done, of, unit):
    if sys.stderr.isatty():
        print(f"\r{done} of {of} {unit} ", end="" if done < of else "\n", file=sys.stderr, flush=True)


def harmless(args, runs):
    if not args.repeat:
        raise Refused(f"This would run the program {runs}. Nothing was run. Add --repeat if that does no harm: not for a program that sends, writes elsewhere, deletes or charges.")


def causal(args) -> dict:
    from whole import causal as engine
    command, sha = program(args.run)
    try:
        speeds = sorted({int(x) for x in args.faster.split(",")})
    except ValueError:
        speeds = [0]
    if not 1 <= len(speeds) <= 8 or speeds[0] < 1 or speeds[-1] > 95:
        raise Refused("--faster takes whole per cents from 1 to 95 with commas between them, such as 25,50,75.")
    if args.goal != "total" and args.blocks != engine.BLOCKS:
        raise Refused("--blocks goes with the goal total. A rate or a latency takes --seconds.")
    if not 1 <= args.most <= MOST_LINES or not 2 <= args.blocks <= MOST_BLOCKS or not 1 <= args.seconds <= 3600:
        raise Refused(f"--most goes from 1 to {MOST_LINES}, --blocks from 2 to {MOST_BLOCKS} and --seconds from 1 to 3600.")
    lines = len(args.line or []) or args.most
    harmless(args, f"up to {1 + engine.TRIES * (1 + args.blocks * (lines * len(speeds) + 2))} times" if args.goal == "total" else f"again and again for about {args.seconds} seconds")
    got = engine.experiment(command, args.goal, args.at or "", "function" if args.functions else "line", tuple(args.line or ()), args.most, speeds, args.blocks, args.seconds, progress)
    return save("causal", args.run, str(Path.cwd()), sha, got)


def swept(args) -> dict:
    from whole import scaling as engine
    if args.verb == "sweep":
        name, eq, text = args.setting.partition("=")
        if not eq or not name.isidentifier():
            raise Refused(f"{args.setting!r} should be a name and its values, such as block=16..4096 or batch=1,8,32.")
        kind = "setting"
    else:
        if bool(args.threads) == bool(args.size):
            raise Refused("Give either --threads 1..8 or --size 1000..64000.")
        kind, name, text = ("threads", "threads", args.threads) if args.threads else ("size", "size", args.size)
    # threads are few, and each count matters: 1..8 is every one of them
    values = engine.values_of(text + ":1" if kind == "threads" and ".." in text and ":" not in text and "," not in text else text)
    env = {}
    for e in args.env or []:
        k, eq, v = e.partition("=")
        if not eq or not k.isidentifier():
            raise Refused(f"--env {e!r} should be NAME=value, such as OMP_NUM_THREADS={{n}}.")
        env[k] = v
    if not 2 <= args.runs <= 50:
        raise Refused("--runs goes from 2 to 50.")
    if kind == "threads" and values[-1] > 64:
        raise Refused("At most 64 threads.")
    command, sha = program(args.run)
    engine.filled(command, env, name, values[0])
    more = {"threads": 1, "size": engine.LOOKS, "setting": 0}[kind]
    harmless(args, f"{'up to ' if kind == 'size' else ''}{(args.runs + more) * len(values)} times: {args.runs + more} for each of {', '.join(map(str, values))}")
    got = engine.sweep(command, kind, name, values, env, args.runs, args.bytes or 0, progress)
    return save("sweep" if kind == "setting" else "scaling", args.run, str(Path.cwd()), sha, {**got, "env": env})


# --- text ---

def share(v) -> str:
    return f"{v:.0%}" if abs(v) >= 0.005 else "0%"


def ranged(g, show=share) -> str:
    return "not known" if not g else show(g["value"]) + (f" ({show(g['low'])} to {show(g['high'])})" if g["low"] is not None else "")


def spot(r) -> str:
    return cli.text(f"{Path(r['file']).name}:{r['line']}")


def causal_text(x, bold) -> list[str]:
    out = [bold(x["answer"]), ""] if not x["rows"] else ["\n".join(cli.wrap(x["answer"])), ""]
    if x["rows"]:
        speeds = [c["faster"] for c in x["rows"][0]["curve"]]
        out += [bold({"total": "How much shorter the whole run gets", "rate": f"How much shorter the time for each {x['goal']['name']} gets", "latency": f"How much shorter {x['goal']['name']} gets, from begin to end"}[x["goal"]["kind"]])]
        head = [["line", "time", *(f"{s}% faster" for s in speeds), "by gain, by time", ""]]
        out += cli.columns(head + [[spot(r), cli.part(r["time"]), *(ranged(c["gain"]) for c in r["curve"]), f"{r['rank']}, {r['time_rank']}", cli.text(r["function"].split("(")[0]) + (
            "" if r["agrees"] is not False else "  time spent would say otherwise")] for r in x["rows"]], right=(1,))
        out += ["", *cli.wrap("The gains come from experiments: every other thread was held while the line ran, and the held time was taken off. The ranges hold the true value 9 times in 10 if the runs scatter as noise does.", "  ")]
    out += ["", f"  Now: {ranged(x['baseline'], cli.seconds)}, from {x['runs']} runs, up to {x['threads']} threads at once."]
    return out


def sweep_text(x, bold) -> list[str]:
    out, kind = ["\n".join(cli.wrap(x["answer"])), ""], x["over"]
    if kind == "threads":
        rows = [["threads", "time", "times as fast", "of full", "lost most to"]]
        for p in x["points"]:
            top = next((l for l in p["lost"] if l["id"] != "useful" and l["share"] >= 0.03), None)
            rows.append([str(p["n"]), cli.seconds(p["seconds"]["value"]), ranged(p["speedup"], lambda v: f"{v:.2f}"), cli.part(p["efficiency"]), f"{top['id']}, {cli.part(top['share'])}" if top else ""])
        out += cli.columns(rows, right=(0,))
        last = x["points"][-1]
        if last["lost"]:
            out += ["", bold(f"Where the time of {last['n']} threads went")]
            out += cli.columns([[l["id"], cli.part(l["share"]) if l["share"] >= 0 else f"-{cli.part(-l['share'])}", l["source"] or "", l["evidence"] + (f". Most at {spot(l['where'])} in {cli.text(l['where']['function'])}" if l.get("where") else "")] for l in last["lost"]], right=(1,))
        f = x["fit"]
        if f:
            out += ["", *cli.wrap(f"Modelled (Universal Scalability Law, {f['points']} points): {f['serial']:.1%} of the work is serial, and each pair of threads costs {f['crosstalk']:.2%} more." + (f" By that law {f['best_n']:.0f} threads would be the best." if f["best_n"] and f["best_n"] <= 2 * last["n"] else ""), "  ")]
    elif kind == "size":
        out += cli.columns([["size", "time", "instructions", "most memory"]] + [[f"{p['n']:,}", ranged(p["seconds"], cli.seconds), cli.num(p["counts"]["instructions"]), f"{p['counts']['bytes'] / 1e6:,.1f} MB"] for p in x["points"]], right=(0, 2))
        from whole.scaling import words_of
        out += ["", bold("How it grows")] + cli.columns([[n, words_of(x["fit"][k]), f"power {x['fit'][k]['power']:.2f} ({x['fit'][k]['low']:.2f} to {x['fit'][k]['high']:.2f})" if x["fit"][k] else ""] for k, n in (("instructions", "instructions"), ("seconds", "time"), ("bytes", "memory"))])
        if x["grows"]:
            out += ["", bold("Functions, the fastest growing first")]
            out += cli.columns([[spot(g), cli.text(g["function"].split("(")[0]), cli.part(g["share"]), g["words"] + (f", power {g['fit']['low']:.1f} to {g['fit']['high']:.1f}" if g["fit"] else "") + ("  <- steep" if g["steep"] else "")] for g in x["grows"][:10]], right=(2,))
    else:
        best = x["best"]["n"]
        out += cli.columns([[x["name"], "time", ""]] + [[f"{p['n']:,}", ranged(p["seconds"], cli.seconds), "best" if p["n"] == best else ""] for p in x["points"]], right=(0,))
    b = x.get("bend")
    if b:
        out += ["", *cli.wrap(f"The curve bends between {b['after']:,} and {b['before']:,}. {b['why']['evidence'][0].upper()}{b['why']['evidence'][1:]} (measured).", "  ")]
    return out


def text(k, bold=lambda s: s) -> str:
    x = k["result"]
    out = [*cli.wrap(shlex.join(k["request"]["command"])), "", *(causal_text if k["kind"] == "causal" else sweep_text)(x, bold)]
    if x["caveats"]:
        out += ["", bold("Keep in mind")] + [l for c in x["caveats"] for l in cli.wrap(c, "  - ")]
    if k["id"]:
        out += ["", f"Kept as {k['id']}" + (". `next` on an answer about the same program now uses it." if k["kind"] == "causal" and x["goal"]["kind"] == "total" else ".")]
    return "\n".join(out)


def row_of(k) -> dict:
    return {"id": k["id"], "kind": k["kind"], "command": shlex.join(k["request"]["command"]), "folder": k["request"]["folder"], "answer": k["result"]["answer"], "reliable": k["result"]["reliable"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="explorer.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="verb", required=True)
    c = sub.add_parser("causal", help="which line, made faster, would shorten the run")
    c.add_argument("--goal", choices=("total", "rate", "latency"), default="total", help="total: the whole run. rate: the time for each visit to a mark. latency: from a region's begin to its end")
    c.add_argument("--at", metavar="NAME", help="the mark or region, for rate and latency; not needed when there is only one")
    c.add_argument("--line", action="append", metavar="FILE:LINE", help="try this line, or this function by name (repeatable); the hottest ones when left out")
    c.add_argument("--functions", action="store_true", help="try whole functions rather than lines")
    c.add_argument("--most", type=int, default=4, metavar="N", help="how many lines to try (4)")
    c.add_argument("--faster", default="25,50,75", metavar="PER CENT", help="how much faster to make each (25,50,75)")
    c.add_argument("--blocks", type=int, default=5, metavar="N", help="runs of each line at each speed (5); more make the ranges narrower")
    c.add_argument("--seconds", type=int, default=60, metavar="S", help="for rate and latency: how long to go on (60)")
    s = sub.add_parser("scaling", help="how more threads or larger input change its time")
    s.add_argument("--threads", metavar="1..8", help="the numbers of threads")
    s.add_argument("--size", metavar="1000..64000", help="the sizes of the input: doubling, or 1000..5000:1000 for steps, or 1000,3000,9000")
    w = sub.add_parser("sweep", help="any setting: the best value, and where the curve bends")
    w.add_argument("setting", metavar="NAME=VALUES", help="block=16..4096, batch=1,8,32 or n=100..800:50")
    for p in (s, w):
        p.add_argument("--env", action="append", metavar="NAME={n}", help="a variable to set, for programs that take the value from there (repeatable)")
        p.add_argument("--runs", type=int, default=5, metavar="N", help="runs of each value (5)")
        p.add_argument("--bytes", type=int, metavar="B", help="how many bytes one unit of the setting works on, to compare with the caches")
    for p in (c, s, w):
        p.add_argument("--repeat", action="store_true", help="yes, run the program many times: it does no harm")
        p.add_argument("--json", action="store_true")
        p.add_argument("--run", nargs=argparse.REMAINDER, metavar="COMMAND", help="the program and its arguments. Must come last")
    e = sub.add_parser("experiments", help="the saved ones")
    e.add_argument("id", nargs="?", help="one of them in full, or last")
    e.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    colour = sys.stdout.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"

    def bold(s):
        return f"\x1b[1m{s}\x1b[0m" if colour else s

    def stop(*_):
        raise KeyboardInterrupt
    with contextlib.suppress(ValueError):       # not the main thread
        signal.signal(signal.SIGTERM, stop)     # so the program under test is stopped too
    try:
        if args.verb == "experiments" and not args.id:
            rows = [row_of(k) for k in saved()]
            print(json.dumps(rows, indent=1) if args.json else "\n".join(cli.columns([[r["id"], r["kind"], r["command"][:40], r["answer"]] for r in rows])) or f"There is no experiment yet. Begin with: {cli.PROG} causal --repeat --run ./program")
            return 0
        if args.verb != "experiments" and sys.platform != "darwin":
            raise Refused("Experiments run on macOS only so far.")
        k = find(args.id) if args.verb == "experiments" else causal(args) if args.verb == "causal" else swept(args)
        print(json.dumps(k, indent=1) if args.json else text(k, bold))
        return 0
    except Refused as err:
        said_ = str(err)
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
        return 130
    except Exception as err:  # noqa: BLE001
        from whole.explain import Failed
        if not isinstance(err, Failed):
            raise
        said_ = str(err)
    print("\n".join(textwrap.wrap(cli.text(said_), cli.WIDTH, break_long_words=False, break_on_hyphens=False)), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
