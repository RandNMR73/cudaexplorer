"""The commands of the profiler over time: record, history --runs, compare --program, guard and bisect. docs/PERF_ALWAYS.md."""
from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
import time
from collections import Counter
from pathlib import Path

import cli

from . import bench, changed, foreign, recorder, running
from . import store as S

VERBS = ("record", "guard", "bisect")
PATHS = 3000                        # in a difference; smaller ones are added up
SLOWER, UNSURE = 3, 4               # exit codes: 1 stays for what couldn't run at all


# --- what people type ---

def label(s) -> tuple:
    k, eq, v = s.partition("=")
    if not eq or not k.strip():
        raise argparse.ArgumentTypeError(f"{s!r} should be name=value, such as size=large")
    return k.strip(), v


def moment(s) -> float:
    """A time: 2026-12-24, 2026-12-24T15:30, or so long ago: 90m, 6h, 7d."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([smhdw])", s)
    if m:
        return time.time() - float(m[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[m[2]]
    for form in ("%Y-%m-%d", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
        try:
            return time.mktime(time.strptime(s, form))
        except ValueError:
            continue
    raise argparse.ArgumentTypeError(f"{s!r} should be a day such as 2026-12-24, a time such as 2026-12-24T15:30, or how long ago: 90m, 6h, 7d")


def percent(s) -> float:
    try:
        v = float(s.rstrip("%"))
    except ValueError:
        v = -1
    if not 0 <= v <= 1000:
        raise argparse.ArgumentTypeError(f"{s!r} should be a percentage, such as 3 or 3%")
    return v / 100


def search_options(p):
    p.add_argument("--program", help="part of a program's or file's name")
    p.add_argument("--version", help="the beginning of a commit or of the name given with record --version")
    p.add_argument("--since", type=moment, metavar="TIME", help="such as 2026-12-24 or 7d (seven days ago)")
    p.add_argument("--until", type=moment, metavar="TIME")
    p.add_argument("--label", action="append", type=label, metavar="NAME=VALUE", help="as given to record (repeatable)")


def add(sub, history, compare):
    r = sub.add_parser("record", help="run a program with the light recorder in it, for as long as it runs, into the history")
    r.add_argument("--version", help="what to call this version; the git commit of this folder when left out")
    r.add_argument("--label", action="append", type=label, metavar="NAME=VALUE", help="to find it by later (repeatable)")
    r.add_argument("--stop", nargs="?", const="", metavar="ID", help="end a recording that is going on and leave its program running; all of them without an ID")
    r.add_argument("--json", action="store_true", help="with --run: what was recorded, on stderr's place the program's own output stays as it is")
    r.add_argument("--run", nargs=argparse.REMAINDER, metavar="COMMAND", help="the program and its arguments. It starts one time. Must come last")
    r.add_argument("--kept", action="store_true", help=argparse.SUPPRESS)       # for mcp.py: what was recorded as the last line of stdout, the program's own output to stderr
    compare.add_argument("--brief", action="store_true", help=argparse.SUPPRESS)
    for p in (history, compare):
        search_options(p)
    history.add_argument("--function", help="only what this function had a part in")
    history.add_argument("--runs", action="store_true", help="recorded runs instead of answers: which programs and versions there are")
    history.add_argument("--top", action="store_true", help="the functions that took most time in the recorded runs that fit")
    history.add_argument("--read", nargs="+", metavar="FILE", help="put other profilers' files in: pprof, perf script, collapsed stacks, speedscope, .cpuprofile, Callgrind. --program, --version and "
                         "--label say what they are of")
    history.add_argument("--each", type=float, metavar="MS", help="with --read: the time one sample stands for, for files that only count samples")
    history.add_argument("--give", metavar="FILE", help="write the recorded history to a file for another computer")
    history.add_argument("--take", nargs="+", metavar="FILE", help="merge files from other computers, in any order")
    for name, about in (("guard", "exit with 3 when this folder's version is slower than an earlier commit"), ("bisect", "find the commit that made a program slower")):
        p = sub.add_parser(name, help=about)
        if name == "guard":
            p.add_argument("--against", required=True, metavar="COMMIT", help="the version to hold it against, such as main or HEAD~1")
            p.add_argument("--limit", type=percent, default=0.03, metavar="PERCENT", help="how much slower is still allowed (3)")
            p.add_argument("--minutes", type=float, default=10, help="how long it may take at most, to the end of the pair of runs that is going on (10)")
            p.add_argument("--strict", action="store_true", help=f"exit with {UNSURE} when it can't tell; without it that passes")
        else:
            p.add_argument("--good", required=True, metavar="COMMIT", help="an earlier commit where it was fast")
            p.add_argument("--bad", default="HEAD", metavar="COMMIT", help="a later one where it is slow (HEAD)")
        p.add_argument("--build", metavar="COMMAND", help="run in each clean checkout first, such as --build 'make -j4'. No shell reads it")
        p.add_argument("--by", choices=("auto", "time", "instructions"), default="auto", help="what decides. auto: the time, or the count of instructions when the computer is too busy for times")
        p.add_argument("--json", action="store_true")
        p.add_argument("--brief", action="store_true", help=argparse.SUPPRESS)      # for mcp.py
        p.add_argument("--run", nargs=argparse.REMAINDER, required=True, metavar="COMMAND", help="the benchmark. It runs many times in each version, so not one that sends or charges. Must come last")


def how(args) -> dict:
    return {"program": args.program, "version": args.version, "since": args.since, "until": args.until, "labels": dict(args.label or [])}


# --- text ---

def ago(t) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def short(v) -> str:
    """A whole commit id is for programs; twelve letters of it are enough here, and --version takes them."""
    return v[:12] + v[40:] if re.match(r"[0-9a-f]{40}", v) else v


def percent_text(v) -> str:
    return f"{v:.2%}" if v < 0.01 else f"{v:.1%}"


def runs_data(store, args, function=None, limit=20) -> dict:
    """Versions of each program, and the runs, the newest first."""
    q = how(args)
    pieces = store.pieces(function=function, limit=5000, **q)
    groups = {}
    for p in pieces:
        g = groups.setdefault((p["program"], p["version"], json.dumps(p["labels"], sort_keys=True)), {"program": p["program"], "version": p["version"], "labels": p["labels"], "runs": set(), "first": p["start"], "last": p["start"],
                                                                                          "seconds": [], "instructions": []})
        g["runs"].add((p["owner"], p["run"]))
        g["last"] = max(g["last"], p["start"])
        for k, by in (("seconds", "time"), ("instructions", "instructions")):
            v = changed.value(p, by) if p["facts"].get("complete") else None
            if v:
                g[k].append(v)
    out = []
    for g in sorted(groups.values(), key=lambda g: -g["last"])[:limit]:
        mid = {k: sorted(g[k])[len(g[k]) // 2] if g[k] else None for k in ("seconds", "instructions")}
        out.append({**g, "runs": len(g["runs"]), **mid})
    return {"versions": out, "more": max(0, len(groups) - limit), "size": store.size(), "limit": store.limit}


def history(args, bold) -> int | None:
    """The parts of `history` that aren't about saved answers; None leaves it to cli.py."""
    if not (args.runs or args.top or args.give or args.take or args.read):
        return None
    with S.Store() as store:
        if args.take:
            total = Counter()
            for f in args.take:
                total.update(store.take(f))
            print(json.dumps(total) if args.json else f"Merged: {total['new']} new computers, {total['newer']} with newer runs, {total['known']} already here.")
            return 0
        if args.read:
            new, old = foreign.put(store, args.read, args.program, args.version or "", dict(args.label or []), args.each)
            store.thin()
            print(json.dumps({"new": new, "known": old}) if args.json else f"{new} profiles put in, {old} were here already. See them: {cli.PROG} history --runs")
            return 0
        if args.give:
            store.give(args.give)
            print(f"Written to {args.give}. It holds file names, commands and labels of what you recorded. On the other computer: {cli.PROG} history --take {shlex.quote(Path(args.give).name)}")
            return 0
        if args.top:
            rows = store.functions(function=args.function, **how(args))
            whole = sum(r["own"] for r in rows) if not args.function else sum(u + s for u, s, _ in store.tree(**how(args)).values())
            rows = [{**r, "own": r["own"] / 1e9, "all": r["all"] / 1e9, "share": r["all"] / whole if whole else 0} for r in rows[:args.n]]
            if args.json:
                print(json.dumps({"unit": "s of processor time", "source": "sampled", "functions": rows}, indent=1))
            elif not rows:
                print("Nothing recorded fits. " + begin())
            else:
                print(bold("Processor time by function, sampled"))
                print("\n".join(cli.columns([["itself", "with calls", "", "function", "file"]] + [[changed.amount(r["own"], "s"), changed.amount(r["all"], "s"), f"{r['share']:.1%}", r["name"][:60], Path(r["file"]).name] for r in rows], right=(0, 1, 2))))
            return 0
        got = runs_data(store, args, args.function, args.n)
    if args.json:
        print(json.dumps(got, indent=1))
    elif not got["versions"]:
        print("Nothing recorded fits. " + begin())
    else:
        print("\n".join(cli.columns([["program", "version", "runs", "usual time", "last", "labels"]] + [[g["program"], short(g["version"]) or "-", str(g["runs"]), changed.amount(g["seconds"], "s") if g["seconds"] else "-", ago(g["last"]),
                                                                                       ", ".join(f"{k}={v}" for k, v in g["labels"].items())] for g in got["versions"]], right=(2, 3))))
        print(f"  {got['size'] / 2 ** 20:.1f} MB of at most {got['limit'] / 2 ** 20:.0f}." + (f" {got['more']} more: narrow it with --program or --since." if got["more"] else ""))
    return 0


def begin() -> str:
    return f"Record a program with: {cli.PROG} record --run COMMAND"


# --- comparing what was recorded ---

def side(store, said, args) -> tuple:
    """(pieces, what to call them) for A or B: a version, two times with .. between, or runs by their ids."""
    q = {k: v for k, v in how(args).items() if k in ("program", "labels")}
    if getattr(args, "exact", False):               # the page names a program whole
        q["exact"] = True
    if ".." in said:
        a, b = said.split("..", 1)
        try:
            q.update(since=moment(a) if a else None, until=moment(b) if b else None)
        except argparse.ArgumentTypeError as err:
            raise cli.Refused(str(err)) from None
        rows = store.pieces(version=args.version, **q)
        name = f"from {ago(q['since']) if a else 'the beginning'} to {ago(q['until']) if b else 'now'}"
    else:
        words = said.split(",")
        rows = [p for p in store.pieces(**q) if p["run"] in words]
        if not rows:
            rows = store.pieces(version=said, **q)
            versions = {p["version"] for p in rows}
            if len(versions) > 1 and said not in versions:
                raise cli.Refused(f"{said} fits {len(versions)} versions: {', '.join(sorted(versions)[:5])}. Give more of it.")
            rows = [p for p in rows if p["version"] == said] if said in versions else rows
        name = said
    if not rows:
        raise cli.Refused(f"Nothing recorded fits {said}. {cli.PROG} history --runs lists what there is.")
    programs = {p["program"] for p in rows}
    if len(programs) > 1:
        raise cli.Refused(f"{said} holds runs of {len(programs)} programs: {', '.join(sorted(programs)[:6])}. Choose one with --program.")
    for p, lines in zip(rows, store.lines(rows)):
        p["lines"] = lines
    return rows, name


def recorded_change(store, args) -> tuple:
    """(what changed, commits, the flame of the difference)"""
    if len(args.ids) != 2:
        raise cli.Refused(f"Name two versions, two times (2026-12-01..2026-12-08) or two lists of runs: {cli.PROG} compare --program NAME A B. {cli.PROG} history --runs lists them.")
    (a, x), (b, y) = (side(store, s, args) for s in args.ids)
    if a[0]["program"] != b[0]["program"]:
        raise cli.Refused(f"These are different programs: {a[0]['program']} and {b[0]['program']}.")
    same = {(p["owner"], p["run"], p["slot"]) for p in a} & {(p["owner"], p["run"], p["slot"]) for p in b}
    if same:
        raise cli.Refused(f"{len(same)} runs are in both. Choose two sets that don't overlap.")
    d = changed.compare(a, b)
    commands = [{json.dumps(p["facts"].get("command")) for p in side_} for side_ in (a, b)]
    if commands[0] != commands[1]:
        d["notes"].append("The runs weren't all started with the same command, so the work may differ.")
    if len({p["owner"] for p in [*a, *b]}) > 1:
        d["notes"].append("The runs come from more than one computer. A difference between those is in here too.")
    return d, changed.commits(d, a, b), (x, y), b[0]["program"]


def paths_change(store, args, sides) -> dict | None:
    """The difference as one flame, in the form of perf/flame.py's difference(), for the view that draws those. None when it is about single runs: paths are kept by time, not by run."""
    trees, runs, done = [], [], True
    for said, rows in zip(args.ids, sides):
        q = {"program": rows[0]["program"], "exact": True, "labels": dict(args.label or [])}
        if ".." in said:
            a, b = said.split("..", 1)
            q.update(version=args.version, since=moment(a) if a else None, until=moment(b) if b else None)
        elif rows[0]["run"] in said.split(","):
            return None
        else:
            q["version"] = rows[0]["version"]
        trees.append(store.tree(**q))
        runs.append(len({(p["owner"], p["run"]) for p in rows}))
        done = done and all(p["facts"].get("complete") for p in rows)
    if not all(trees):
        return None
    wholes = [sum(u + s for u, s, _ in t.values()) or 1 for t in trees]
    by = [1 / 1e9 / n for n in runs] if done else [100 / w for w in wholes]
    frames, stacks, values, rest = {}, [], [], [0.0, 0.0, 0.0]
    table = {}
    for i, t in enumerate(trees):
        for path, (u, s, k) in t.items():           # matched by function and file, not by line: a change moves lines
            r = table.setdefault(tuple((f[0], f[1]) for f in path), [path, 0.0, 0.0, 0.0])
            v = (u + s) * by[i]
            r[0] = path
            r[1 + i] += v
            r[3] += v * v / k if k else 0
    for path, a, b, e in sorted(table.values(), key=lambda r: -max(r[1], r[2])):
        if len(stacks) < PATHS:
            stacks.append([frames.setdefault(f, len(frames)) for f in path])
            values.append([len(stacks) - 1, a, b, 1.96 * e ** 0.5])
        else:
            rest = [rest[0] + a, rest[1] + b, rest[2] + e]
    if any(rest):
        stacks.append([frames.setdefault(("all smaller paths", "", 0, "part"), len(frames))])
        values.append([len(stacks) - 1, rest[0], rest[1], 1.96 * rest[2] ** 0.5])
    return {"format": 1, "id": "busy", "name": "Processor time per run" if done else "Share of the processor time", "unit": "s" if done else "%", "source": "sampled", "before": wholes[0] * by[0], "after": wholes[1] * by[1],
            "frames": [list(f) for f in frames], "stacks": stacks, "values": values}


def recorded_versions(ids) -> bool:
    """Whether both are versions in the history, named without --program."""
    if len(ids) != 2 or not (S.home() / "history.db").is_file():
        return False
    with S.Store() as store:
        return all(store.pieces(version=x, limit=1) for x in ids)


def compare(args, bold) -> int | None:
    """`compare` between recorded runs; None leaves it to cli.py."""
    if len(args.ids) == 2 and all(Path(x).is_file() for x in args.ids):
        d = changed.compare(*([foreign.piece(foreign.read(x))] for x in args.ids))
        print(json.dumps(changed.brief(d)) if args.brief else json.dumps(d, indent=1) if args.json else changed.text(d, None, "the later one", bold, cli.wrap, cli.columns))
        return 0
    if not (args.brief or args.program or args.version or args.label or any(".." in x for x in args.ids) or recorded_versions(args.ids)):
        return None
    if args.since or args.until:
        raise cli.Refused("For times, give both ranges as A and B, such as 14d..7d 7d..")
    with S.Store() as store:
        d, why, names, program = recorded_change(store, args)
    if args.brief:
        print(json.dumps({"program": program, "before": names[0], "after": names[1], **changed.brief(d), "commits": why}))
    elif args.json:
        print(json.dumps({"program": program, "before": names[0], "after": names[1], **d, "commits": why}, indent=1))
    else:
        print(changed.text(d, why, program, bold, cli.wrap, cli.columns))
    return 0


# --- running ---

def main(args, bold) -> int:
    try:
        return {"record": record, "guard": guard, "bisect": bisect}[args.verb](args, bold)
    except (S.Refused, recorder.whole.Failed) as err:
        raise cli.Refused(str(err)) from err


def say(s):
    print(s, file=sys.stderr, flush=True)


def record(args, bold) -> int:
    if args.stop is not None:
        if args.run:
            raise cli.Refused("Give either --stop or --run.")
        rows = recorder.stop(args.stop or None)
        print("\n".join(f"Stopped recording {r['program']} ({r['id']}). The program goes on." for r in rows) or "No recording is going on.")
        return 0
    if not args.run:
        raise cli.Refused(f"Give the program last: {cli.PROG} record --run ./server --port 8000")
    if args.kept:
        with cli.quiet():
            code, got = recorder.record(args.run, args.version, dict(args.label or []), say=say)
        print(json.dumps(small(got, code)))
        return code
    code, got = recorder.record(args.run, args.version, dict(args.label or []), say=say)
    if args.json:
        say(json.dumps(got))
        return code
    if not got["seen"]:
        say(f"Only its totals were kept. macOS doesn't let the recorder into {got['program']}: Apple's own programs and hardened ones refuse it. Name another copy, such as one from Homebrew."
            if got["wall"] > 1e9 else "It ended before the recorder's first look, so only its totals were kept.")
    else:
        c = got["cost"]
        say(f"Recorded {got['program']}{' ' + got['version'] if got['version'] else ''} for {changed.amount(got['wall'] / 1e9, 's')} as {got['id']}."
            + (f" The recorder used {percent_text(c['time'])} of the program's processor time" + (f" and {percent_text(c['instructions'])} of its instructions" if "instructions" in c else "") + ", measured." if "time" in c else "")
            + (f" The program hardly worked: of one core's time the recorder used {percent_text(c['core'])}." if c.get("time", 0) > 0.01 > c.get("core", 1) else ""))
        say(f"See it: {cli.PROG} history --top --program {shlex.quote(got['program'])}")
    return code


def small(got, code) -> dict:
    """What was recorded, for an agent."""
    w = got["whole"]
    out = {"id": got["id"], "program": got["program"], "version": got["version"], "exit": code, "seconds": got["wall"] / 1e9, "processor_seconds": (w.get("user", 0) + w.get("system", 0)) / 1e9, "instructions": w.get("instructions"),
           "source": "measured", "recorders_share": got["cost"], "stopped": got["stopped"]}
    if not got["seen"]:
        out["note"] = "Only totals were kept: the program ended before the first look, or macOS doesn't let the recorder into it."
    return {k: changed.few(v) for k, v in out.items()}


def words(s) -> list | None:
    if not s:
        return None
    try:
        return shlex.split(s)
    except ValueError as err:
        raise cli.Refused(f"--build can't be read: {err}.") from None


def guard(args, bold) -> int:
    if not args.run:
        raise cli.Refused("Give the benchmark last, after --run.")
    got = bench.guard(args.run, args.against, limit=args.limit, build=words(args.build), by=args.by, minutes=args.minutes, say=say)
    if args.brief:
        print(json.dumps({**got, "change": changed.brief(got["change"])}))
    elif args.json:
        print(json.dumps(got, indent=1))
    else:
        print(bold({"slower": "Slower. ", "ok": "OK. ", bench.stats.UNSURE: ""}[got["verdict"]]) + "\n".join(cli.wrap(got["reason"])))
        print(changed.text(got["change"], got["commits"], "It", bold, cli.wrap, cli.columns).split("\n\n", 1)[-1])
    return SLOWER if got["verdict"] == "slower" else UNSURE if got["verdict"] != "ok" and args.strict else 0


def bisect(args, bold) -> int:
    if not args.run:
        raise cli.Refused("Give the benchmark last, after --run.")
    got = bench.bisect(args.run, args.good, args.bad, build=words(args.build), by=args.by, say=say)
    if args.brief or args.json:
        print(json.dumps({"answer": bench.bisect_sentence(got), **got, "change": changed.brief(got["change"]) if got["change"] and args.brief else got["change"]}, indent=None if args.brief else 1))
        return 0
    print("\n".join(bold(x) for x in cli.wrap(bench.bisect_sentence(got))))
    print("\n".join(["", bold(f"Tried, by {got['measure']} against the good one")] + cli.columns([[t["commit"][:12], f"{t['ratio']:.3f} times" if t["ratio"] else "-", t["side"]] for t in got["tried"]], right=(1,))))
    if got["skipped"]:
        print("\n".join(["", bold("Left out")] + [x for t in got["skipped"] for x in cli.wrap(f"{t['commit'][:12]}: {t['why'][:300]}", "  ")]))
    if got["change"]:
        print("\n" + changed.text(got["change"], None, "It", bold, cli.wrap, cli.columns).split("\n\n", 1)[-1])
    return 0


def recordings() -> list:
    return [{k: r[k] for k in ("id", "pid", "program", "version", "command", "folder", "since")} for r in running.live()]
