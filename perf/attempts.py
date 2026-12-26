"""From an answer to a faster program: what to do next, how much is left, and a record of what was tried.

    python3 explorer.py next [ID]                       the bottlenecks of an answer in order, and the most each could save
    python3 explorer.py optimize FILE:FUNCTION --check 'COMMAND'          begin a goal: a baseline, and a check for right results
    python3 explorer.py optimize --on HARDWARE --same-output --repeat --run COMMAND...
    python3 explorer.py try 'what I changed'            after each change: built, checked, timed beside the best version so far, and kept
    python3 explorer.py attempts [GOAL]                 everything tried, how close to the hardware's limit it is, and whether to stop
    python3 explorer.py limit [GOAL] --part latency ...  state a part of the limit that you counted, where nothing here could
    python3 explorer.py finish [GOAL]                   the first version against the best one, timed side by side. Short of the limit it asks why

Nothing here edits your code. docs/OPTIMIZE.md is the guide, with an example. The rules a verdict follows are in `judge`.
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import errno
import fcntl
import hashlib
import json
import math
import os
import resource
import secrets
import shlex
import shutil
import signal
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import backends
import cli
import closeups
import energy
import flames
import reach
import gains
import record
from cli import Refused

VERBS = ("next", "optimize", "try", "attempts", "goals", "limit", "finish")
AGENT = False           # an agent asks through mcp.py: what is said then names its tools, not commands
AGENT = False           # an agent asks through mcp.py: what is said then names its tools, not commands
RUNS, RUNS_FUNCTION = 5, 3      # timings of each version; a function's own answer already holds many samples
REAL, REAL_ALONE = 0.02, 0.10   # the least gain that counts: timed beside the other version, and against a time from earlier
STUCK = 3                       # after so many right attempts in a row without a gain, another kind of change is due
COPY_BYTES, COPY_FILES = 200 << 20, 20_000      # a folder larger than this isn't copied
DIFF_BYTES = 200_000
OLD = 14 * 86400                # copies of a goal nobody touched for this long are removed; what was tried is kept
SKIP = {".git", ".hg", ".svn", "__pycache__", ".DS_Store"}
UNSURE = "The hardware's own answer says it isn't reliable this time, usually because the machine is busy. Try again with --again when it is calmer."
PEAK = "peak memory"
BETTER, WORSE = ("faster", "smaller"), ("slower", "larger")            # verdicts: of a goal about time, and of one about memory
EXACT = ("modelled", "simulated")               # the same code gives the same number


# --- what to do next, and how much is left ---

def by_energy(kept) -> dict:
    """The same answer with energy as its cost, or Refused with what is missing."""
    rec = energy.ranked(kept["record"])
    if rec:
        return {**kept, "record": rec}
    e = kept["record"].get("energy")
    raise Refused("This answer can't be ranked by energy. " + ("It has none in it: run it again." if not e else f"It would take {e['needs']}." if e.get("needs") else
                  " ".join(["Its energy is known only as a total.", *(e.get("notes") or [])])))


def plan(kept, tried=(), metric=None, by="time") -> dict:
    """What to do about a saved answer. The command, the agent tools and the page all show this, so they can't disagree:

    `metric`, the program's own cost; `next`, its bottlenecks in order (see steps); `aside`, time that no change to the program can save;
    `lines`, the costliest ones; `limits`, how near the least possible is; and `memory`, the peak and what holds it, or None when it isn't known.
    For a goal about peak memory (`metric` in bytes), `next` is the lines that hold it.
    When an experiment made lines of this same program faster (gains.py), its gains stand beside the shares and decide the order, because with several
    threads the time a line takes isn't the time it would save.
    """
    memory, tests = flames.memory(kept), gains.about(kept) if by == "time" else None
    if metric and metric["name"] == PEAK:
        return {"metric": metric, "next": flames.steps(kept, tried, metric), "aside": [], "lines": [], "limits": [], "memory": memory}
    if by == "energy":
        kept = by_energy(kept)
    f, idle = fixable(kept["record"], metric), (kept["record"].get("energy") or {}).get("idle") if by == "energy" else None
    if idle and idle["joules"]:
        f["aside"].append({"id": "idle", "share": idle["joules"] / kept["record"]["metric"]["value"], "cost": idle["joules"], "unit": "J",
                           "said": f"{energy.amount(idle['joules'])} is idle power: {idle['why']}. Only taking less time, or doing it on hardware with less of it, saves that."})
    return {"by": by, "metric": f["metric"], "next": by_experiment(steps(kept, tried, metric), tests), "aside": f["aside"], "lines": by_experiment(lines(kept, metric), tests), "limits": limits(kept["record"], f["metric"]), "memory": memory,
            "experiment": tests and {"id": tests["id"], "when": tests["when"], "answer": tests["result"]["answer"], "reliable": tests["result"]["reliable"]}}


def by_experiment(rows, tests) -> list[dict]:
    """Bottlenecks or lines with what an experiment found for them, sorted by it. A bottleneck takes the word on the line that holds most of it, when that
    is at least half of it. One made on a busy machine is shown and doesn't change the order."""
    for r in rows:
        spot = r if "line" in r else next((w for w in r["where"][:1] if w["share"] >= 0.5 * r["share"]), None)
        r["experiment"] = gains.tried(tests, spot["file"], spot["line"]) if spot else None

    def worth(r):
        x = r["experiment"]
        return max(0.0, x["value"]) if x and x["reliable"] else r["at_most"]["saves"]
    return sorted(rows, key=lambda r: -worth(r))


def fixable(rec, metric=None) -> dict:
    """A record's causes without what no change to the program can save, each a share of the program's own time.

    The profiler's own time goes out altogether, also from the cost when the cost was taken while it watched. Time in which the program was
    ready and other programs had the cores stays in the cost, because it was spent, but it is no bottleneck of this program. Both are in `aside`.
    `metric` is a cost to use in place of the record's; it must be one without the profiler.
    """
    m = rec["metric"]
    ours, others = (min(1.0, sum(p["share"] for c in rec["causes"] for p in c.get("parts") or [] if p["name"] == n)) for n in (record.OURS, record.NO_CORE))
    left = 1 - ours
    if metric is None and m["name"].endswith(record.WATCHED):
        metric = {**m, "name": m["name"][:-len(record.WATCHED)].rstrip() + ", without the profiler", "source": "sampled", **{k: m[k] * left for k in ("value", "low", "high")}}
    metric = metric or m
    own = crowded(rec)
    gone = (record.OURS,) if own else (record.OURS, record.NO_CORE)
    scale = 1 / left if left > 1e-6 else 0.0
    causes = []
    for c in rec["causes"]:
        parts = c.get("parts") or []
        out = [p for p in parts if p["name"] in gone]
        said = "; ".join(x for x in c["evidence"].split("; ") if not any(x.startswith(p["name"]) for p in out))
        share = max(0.0, c["share"] - sum(p["share"] for p in out)) * scale
        if share > 1e-6:
            causes.append({**c, "share": min(1.0, share), "evidence": said or "the rest of it", "parts": [{**p, "share": p["share"] * scale} for p in parts if p not in out], "cut": bool(out)})
    aside = []
    if ours > 0:
        aside.append({"id": "profiler", "share": ours, "cost": m["value"] * ours if m["name"].endswith(record.WATCHED) else None, "unit": m["unit"],
                      "said": f"This profiler's own work was {cli.part(ours)} of the run it watched. It isn't the program's, so it is in none of the numbers here."})
    if others > 0 and not own:
        aside.append({"id": "other_programs", "share": others * scale, "cost": metric["value"] * others * scale, "unit": metric["unit"],
                      "said": f"For {cli.part(others * scale)} of the time the program was ready to run and other programs had the cores. No change to it saves that: close them, or run it again when the machine is calm."})
    return {"metric": metric, "causes": causes, "unexplained": min(1.0, rec["unexplained"] * scale), "aside": aside, "scale": scale}


def crowded(rec) -> bool:
    """Whether the program itself wants more cores than there are, so that waiting for one is its own doing."""
    inside, cores = {u["parent"] for u in rec["units"]}, rec["target"].get("cores")
    want = sum((s["running"] + s["ready"]) if (s := u.get("states")) else u["busy"] for u in rec["units"] if u["id"] not in inside)
    return bool(cores) and want > cores


def steps(kept, tried=(), metric=None) -> list[dict]:
    """The bottlenecks of a saved answer, the one that could save most first, with unexplained time as a row of its own.

    `at_most` is arithmetic and no prediction: a cause with 40% of the time can't save more than 40%, and less when the backend says that less of
    it is on the path from start to end. A cause made of several parts has a ceiling for each, and advice about one part has that part's.
    `alone` is that arithmetic. A change can also make the rest quicker, as when a loop without its chain becomes vector: where a prediction says so,
    `at_most` goes as far as the prediction does, so the two never disagree. The order is by `alone`, which is what is known.
    `metric` is the cost to count from, when it was timed more often than the answer was.
    """
    rec, rows = kept["record"], []
    f = fixable(rec, metric)
    for c in [*f["causes"], {"id": "unexplained", "share": f["unexplained"], "source": None, "evidence": rec.get("rest") or f"No evidence says where this {'energy' if rec['metric']['name'] == 'energy' else 'time'} went."}]:
        if c["share"] <= 0:
            continue
        advice = [x for a in rec["advice"] if a["cause"] == c["id"] and (x := advised(a, c, rec, f))]
        known = [a["at_most"]["saves"] for a in advice if a["at_most"]]
        chain = max((x["at_most"]["saves"] for a in rec["advice"] if a["cause"] == c["id"] and a.get("chain") and (x := advised(a, c, rec, f))), default=0)
        most = chain or min(c["share"], max(known)) if known and not c.get("parts") else c["share"]         # without parts, less than the share means that the rest overlaps other work
        where = places(kept, c)
        reach = max([most, *(1 - a["predicted"]["low"] for a in advice if a["predicted"])])
        rows.append({"id": c["id"], "name": c.get("detail"), "share": c["share"], "source": c["source"], "evidence": c["evidence"], "where": where,
                     "unit": None if c.get("cut") else unit_of(rec["units"], c["id"]),
                     "parts": [{"name": p["name"], "source": p["source"], "at_most": at_most(p["share"], f["metric"])} for p in c.get("parts") or [] if p["share"] >= 0.01],
                     "advice": advice, "alone": most, "at_most": at_most(reach if reach > most + 0.005 else most, f["metric"]), "closer": closeups.closer(kept, c["id"], where) if most >= 0.05 else [],
                     "tried": [{"n": a["n"], "note": a["note"], "verdict": a["verdict"]} for a in tried if a["cause"] == c["id"]]})
    return sorted(rows, key=lambda r: (r["id"] == "unexplained" and bool(rec.get("rest")), -r["alone"]))          # time known to be useful work comes last


def advised(a, cause, rec, f) -> dict | None:
    """One piece of advice with the part it is about and that part's ceiling, or None when it is about time that isn't the program's."""
    p, most = a["predicted"], a.get("at_most")
    whole = next(c for c in rec["causes"] if c["id"] == cause["id"])
    if most is None and p and p["high"] == 1:            # some backends write the ceiling as a prediction that ends in no gain at all
        most = 1 - p["low"]
    about = next((x for x in whole.get("parts") or [] if most is not None and abs(x["share"] - most) < 0.0006), None)
    if about and about["name"] not in [x["name"] for x in cause["parts"]]:
        return None
    if about or a.get("at_most") is not None:
        saves = (about["share"] if about else most) * f["scale"]
        saves = min(1.0, saves) if a.get("chain") else min(cause["share"], saves)               # a share of all units' time is no ceiling for what one of them holds up
        return {"try": a["try"], "why": "All the time it takes, if nothing took its place: arithmetic, not a prediction.", "predicted": None, "about": about and about["name"], "at_most": at_most(saves, f["metric"])}
    return {"try": a["try"], "why": a["why"], "predicted": p, "about": None, "at_most": None}


def at_most(share, metric) -> dict:
    """What is left if all of a share went: the most it can save, not what it will."""
    return {"saves": share, "cost": metric["value"] * (1 - share), "unit": metric["unit"], "times": 1 / (1 - share) if share < 0.9995 else None}


def lines(kept, metric=None, most=3) -> list[dict]:
    """The costliest lines with all their causes together. A better line can remove several causes at once, so it can save more than any one of them."""
    rec, out = kept["record"], []
    f = fixable(rec, metric)
    room = {c["id"]: c["share"] for c in f["causes"]}
    cut = {c["id"] for c in rec["causes"]} - {c["id"] for c in f["causes"] if not c["cut"]}
    for l in rec["lines"]:
        mine = {c["id"]: l["share"] * c["share"] * f["scale"] for c in l["causes"]}
        for i in cut & set(mine):          # part of this cause isn't the program's: take off what is known to be here, and keep no more than there is of the rest
            here = sum(p["share"] for c in rec["causes"] if c["id"] == i for p in c.get("parts") or [] if p["name"] in (record.OURS, record.NO_CORE) and [p["file"], p["line"]] == [l["file"], l["line"]]
                       and p["name"] not in [x["name"] for k in f["causes"] if k["id"] == i for x in k["parts"]])
            mine[i] = min(max(0.0, mine[i] - here * f["scale"]), room.get(i, 0.0))
        share = min(1.0, sum(mine.values()) + max(0.0, l["share"] * f["scale"] - sum(l["share"] * c["share"] * f["scale"] for c in l["causes"])))
        if share > 1e-6:
            out.append({"file": l["file"], "line": l["line"], "text": cli.source_line(kept, l) or None, "share": share, "source": l["source"], "causes": sorted((i for i in mine if mine[i] > 0), key=lambda i: -mine[i]),
                        "at_most": at_most(share, f["metric"])})
    return sorted(out, key=lambda l: -l["share"])[:most]


def places(kept, cause, most=3) -> list[dict]:
    """The lines a cause comes from: its own parts, or else the costly lines that hold it, or else the calls that wait for it."""
    rec, i = kept["record"], cause["id"]
    got = [(p["share"], p) for p in cause.get("parts") or [] if p.get("file") and p.get("line")]
    if not got:
        got = [(l["share"] * c["share"], l) for l in rec["lines"] for c in l["causes"] if c["id"] == i and l["file"] and l["line"]]
    if not got:
        got = [(o["blocking"], o) for o in rec.get("operations") or [] if o["cause"] == i and o["blocking"] and o["file"] and o["line"]]
    each = {}
    for s, p in got:
        at = each.setdefault((p["file"], p["line"]), {"file": p["file"], "line": p["line"], "text": cli.source_line(kept, p) or None, "share": 0.0, "source": p["source"]})
        at["share"] = min(1.0, at["share"] + s)
    return [p for p in sorted(each.values(), key=lambda p: -p["share"])[:most] if p["share"] > 0]


def unit_of(units, cause) -> str | None:
    """The unit that lost most to a cause, among those with nothing inside them. None when there is only one, or when none stands out."""
    inside = {u["parent"] for u in units}
    ends = [u for u in units if u["id"] not in inside]
    lost = sorted(((u["share"] * c["share"], u["id"]) for u in ends for c in u["causes"] if c["id"] == cause), reverse=True) + [(0, "")]
    return lost[0][1] if len(ends) > 1 and len(lost) > 1 and lost[0][0] > 1.1 * lost[1][0] else None


def limits(rec, metric=None) -> list[dict]:
    """The least each limit of the hardware allows, where the backend gave one, and how far the run is from it. Empty means it isn't known."""
    m, out = metric or rec["metric"], []

    def add(of, value, unit, reason, source, gap, why):
        out.append({"of": of, "value": value, "unit": unit, "reason": reason, "source": source, "gap": gap, "why": why})
    l = rec["limit"]
    if l:
        same = l["unit"] == m["unit"] and l["value"] > 0
        add("the whole run", l["value"], l["unit"], l["reason"], l["source"], m["value"] / l["value"] if same else None, None if same else "It is counted in another unit than the cost.")
    parts = [(s["share"], s) for s in rec.get("stages") or [] if s["limit"]]
    for _, s in sorted(parts, key=lambda x: -x[0])[:5]:
        add(f"stage {s['name']}", s["limit"]["value"], s["limit"]["unit"], s["limit"]["reason"], s["limit"]["source"], None, "A stage's own time isn't in the record, only its share.")
    links = [(v["bytes"] / v["limit"], v) for v in rec["moves"] if v["limit"] and v["bytes"]]
    for t, v in sorted(links, key=lambda x: -x[0])[:3]:
        add(f"moving data from {v['from']} to {v['to']}", t, "s", f"{cli.num(v['bytes'])} bytes at the link's most, {cli.num(v['limit'])} bytes a second", v["source"], None,
            "It holds only while this much has to move.")
    return out


# --- goals on disk ---

def home() -> Path:
    return cli.folder().parent / "goals"


def write(goal):
    """Replace the goal's file in one step, so a reader never sees half of it."""
    f = home() / goal["id"] / "goal.json"
    tmp = f.with_name(f".goal.{os.getpid()}")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as out:
        json.dump(goal, out)
    os.replace(tmp, f)


def load(folder) -> dict | None:
    try:
        g = json.loads((folder / "goal.json").read_text(encoding="utf-8"))
        return g if g["format"] == 1 and g["id"] == folder.name and isinstance(g["attempts"], list) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def goals() -> list[dict]:
    """Every goal, the newest first."""
    return sorted((g for g in map(load, home().glob("*/")) if g), key=lambda g: -g["when"])


def find(name=None) -> dict:
    """A goal by its id or a part of it. Without one: the only open goal, or else the newest one."""
    if not name:
        every = goals()
        live = [g for g in every if g["status"] == "open"]
        if len(live) > 1:
            raise Refused(f"Several goals are open. Name one: {', '.join(g['id'] + ' (' + title(g) + ')' for g in live[:8])}.")
        if not every:
            raise Refused("There is no goal yet. Begin one with the tool start_goal." if AGENT else f"There is no goal yet. Begin one: `{cli.PROG} optimize FILE:FUNCTION --check 'COMMAND'`")
        return (live or every)[0]
    hits = [d for d in home().glob("*/") if name in d.name]
    got = load(hits[0]) if len(hits) == 1 else None
    if not got:
        raise Refused(f"{'More than one' if len(hits) > 1 else 'No'} goal matches {name!r}. {'The tool goal with list=true' if AGENT else f'`{cli.PROG} goals`'} lists them.")
    return got


def for_record(kept) -> list[dict]:
    """The goals that are about the same program as a saved answer, the newest first."""
    q = kept["request"]

    def same(s):
        return s["command"] == q["command"] and s["folder"] == q.get("folder") if q.get("command") else bool(s["file"]) and s["file"] == q.get("file") and s["function"] == q.get("function")
    return [view(g) for g in goals() if same(g["subject"])]


@contextlib.contextmanager
def alone(goal):
    """Work on a goal in its own folder. Two at once would time each other, and the second would be lost."""
    with open(home() / goal["id"] / "lock", "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused("Another attempt at this goal is running. Wait for it to end.") from None
        was = Path.cwd()
        if not Path(goal["subject"]["folder"]).is_dir():
            raise Refused(f"The goal's folder {goal['subject']['folder']} is gone.")
        os.chdir(goal["subject"]["folder"])
        try:
            yield
        finally:
            os.chdir(was)


def sweep():
    """Remove the copies of goals nobody touched for two weeks. What was tried stays."""
    for d in home().glob("*/"):
        with contextlib.suppress(OSError):
            if (d / "goal.json").stat().st_mtime < time.time() - OLD:
                for v in d.glob("v*"):
                    shutil.rmtree(v) if v.is_dir() else v.unlink()


# --- the code: what it is, and what changed ---

def git(*args) -> str | None:
    try:
        got = subprocess.run(["git", *args], capture_output=True, text=True, errors="replace", timeout=30, stdin=subprocess.DEVNULL)
        return got.stdout if got.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def skipped(at, name) -> bool:
    """What is never part of a program: version control, caches, and this tool's own folder."""
    return name in SKIP or os.path.realpath(os.path.join(at, name)) == os.path.realpath(home().parent)


def small(folder) -> bool:
    """Whether a folder can be copied. It stops looking as soon as the answer is no."""
    size = count = 0
    todo = [folder]
    while todo:
        try:
            at = todo.pop()
            with os.scandir(at) as it:
                for e in it:
                    if skipped(at, e.name):
                        continue
                    count += 1
                    if e.is_dir(follow_symlinks=False):
                        todo.append(e.path)
                    elif e.is_file(follow_symlinks=False):
                        size += e.stat(follow_symlinks=False).st_size
                    if size > COPY_BYTES or count > COPY_FILES:
                        return False
        except OSError:
            return False
    return True


def snapshot(goal, n):
    """Keep a copy of the folder as version n, to time against and to go back to."""
    d = home() / goal["id"]

    def skip(at, names):
        return [x for x in names if skipped(at, x) or not any(is_a(os.path.join(at, x)) for is_a in (os.path.islink, os.path.isfile, os.path.isdir))]      # no pipes or sockets
    if goal["copies"]:
        shutil.copytree(Path.cwd(), d / f"v{n}", symlinks=True, ignore=skip)
        (d / f"v{n}").chmod(0o700)


def files(goal) -> dict:
    """Each file that counts as the code and its digest. In a git folder, what git doesn't ignore; in one too large, only what changed since the commit."""
    named = [x for x in [goal["subject"]["file"], *(goal["subject"]["command"] or [])] if x and Path(x).is_file()]
    inside = [os.path.relpath(x) for x in named if not os.path.relpath(x).startswith("..")]
    if goal["copies"]:
        listed = git("ls-files", "-coz", "--exclude-standard")
        if listed is not None:
            names = [x for x in listed.split("\0") if x] + inside
        else:
            names = []
            for at, dirs, fs in os.walk("."):
                dirs[:] = [x for x in dirs if not skipped(at, x)]
                names += [os.path.relpath(os.path.join(at, x)) for x in fs if x not in SKIP]
        out = {}
    else:
        out = {"(commit)": (git("rev-parse", "HEAD") or "").strip()}
        names = [x for x in (git("diff", "--name-only", "--relative", "-z", "HEAD") or "").split("\0") + (git("ls-files", "-oz", "--exclude-standard") or "").split("\0") if x] + inside
    out.update({x: cli.sha(x) for x in sorted(set(names)) if os.path.isfile(x) and x not in goal["writes"] and not (goal["build"] and binary(x))})     # what a build makes isn't the code
    return out


def binary(path) -> bool:
    try:
        with open(path, "rb") as f:
            return b"\0" in f.read(8192)
    except OSError:
        return True


def differ(a, b) -> set:
    return {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}


def identity(manifest) -> str:
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()


def keep_files(goal, n, manifest):
    f = home() / goal["id"] / f"v{n}.json"
    f.write_text(json.dumps(manifest), encoding="utf-8")
    f.chmod(0o600)


def change(goal, now) -> dict:
    """What differs from the best version so far: the files, and the text of the change."""
    d, n = home() / goal["id"], goal["best"]
    try:
        old = json.loads((d / f"v{n}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    names = sorted(differ(old, now) - set(goal["writes"]))
    out, size = [], 0
    for x in names if goal["copies"] and (d / f"v{n}").is_dir() else []:
        a, b = d / f"v{n}" / x, Path(x)
        if any(p.is_file() and (p.stat().st_size > 1 << 20 or binary(p)) for p in (a, b)):
            out.append(f"{x}: not text, or too large to show\n")
            continue
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            got = subprocess.run(["diff", "-u", *(z for i, p in enumerate((a, b)) for z in ("-L", f"{'ab'[i]}/{x}")), *(str(p) if p.is_file() else os.devnull for p in (a, b))],
                                 capture_output=True, text=True, errors="replace", timeout=20)
            out.append(got.stdout)
        size += len(out[-1]) if out else 0
        if size > DIFF_BYTES:
            break
    said = "".join(out) if goal["copies"] else git("diff", "--relative", "HEAD") or ""
    return {"files": names, "diff": said[:DIFF_BYTES], "cut": len(said) > DIFF_BYTES}


# --- running and timing ---

def moved(goal, words, to) -> list[str]:
    """The same words for a copy of the folder: a path into the folder becomes a path into the copy."""
    here = goal["subject"]["folder"]
    return [str(to) + w[len(here):] if w == here or w.startswith(here + os.sep) else w for w in words]


def once(goal, argv, where, out, most=None) -> dict:
    """Run a command to its end and time it. Its output goes to `out`; it and all it started are stopped when it takes longer than `most` seconds."""
    env = dict(os.environ, PWD=str(where))
    if str(where) != goal["subject"]["folder"]:
        env.update({k: os.pathsep.join(moved(goal, v.split(os.pathsep), where)) for k, v in env.items() if goal["subject"]["folder"] in v})
    late = []
    with open(out, "wb") as o, open(f"{out}.err", "wb") as e:
        used = resource.getrusage(resource.RUSAGE_CHILDREN)
        begun = time.perf_counter()
        try:
            p = subprocess.Popen(argv, cwd=where, env=env, stdin=subprocess.DEVNULL, stdout=o, stderr=e, start_new_session=True)
        except OSError as err:
            return {"seconds": 0.0, "processor": 0.0, "joules": None, "code": 127, "late": False, "said": f"{argv[0]} could not be started: {err.strerror}"}

        def end():
            late.append(1)
            with contextlib.suppress(OSError):
                os.killpg(p.pid, signal.SIGKILL)
        clock = threading.Timer(most, end) if most else None
        if clock:
            clock.daemon = True
            clock.start()
        try:
            held, ran = flames.counts_of(p.pid) if goal["subject"].get("command") else (None, None)        # waits for its end, without a timeout: with one, Python looks only now and then
            took = time.perf_counter() - begun
            joules = finished(p.pid)
            code = p.wait()
            took = took if held else time.perf_counter() - begun
        except BaseException:
            end()
            p.wait()
            raise
        finally:
            if clock:
                clock.cancel()
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
    said = tail(f"{out}.err") or tail(out)
    return {"seconds": took, "processor": after.ru_utime + after.ru_stime - used.ru_utime - used.ru_stime, "memory": held, "joules": joules, "instructions": ran, "code": code, "late": bool(late), "said": said}


def finished(pid) -> float | None:
    """Wait for a child to end and read the energy macOS counted for it on the processor cores, before it is gone. None when that isn't kept, or when it
    started others that did more than a little of the work: their energy isn't added to it."""
    if sys.platform != "darwin":
        return None
    try:
        c = ctypes.CDLL(None, use_errno=True)
        about, got = (ctypes.c_char * 256)(), (ctypes.c_uint64 * 64)()
        while c.waitid(1, pid, about, 0x04 | 0x20):             # P_PID, WEXITED | WNOWAIT. os.waitid came to macOS only with Python 3.13
            if ctypes.get_errno() != errno.EINTR:
                return None
        if c.proc_pid_rusage(pid, 6, got):
            return None
    except (OSError, AttributeError):
        return None
    v = got[2:]                     # after a 16-byte id, in the order of struct rusage_info_v6 in sys/resource.h
    return v[40] * 1e-9 if v[40] and v[10] + v[11] <= 0.02 * (v[0] + v[1]) else None


def tail(path, most=600) -> str:
    with open(path, "rb") as f:
        f.seek(max(0, os.fstat(f.fileno()).st_size - most))
        return cli.text(f.read().decode("utf-8", "replace")).strip()


def spread(values) -> tuple[float, float, float]:
    """The middle one, and a range that holds the true middle at least 93 times in 100: from the least to the greatest for 5 runs, and narrower for more."""
    v, n = sorted(values), len(values)
    cut = 0
    while n >= 5 and cut + 1 < n / 2 and 1 - 2 * sum(math.comb(n, i) for i in range(cut + 2)) / 2 ** n >= 0.93:
        cut += 1
    return statistics.median(v), v[cut], v[n - 1 - cut]


def metric_of(runs, aim="time") -> dict | None:
    """The cost of some runs: their time, or the most memory each held. None when a run's memory isn't known."""
    if aim == "memory" and any(not r["memory"] for r in runs):
        return None
    mid, low, high = spread([r["memory" if aim == "memory" else "seconds"] for r in runs])
    return {"name": PEAK if aim == "memory" else "wall time", "unit": "B" if aim == "memory" else "s", "value": mid, "low": low, "high": high, "samples": len(runs), "source": "measured", **counted([r.get("instructions") for r in runs], "a run of the program's first process")}


def counted(values, of) -> dict:
    """The processor's own count of instructions, to stand in a metric beside the cost. Empty when a run has none."""
    if not values or None in values:
        return {}
    return {"instructions": {"value": statistics.median(values), "low": min(values), "high": max(values), "source": "measured", "of": of}}


def work(old, new) -> dict | None:
    """How the count of instructions changed between two metrics. It hardly moves between runs, so it shows on a busy machine too whether a change did anything. It is never a reason
    for a verdict: fewer instructions can take longer. `clear` is False when the two ranges touch."""
    a, b = (m and m.get("instructions") for m in (old, new))
    if not a or not b or not a["value"] or a["of"] != b["of"]:
        return None
    return {"before": a["value"], "after": b["value"], "ratio": b["value"] / a["value"], "clear": b["low"] > a["high"] or b["high"] < a["low"], "of": b["of"], "source": "measured"}


def joules_metric(runs) -> dict | None:
    if not runs or None in [r["joules"] for r in runs]:
        return None
    mid, low, high = spread([r["joules"] for r in runs])
    return {"name": "energy", "unit": "J", "value": mid, "low": low, "high": high, "samples": len(runs), "source": "estimate"}


def joined(metrics) -> dict:
    """One metric from several answers for the same code: the middle one, and everything from the lowest low to the highest high."""
    return {**metrics[-1], "value": statistics.median(m["value"] for m in metrics), "low": min(m["low"] for m in metrics), "high": max(m["high"] for m in metrics),
            "samples": sum(m["samples"] for m in metrics), **(counted([m["instructions"]["value"] for m in metrics], metrics[-1]["instructions"]["of"]) if all(m.get("instructions") for m in metrics) else {})}


def judge(old, new, beside) -> tuple[str, str, dict | None]:
    """(verdict, why, ratio). Faster or slower only when the two ranges don't touch and the middles differ by enough; anything else is unclear."""
    if [old["name"], old["unit"], old["source"]] != [new["name"], new["unit"], new["source"]]:
        return "unclear", "The two were counted in different ways.", None
    r = {"value": new["value"] / old["value"] if old["value"] else None, "low": new["low"] / old["high"] if old["high"] else None, "high": new["high"] / old["low"] if old["low"] else None}
    if None in r.values():
        return "unclear", "The cost is too small to compare.", None
    if new["unit"] == "instructions":
        return "unclear", "The cost is a count of instructions, and fewer of them can still take longer.", r
    if new["source"] not in EXACT and min(old["samples"], new["samples"]) < 3:
        return "unclear", "It ran too few times to know the noise, so no difference can be claimed.", r
    if new["low"] <= old["high"] and old["low"] <= new["high"]:
        return "unclear", "The difference is inside the noise.", r
    least = REAL if beside else REAL_ALONE
    if abs(1 - r["value"]) < least:
        return "unclear", f"The difference is under {least:.0%}, too small to trust" + ("." if beside else " when the other version was timed earlier."), r
    return (BETTER if r["value"] < 1 else WORSE)[new["name"] == PEAK], ("Timed beside the other version." if beside else "Timed against the other version's earlier time."), r


def spent(goal, old, new, beside, ratio, level=None) -> dict:
    """What a change did to the energy, judged as the time is: {metric, against, ratio, verdict, why, warning}. `level` is what was counted for the new and the
    old version when both ran at one clock: the verdict is then from that, not from what was worked out from it."""
    out = {"metric": new, "against": old, "ratio": None, "verdict": "unknown", "why": "The energy of one of the two isn't known.", "warning": None}
    if old and new:
        verdict, out["why"], out["ratio"] = judge(*(level[::-1] if level else (old, new)), beside)
        out["verdict"] = {"faster": "less", "slower": "more"}.get(verdict, verdict)
        if not beside and "GHz" not in new["name"] and out["verdict"] in ("less", "more") and abs(1 - out["ratio"]["value"]) < energy.CLOCK:
            out.update(verdict="unclear", why=f"The difference is under {energy.CLOCK:.0%}. The other version was run earlier, and another clock alone can change the energy that much." + (f" To take both to one clock it needs {new['needs']}." if new.get("needs") else ""))
        out["warning"] = energy.warning(ratio and ratio["value"], out)
    return out


def decide(goal, a):
    """The verdict of an attempt or a final timing: by its time, or by its energy when the goal is about energy."""
    if goal.get("by") == "energy":
        a["verdict"], a["why"] = "unclear" if a["energy"]["verdict"] == "unknown" else a["energy"]["verdict"], a["energy"]["why"]


def say(text):
    print(text, file=sys.stderr, flush=True)


def row_of(goal):
    with cli.quiet():
        row = cli.choose_for_program(goal["on"]) if goal["subject"]["command"] else cli.choose(goal["subject"]["file"], goal["on"])
    if row["cost"]:
        raise Refused(f"{row['title']} costs money: {row['cost']}. A goal runs a program many times and is never allowed to spend. Nothing was run.")
    if goal["once"] and not row["once"]:
        raise Refused(f"{row['title']} doesn't promise to start a program only once. Nothing was run.")
    return row


def explain(goal, row, path=None, keep=True) -> dict:
    """An answer from the hardware for this folder's code, or for a copy of the function's file."""
    s = goal["subject"]
    with cli.quiet():
        if s["command"]:
            found = shutil.which(s["command"][0])
            if not found:
                raise Refused(f"There is no program {s['command'][0]} here.")
            return cli.explain(row, found, None, goal["target"], goal["threads"], None, False, s["command"], goal["once"], keep=keep)
        return cli.explain(row, path or s["file"], s["function"], goal["target"], goal["threads"], goal["inputs"], keep=keep, flags=goal.get("flags"))


class Failed(Exception):
    """The program under test didn't do what it should. The text says what."""


class Timing:
    """This folder's version and, when there is a copy to run, the best one before it, taken in turns so that a busy moment hits both."""

    def __init__(self, goal, row, ref=None):
        self.goal, self.row, self.ref = goal, row, ref
        self.dir = home() / goal["id"]
        self.new, self.old, self.kept, self.notes, self.processor, self.wrong, self.unsure, self.other = None, None, None, [], None, None, False, []
        self.joules, self.joules_old, self.level = None, None, None

    def program(self):
        """Time the command. Each version runs once more at first, untimed: a new program's first start is slower."""
        g, cmd = self.goal, self.goal["subject"]["command"]
        base = g.get("baseline")
        most = max(60.0, 10 * base["metric"]["value"]) if base else None
        got = {"new": [], "old": []}

        def go(which, n):
            to = Path.cwd() if which == "new" else self.ref
            out = self.dir / f"{which}.out"
            r = once(g, cmd if which == "new" else moved(g, cmd, to), to, out, most)
            if r["late"] or r["code"]:
                raise (Failed if which == "new" else Refused)(f"It didn't end within {most:.0f} seconds." if r["late"] else f"It ended with code {r['code']}: {r['said'] or 'it said nothing'}")
            if n:
                got[which].append(r)
            if which == "new" and not self.wrong:
                self.wrong = output_problem(g, out)
        go("new", 0)
        if self.ref:
            try:
                go("old", 0)
            except Refused as err:
                self.notes.append(f"The copy of the other version can't be run, so the two weren't timed side by side. {err}")
                self.ref = None
        for i in range(1, g["runs"] + 1):
            say(f"Timing {i} of {g['runs']}")
            for which in ("new", "old") if i % 2 else ("old", "new"):
                if which == "new" or self.ref:
                    go(which, i)
        self.new = metric_of(got["new"], g.get("aim"))
        if not self.new:
            raise Failed("The most memory it held isn't known here, so a goal can't be about it.")
        both = [got["new"], got["old"]] if self.ref else [got["new"]]
        self.other = [metric_of(x, "time" if g.get("aim") == "memory" else "memory") for x in both]
        self.joules, self.joules_old = joules_metric(got["new"]), joules_metric(got["old"])
        self.processor = {"after": statistics.median(r["processor"] for r in got["new"])}
        if self.ref:
            self.old, self.processor["before"] = metric_of(got["old"], g.get("aim")), statistics.median(r["processor"] for r in got["old"])
        if self.new["unit"] == "s" and self.new["value"] < 0.03:
            self.notes.append("The program takes under 30 ms, so much of the time is starting it. Give it more work for a clearer answer.")

    def function(self):
        """Explain both versions in turns. A turn in which an answer calls itself unreliable is run again, a few times at most."""
        g, file = self.goal, Path(self.goal["subject"]["file"])
        copy = self.ref / os.path.relpath(file) if self.ref else None
        good, bad, power = [], [], []
        for i in range(2 * g["runs"]):
            say(f"Explaining, {len(good) + 1} of up to {g['runs']}")
            try:
                k = explain(g, self.row, keep=not self.kept)
            except Refused as err:
                raise Failed(str(err)) from err
            sure = k["record"]["target"].get("reliable") is not False
            self.kept = self.kept or k
            new, old = k["record"]["metric"], None
            used, used_old = k["record"].get("energy"), None
            if copy:
                try:
                    k = explain(g, self.row, copy, keep=False)
                    old, used_old = k["record"]["metric"], k["record"].get("energy")
                    sure = sure and k["record"]["target"].get("reliable") is not False
                except Refused as err:
                    self.notes.append(f"The copy of the other version can't be run, so the two weren't timed side by side. {err}")
                    copy, good, bad = None, [(n, None) for n, _ in good], [(n, None) for n, _ in bad]
            (good if sure else bad).append((new, old))
            power.append((sure, used, used_old))
            if len(good) == g["runs"] or good and new["source"] in EXACT:
                break
        enough = len(good) >= min(2, g["runs"]) or good and good[0][0]["source"] in EXACT
        self.unsure = not enough
        if enough and bad:
            self.notes.append(f"{len(bad)} of {len(good) + len(bad)} turns called themselves unreliable and were left out.")
        used = good if enough else good + bad
        self.new, self.old = joined([n for n, _ in used]), joined([o for _, o in used]) if copy else None
        counts = [(n, o) for sure, n, o in power if sure or not enough]

        def cost(rows, steady):
            rows = [energy.metric(e, steady) for e in rows]
            return joined(rows) if all(rows) and len({m["name"] for m in rows}) == 1 else None
        self.joules = cost([n for n, _ in counts], True)
        self.joules_old = cost([o for _, o in counts], True) if copy else None
        if copy and all(energy.near(n, o) for n, o in counts):         # the same clock, so what was counted says more than the same taken to another one
            self.level = cost([n for n, _ in counts], False), cost([o for _, o in counts], False)

    def run(self):
        s = self.goal["subject"]
        if self.goal["once"]:
            try:
                self.kept = explain(self.goal, self.row)
            except Refused as err:
                raise Failed(str(err)) from err
            self.new = fixable(self.kept["record"])["metric"]
        elif s["command"]:
            self.program()
            try:
                self.kept = explain(self.goal, self.row)
            except Refused as err:
                self.notes.append(f"It was timed, but not explained: {err}")
        else:
            self.function()
        if self.kept and (self.goal["once"] or s["command"] and not self.row.get("own_energy")):       # another device's energy is in its answer, and the process's own would be only the processor's
            self.joules, self.joules_old = energy.metric(self.kept["record"].get("energy"), True), None
        busy = os.getloadavg()[0]
        if busy > (os.cpu_count() or 1):
            self.notes.append(f"The machine was busy (load {busy:.0f} on {os.cpu_count()} cores), which hides small gains.")
        return self

    def shares(self) -> list[dict]:
        """The program's own time by cause. The profiler's is left out, and other programs' has a name of its own, so neither can look like a gain."""
        if not self.kept:
            return []
        f = fixable(self.kept["record"])
        return [{"id": c["id"], "share": c["share"]} for c in [*f["causes"], *(a for a in f["aside"] if a["id"] == "other_programs"), {"id": "unexplained", "share": f["unexplained"]}]]


# --- right results ---

def output_problem(goal, out) -> str | None:
    """How a run's output differs from what it should be; None when it doesn't, or when a command checks instead."""
    if goal["check"]["kind"] == "command":
        return None
    want = home() / goal["id"] / "expected"
    if not want.exists():               # the first run of the first version
        shutil.copyfile(out, want)
        want.chmod(0o600)
        return None
    if cli.sha(want) == cli.sha(out):
        return None
    with open(want, "rb") as a, open(out, "rb") as b:
        for n, (x, y) in enumerate(zip(iter(lambda: a.readline(1 << 16), None), iter(lambda: b.readline(1 << 16), None)), 1):
            if x != y:
                short = [cli.text(z.decode("utf-8", "replace"))[:120] for z in (x, y)]
                return f"Line {n} of the output should be {short[0]!r} and is {short[1]!r}."
    return "The output differs."


def check_files(goal) -> dict:
    """The files a check is made of, so that a changed check is noticed. The program's own files are not among them."""
    own = {os.path.realpath(x) for x in [goal["subject"]["file"], *(goal["subject"]["command"] or [])] if x}
    names = goal["check"]["command"] or []
    return {x: cli.sha(x) for x in names if Path(x).is_file() and os.path.realpath(x) not in own and not shutil.which(x)}


def verify(goal, timing) -> dict:
    """{passed, said}. The command is run one time; an output was already compared while timing."""
    c = goal["check"]
    if c["kind"] != "command":
        return {"passed": not timing.wrong, "said": timing.wrong or "The output is as it should be."}
    r = once(goal, c["command"], Path.cwd(), home() / goal["id"] / "check.out", 1800)
    return {"passed": r["code"] == 0 and not r["late"],
            "said": "The check didn't end within 30 minutes." if r["late"] else f"The check ended with code {r['code']}" + (f": {r['said']}" if r["code"] and r["said"] else ".")}


def build(goal):
    if goal["build"]:
        say("Building")
        r = once(goal, goal["build"], Path.cwd(), home() / goal["id"] / "build.out", 3600)
        if r["code"] or r["late"]:
            raise Failed(f"It didn't build: {r['said'] or 'the build said nothing'}")


# --- the loop ---

def start(what=None, command=None, folder=None, on=None, target=None, threads=None, inputs=None, build_with=None, check=None, same_output=False, expect=None,
          runs=None, one=False, repeat=False, note="", flags=None, aim="time", by="time", until=None) -> dict:
    """Begin a goal: run the program as it is, check it, explain it, and keep a copy to time later versions against."""
    if bool(what) == bool(command):
        raise Refused(f"Name a function or a whole program: `{cli.PROG} optimize FILE:FUNCTION` or `{cli.PROG} optimize --run COMMAND`")
    if sum(map(bool, (check, same_output, expect))) != 1:
        raise Refused("Say how to tell that the results are right, one way: --check 'COMMAND' that must exit with 0, or for a program --same-output or --expect FILE. "
                      "A change that breaks the program is never a gain.")
    if what and not check:
        raise Refused("A function has no output to compare, so give --check 'COMMAND': a test that exits with 0 when its results are right.")
    file, function = cli.split(what) if what else (None, None)
    if aim == "memory" and by == "energy":
        raise Refused("A goal is about one thing: give --memory or --by energy, not both. The other is still kept for each attempt.")
    if aim == "memory" and (not command or one):
        raise Refused("A goal about memory needs a whole program that may run many times: --memory --repeat --run COMMAND.")
    if command and one == repeat:
        raise Refused("Say whether the program may run many times. --repeat: yes, it has no side effects that matter, and it is timed well. "
                      "--once: no, it sends, writes, deletes or charges; each attempt then starts it one time, and no gain can be told from noise.")
    if file and not function and not repeat:
        raise Refused("Give function: which one of the file to make faster. Or give safe_to_repeat=true if the whole file may be run as a program, many times." if AGENT else f"Name the function: `{cli.PROG} optimize {what}:FUNCTION` Without one the whole file may be run as a program, many times: say --repeat if that does no harm.")
    if command and flags:
        raise Refused("--flags goes with a source file. A program is built by --build, so its flags belong there.")
    if file and one:
        raise Refused("--once goes with --run and a command.")
    if one and not check:
        raise Refused("With --once the output isn't compared. Give --check 'COMMAND' that looks at what the program did.")
    root = Path(folder or (Path(file).resolve().parent if file else Path.cwd())).resolve()
    if not root.is_dir():
        raise Refused(f"There is no folder {root}.")
    file = str(Path(file).resolve()) if file else None
    if file and not file.startswith(str(root) + os.sep):
        raise Refused(f"{file} is not in the folder {root}.")
    if expect and not Path(expect).is_file():
        raise Refused(f"There is no file {expect} to compare the output with.")
    least = RUNS if command else 1
    if runs is not None and not least <= runs <= 100:
        raise Refused(f"--runs needs a number from {least} to 100.")
    if until is not None and not until > 0:
        raise Refused("--until needs a cost above 0, in the unit the cost is given in.")
    if until and by == "energy":
        raise Refused("--until is a time or an amount of memory, so it doesn't go with --by energy.")
    now = time.time()
    goal = {"format": 1, "id": time.strftime("%Y%m%d-%H%M%S-", time.localtime(now)) + secrets.token_hex(2), "when": now, "status": "open", "note": note,
            "subject": {"file": file, "function": function, "command": list(command) if command else None, "folder": str(root)}, "on": on, "target": target, "threads": threads,
            "inputs": dict(inputs or {}), "flags": flags, "aim": aim, "build": build_with, "runs": 1 if one else runs or (RUNS if command else RUNS_FUNCTION), "once": one, "by": by,
            "check": {"kind": "command" if check else "same_output" if same_output else "expected", "command": check, "file": str(Path(expect).resolve()) if expect else None},
            "copies": False, "writes": [], "baseline": None, "attempts": [], "best": 0, "final": None, "until": until, "stated": {}, "end": None}
    row = row_of(goal)
    goal["on"] = row["name"]
    home().mkdir(parents=True, exist_ok=True)
    sweep()
    d = home() / goal["id"]
    d.mkdir(mode=0o700)
    if expect:
        shutil.copyfile(expect, d / "expected")
        (d / "expected").chmod(0o600)
    try:
        with alone(goal):
            goal["copies"] = not one and small(root)
            goal["check"]["files"] = check_files(goal)
            before = files(goal)
            build(goal)
            snapshot(goal, 0)
            say("Running the first version" + ("." if one else f". A program runs about {2 * goal['runs'] + 4} times for this." if command else "."))
            t = Timing(goal, row, d / "v0" if goal["copies"] else None).run()
            if t.wrong:
                raise Refused(f"Two runs of the same code gave different output, so it can't be compared. {t.wrong} Give --check 'COMMAND' instead." if same_output else f"The first version is already wrong. {t.wrong}")
            seen = verify(goal, t)
            if not seen["passed"]:
                raise Refused(f"The first version doesn't pass the check, so it can't tell right from wrong. {seen['said']}")
            if not t.kept:
                raise Refused(" ".join(t.notes))
            if by == "energy" and not t.joules:
                raise Refused("The energy of this can't be told here, so it can't be the goal. " + energy.compare(t.kept["record"].get("energy"), None)["why"])
            after = files(goal)
            goal["writes"] = sorted(differ(before, after))       # by the build or the program, so not a change of yours
            if goal["copies"] and (not t.old or judge(t.old, t.new, True)[0] != "unclear"):
                goal["copies"] = False
                t.notes.append("The copy of the folder doesn't run as the folder does, so later versions are timed against earlier times instead of side by side. Only gains over 10% can count.")
                shutil.rmtree(d / "v0")
                after = files(goal)
            elif not goal["copies"] and not one:
                t.notes.append("The folder is too large to copy, so later versions are timed against earlier times instead of side by side. Only gains over 10% can count.")
            manifest = {k: v for k, v in after.items() if k not in goal["writes"]}
            goal["baseline"] = {"n": 0, "when": now, "metric": t.new, "energy": t.joules, "causes": t.shares(), "unexplained": t.kept["record"]["unexplained"], "record": t.kept["id"], "notes": t.notes,
                                "code": identity(manifest), "limit": reach.now(t.kept) if timed(goal) else None}
            keep_files(goal, 0, manifest)
            write(goal)
    except Failed as err:
        shutil.rmtree(d)
        raise Refused(f"The first version doesn't work, so there is nothing to improve on yet. {err}") from err
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    return goal


def version(goal, n):
    return goal["attempts"][n - 1] if n else goal["baseline"]


def attempt(goal, note, cause=None, again=False, kind=None) -> dict:
    """Build, run, check, time and explain the folder as it is now, and keep the result whatever it is."""
    if goal["status"] != "open":
        raise Refused(f"Goal {goal['id']} is finished. Begin a new one with {'the tool start_goal' if AGENT else f'`{cli.PROG} optimize`'}.")
    if not note.strip():
        raise Refused("Say in a few words what you changed. It is how the next one knows what was tried.")
    if cause and cause not in (*record.CAUSES, "unexplained"):
        raise Refused(f"There is no cause {cause}. Use one that `next` lists.")
    if kind and kind not in reach.KINDS:
        raise Refused(f"There is no kind of change {kind}. There are: {', '.join(reach.KINDS)}.")
    with alone(goal):
        goal = load(home() / goal["id"]) or goal        # another may have added to it meanwhile
        row, d, best = row_of(goal), home() / goal["id"], version(goal, goal["best"])
        now = files(goal)
        code = identity(now)
        same = next((v for v in [goal["baseline"], *goal["attempts"]][::-1] if v["code"] == code), None)
        if same and not again:
            what = f"attempt {same['n']} ({same['note']}), which was {VERDICT[same['verdict']]}" if same["n"] else "the first version"
            raise Refused(f"This is the same code as {what}. Nothing was run. Change something, or add --again if the change is outside {goal['subject']['folder']}.")
        a = {"n": len(goal["attempts"]) + 1, "when": time.time(), "note": note.strip(), "cause": cause, "kind": kind, "change": change(goal, now), "metric": None,
             "against": {"n": goal["best"], "metric": best["metric"], "side_by_side": False}, "ratio": None, "causes": [], "shares": [], "unexplained": None,
             "energy": None, "check": {"passed": None, "said": "Not run."}, "verdict": "wrong", "why": "", "record": None, "notes": [], "processor": None, "other": [], "code": code, "limit": None}
        ref = d / f"v{goal['best']}"
        t = Timing(goal, row, ref if goal["copies"] and ref.is_dir() else None)
        built = now
        try:
            build(goal)
            built = files(goal)
            goal["writes"] = sorted({*goal["writes"], *differ(now, built)})
            t.run()
            a["check"] = verify(goal, t)
            old = t.old or best["metric"]
            a.update(metric=t.new, against={"n": goal["best"], "metric": old, "side_by_side": bool(t.old)}, shares=t.shares(), processor=t.processor, other=t.other, record=t.kept["id"] if t.kept else None,
                     unexplained=t.kept["record"]["unexplained"] if t.kept else None)
            a["verdict"], a["why"], a["ratio"] = judge(old, t.new, bool(t.old))
            a["instructions"] = work(old, t.new)
            a["energy"] = spent(goal, t.joules_old or best_joules(best), t.joules, bool(t.joules_old), a["ratio"], t.level)
            if a["energy"]["warning"]:
                t.notes.insert(0, a["energy"]["warning"])
            decide(goal, a)
            if t.unsure:
                a.update(verdict="unclear", why=UNSURE)
            a["causes"] = shifts(best.get("shares") or best["causes"], old["value"], a["shares"], t.new["value"]) if t.new["name"] != PEAK else []       # they are shares of the time
            t.notes += traded(t.other)
            if t.old and not 0.5 <= t.old["value"] / best["metric"]["value"] <= 2:
                t.notes.append(f"The other version took {cli.num(t.old['value'])} {t.old['unit']} now and {cli.num(best['metric']['value'])} before: the machine is in another state, or the copy uses files from outside it.")
            if not a["check"]["passed"]:
                a.update(verdict="wrong", why=a["check"]["said"])
            elif check_files(goal) != goal["check"]["files"]:
                a.update(verdict="unclear", why="The check itself was changed since the goal began, so it can't vouch for this. Put it back, or begin a new goal.")
            if a["verdict"] != "wrong" and t.kept and timed(goal):
                a["limit"] = reach.now(t.kept)
        except Failed as err:
            a["why"] = str(err)
        a["notes"] = t.notes
        moved_on = differ(built, files(goal)) - set(goal["writes"])
        if moved_on & {*a["change"]["files"], *(os.path.relpath(x) for x in [goal["subject"]["file"], *(goal["subject"]["command"] or [])] if x)}:
            raise Refused("The code changed while it was being run, so this wasn't kept. Leave the files alone until the answer is there, and try again.")
        if moved_on:
            t.notes.append(f"Changed while it ran: {', '.join(sorted(moved_on)[:5])}. If that was you and not the program, run it again.")
        if a["verdict"] in GAIN:
            snapshot(goal, a["n"])
            keep_files(goal, a["n"], now)
            for v in (d.glob(f"v{goal['best']}*") if goal["best"] else ()):
                shutil.rmtree(v) if v.is_dir() else v.unlink()
            goal["best"] = a["n"]
        goal["attempts"].append(a)
        write(goal)
    return goal


def traded(other) -> list[str]:
    """What a change did to the thing the goal isn't about: memory for a goal about time, and time for one about memory. `other` is (after, before)."""
    if len(other) < 2 or None in other:
        return []
    verdict, _, r = judge(other[1], other[0], True)
    if verdict == "unclear":
        return []
    what = "It holds {} the memory at its peak" if other[0]["name"] == PEAK else "It takes {} the time"
    return [f"{what.format(cli.times(r['value']))}: {cost(other[0])} against {cost(other[1])}."]


def best_joules(v) -> dict | None:
    """A version's energy: the first version keeps it by itself, an attempt beside what it was compared with. None for goals from before."""
    e = v.get("energy") or {}
    return e.get("metric") if "metric" in e else e or None


def shifts(old, old_cost, new, new_cost) -> list[dict]:
    """Each cause's cost before and after, the largest change first."""
    a, b = ({c["id"]: c["share"] for c in x} for x in (old, new))
    if not a or not b:
        return []
    return sorted(({"id": i, "before": a.get(i, 0) * old_cost, "after": b.get(i, 0) * new_cost} for i in a | b), key=lambda c: -abs(c["after"] - c["before"]))


def limit(goal, of, part, count, unit=None, rate=None, count_from=None, rate_from=None, count_source=None, rate_source=None, n=None) -> dict:
    """Keep a part of the limit that somebody counted: of the task, or of the work that version `n` does, the best one when left out. Runs nothing."""
    if goal["status"] != "open":
        raise Refused(f"Goal {goal['id']} is finished.")
    got = reach.state(of, part, count, unit, rate, count_from, rate_from, count_source, rate_source)
    n = goal["best"] if n is None else n
    if not 0 <= n <= len(goal["attempts"]):
        raise Refused(f"There is no attempt {n}. The goal has {len(goal['attempts'])}.")
    with alone(goal):
        goal = load(home() / goal["id"]) or goal
        said = goal.setdefault("stated", {}).setdefault(of, {})
        (said if of == "task" else said.setdefault(str(n), {}))[part] = got
        write(goal)
    return goal


def timed(goal) -> bool:
    """Whether the goal is about time. The limits are least times, so they say nothing of joules or bytes."""
    return goal.get("aim", "time") == "time" and goal.get("by", "time") == "time"


def reach_of(goal, metric=None) -> dict | None:
    return reach.look(goal, version(goal, goal["best"]), metric) if timed(goal) else None


def done(goal, r) -> str | None:
    """What a goal may end at without explaining: the limit, or a target that a person set."""
    if not r:
        return "target" if goal.get("until") and version(goal, goal["best"])["metric"]["value"] <= goal["until"] else None
    x = r["now"]
    return "limit" if reach.at_limit(r) else "target" if goal.get("until") and x["cost"] <= goal["until"] else None


def finish(goal, drop=False, held_by=None, evidence=(), not_tried=None, as_is=False) -> dict:
    """End a goal. The first version and the best are timed once more, side by side, which is the gain to report. The copies are then removed.

    Short of the limit it asks what holds the best version, by what evidence, and why each kind of change that wasn't tried wasn't. `drop` and
    `as_is` are a person's way out at any time, without and with the last timing, and the goal then says that its gap isn't explained.
    Without a gain the first version is timed once more, so that how close it is to the limit doesn't rest on a moment long ago.
    """
    if goal["status"] != "open":
        return goal
    if as_is and AGENT:
        raise Refused("Only a person ends a goal as it is. Give held_by, evidence and not_tried.")
    said, missing = reach.explain(goal, held_by, evidence, not_tried)

    def ending(metric) -> dict:
        r = reach_of(goal, metric)
        how = "stopped" if drop else done(goal, r) or ("stopped" if as_is else "explained" if r else "no_limit")
        if how == "explained" and missing:
            how_close = reach.line(r["now"], "now")
            ask = "Call finish_goal with held_by, evidence and not_tried, or go on." if AGENT else f"`{cli.PROG} finish --held-by 'WHAT' --evidence 2 --not-tried threads='WHY'` To stop anyway: --as-is, or --drop to run nothing."
            raise Refused(f"This isn't at the limit, so the gap needs an explanation. {how_close} Say {'; '.join(missing)}. {ask}")
        return {"how": how, "explanation": said if not missing else None, "reach": r}
    with alone(goal):
        d, first = home() / goal["id"], home() / goal["id"] / "v0"
        now = identity(files(goal))
        best = version(goal, goal["best"])
        again = timed(goal) and not goal["once"] and not as_is          # no gain: a program with side effects isn't started once more for this
        if not drop and (goal["best"] or again):
            if now != best["code"]:
                raise Refused(f"The folder doesn't hold the best version, {'attempt ' + str(goal['best']) + ' (' + best['note'] + ')' if goal['best'] else 'the first one'}. " + (f"Its files are in {d / ('v' + str(goal['best']))}: put them back first" if goal["copies"] else "Put it back first")
                              + ", or add --drop to end without the last timing.")
            ending(None)                    # before a long timing: ask for what is missing
            t = Timing(goal, row_of(goal), first if goal["best"] and goal["copies"] and first.is_dir() else None)
            try:
                build(goal)
                t.run()
            except Failed as err:
                raise Refused(f"The best version doesn't work now. {err}") from err
            if goal["best"]:
                seen = verify(goal, t)
                old = t.old or goal["baseline"]["metric"]
                verdict, why, ratio = judge(old, t.new, bool(t.old))
                used = spent(goal, t.joules_old or best_joules(goal["baseline"]), t.joules, bool(t.joules_old), ratio, t.level)
                if used["warning"]:
                    t.notes.insert(0, used["warning"])
                if goal.get("by") == "energy":
                    decide(goal, end := {"energy": used})
                    verdict, why = end["verdict"], end["why"]
                if t.unsure:
                    verdict, why = "unclear", UNSURE
                if not seen["passed"]:
                    verdict, why = "wrong", seen["said"]
                elif check_files(goal) != goal["check"]["files"]:
                    verdict, why = "unclear", "The check itself was changed since the goal began, so it can't vouch for this."
                goal["final"] = {"when": time.time(), "metric": t.new, "against": {"n": 0, "metric": old, "side_by_side": bool(t.old)}, "ratio": ratio, "energy": used, "instructions": work(old, t.new), "verdict": verdict, "why": why, "check": seen,
                                 "notes": t.notes, "record": t.kept["id"] if t.kept else None}
            end = ending(t.new)             # by the last timing, which may be further from the limit
            was = best["metric"]
            if judge(was, t.new, False)[0] in ("faster", "slower"):
                end["note"] = f"The same code took {cost(was)} earlier and {cost(t.new)} now, so the machine was in another state, such as a lower clock or slower cores. The percentage is of now."
        else:
            end = ending(None)
        goal["status"], goal["end"] = "finished", end
        write(goal)
        for f in d.iterdir():
            if f.name != "goal.json":
                shutil.rmtree(f) if f.is_dir() else f.unlink()
    return goal


# --- reading a goal ---

def kept_of(v):
    try:
        return cli.find(v["record"]) if v["record"] else None
    except Refused:
        return None


def stop(goal, r) -> dict:
    """Whether to go on. Only the limit ends a goal, or a target that a person set. Several attempts without a gain call for another kind of change."""
    x, how = r and r["now"], done(goal, r)
    if how == "limit":
        p = next(p for p in x["parts"] if p["id"] == x["by"])
        return {"stop": True, "reason": "near_limit", "said": f"Stop: the cost is {cli.times(x['times'])} the least this hardware allows for the work it does ({p['source']}: {p['what']}). Only less work would help now."}
    if how:
        return {"stop": True, "reason": "target", "said": f"The target of {cli.num(goal['until'])} {version(goal, 0)['metric']['unit']} is reached. {reach.line(x, 'now') if x else ''}".strip()}
    dry = 0
    for a in reversed(goal["attempts"]):
        if a["verdict"] in GAIN:
            break
        dry += a["verdict"] != "wrong"          # a broken version says nothing of the idea
    left = reach.untried(goal)
    where = reach.line(x, "now") if x else "No limit is worked out for a goal about memory or energy, so when to end is yours to decide."
    if x and x["times"] and x["times"] <= reach.NEAR:
        where += " A chain can often be broken: do several at once, or compute it another way. If the task needs it as it is, that is the explanation." if x["by"] == "latency" else " That limit was stated and not checked, so it doesn't end the goal by itself."
    kinds = f"Not tried yet: {'; '.join(f'{k} ({reach.KINDS[k]})' for k in left)}." if left else "Every kind of change was tried."
    if dry >= STUCK:
        return {"stop": False, "reason": "stuck", "said": f"The last {dry} working attempts gained nothing, so make another kind of change and not another like them. {kinds} {where}" + ("" if left or not x else " Look closer at what holds it, or end with the gap explained.")}
    return {"stop": False, "reason": None, "said": f"Go on. {where}"}


def view(goal) -> dict:
    """The goal with what follows from it: the gain so far, what to do next, how much is left, and whether to stop."""
    best = version(goal, goal["best"])
    k = kept_of(best)
    by, missing = goal.get("by", "time"), None
    todo = {"next": [], "aside": [], "lines": [], "limits": [], "memory": None}
    if k:
        try:
            todo = plan(k, goal["attempts"], best_joules(best) if by == "energy" else best["metric"], by)
        except Refused as err:              # the goal's energy is known and its split isn't: rank by time and say so
            todo, missing = plan(k, goal["attempts"], best["metric"]), f"{err} What to do next is ranked by time instead."
    total = None
    if goal["final"]:
        total = goal["final"]["ratio"]
    elif goal["best"]:
        total = judge(goal["baseline"]["metric"], best["metric"], False)[2]
    first, last = best_joules(goal["baseline"]), best_joules(goal["final"] or best)
    used = goal["final"]["energy"] if goal["final"] and goal["final"].get("energy") else spent(goal, first, last, False, total) if goal["best"] else None
    copy = home() / goal["id"] / f"v{goal['best']}"
    r = (goal.get("end") or {}).get("reach") or reach_of(goal, goal["final"] and goal["final"]["metric"])
    near = [reach.reached(reach.of_version(goal, x), x["metric"])["percent"] if r and x["metric"] else None for x in (goal["baseline"], *goal["attempts"])]
    return {**goal, "by": by, "total_energy": used, "ranked_by_time": missing, "reach": r, "percent": near, "total": total, **{i: todo[i] for i in ("next", "aside", "lines", "limits", "memory")}, "stop": stop(goal, r), "best_files": str(copy) if copy.is_dir() else None}


def brief(v) -> dict:
    """A view short enough for an agent: every attempt, without the text of the changes."""
    def short(a):
        return {k: a[k] for k in ("n", "note", "cause", "verdict", "why", "ratio", "metric", "record")} | {"energy": {i: a["energy"][i] for i in ("verdict", "ratio", "warning")} if a.get("energy") else None} | {"instructions": a.get("instructions"), "kind": a.get("kind"), "percent_of_its_limit": v["percent"][a["n"]], "files": a["change"]["files"][:10]}
    b = v["baseline"]
    return {"goal": v["id"], "by": v["by"], "total_energy": v["total_energy"], "ranked_by_time": v["ranked_by_time"], "status": v["status"], "subject": v["subject"], "aim": v.get("aim", "time"), "check": {k: v["check"][k] for k in ("kind", "command")}, "once": v["once"],
            "baseline": {k: b[k] for k in ("metric", "record", "notes")}, "attempts": [short(a) for a in v["attempts"]], "best": v["best"], "best_files": v["best_files"], "total": v["total"],
            "total_is": "timed side by side" if v["final"] and v["final"]["against"]["side_by_side"] else "from separate runs; finish times the two side by side", "final": v["final"],
            "next": v["next"][:5], "aside": v["aside"], "lines": v["lines"], "limits": v["limits"][:3] or "not known", "memory": v["memory"],
            "reach": {**{k: v["reach"][k] for k in ("now", "task", "before")}, "said": " ".join(x for x in (reach.line(v["reach"]["now"], "now"), reach.line(v["reach"]["task"], "task"), reach.fell(v["reach"])) if x)} if v["reach"] else None,
            "kinds_not_tried": reach.untried(v), "end": v.get("end") and {k: v["end"][k] for k in ("how", "explanation", "note") if k in v["end"]}, "stop": v["stop"], "caveats": (kept_of(version(v, v["best"])) or {"record": {"caveats": []}})["record"]["caveats"][:4]}


# --- text ---

GAIN = (*BETTER, "less")
VERDICT = {"less": "less energy", "more": "more energy", "faster": "faster", "slower": "slower", "smaller": "less memory", "larger": "more memory", "unclear": "no clear difference", "wrong": "wrong results"}


def title(goal) -> str:
    s = goal["subject"]
    return cli.text(" ".join(s["command"]) if s["command"] else Path(s["file"]).name + (f":{s['function']}" if s["function"] else ""))


def cost(m) -> str:
    if m and m["unit"] == "B":
        return flames.F.amount(m["value"], "B") + (f" ({flames.F.amount(m['low'], 'B')} to {flames.F.amount(m['high'], 'B')})" if m["low"] != m["high"] else "")
    return "-" if not m else f"{cli.num(m['value'])} {cli.text(m['unit'])}" + (f" ({cli.num(m['low'])} to {cli.num(m['high'])})" if m["low"] != m["high"] else "")


def steps_text(todo, caveats=(), bold=lambda s: s) -> list[str]:
    rows, spots, left, held = todo["next"], todo["lines"], todo["limits"], todo["metric"]["name"] == PEAK if "metric" in todo else todo.get("aim") == "memory"
    what = "peak memory" if held else todo.get("by", "time")
    num = (lambda v: flames.F.amount(v, "B")) if held else cli.num
    most = "memory it holds" if held else what + " it has"
    out = [bold("What to do next"), *cli.wrap(f"The most is arithmetic, not a prediction: a cause can't save more than the {most}" + ("." if held or what != "time" else ", unless the change also makes the rest quicker."), "  ")]
    for i, r in enumerate(rows[:6], 1):
        m = r["at_most"]
        alone = r.get("alone", m["saves"])
        out += ["", *cli.wrap(f"{r['id']}: {cli.part(r['share'])} of the {what}" + (f" ({r['source']})" if r["source"] else "") + (f", {cli.part(alone)} on the path from start to end" if alone < r["share"] - 0.005 else "") + f". The most it can save is {cli.part(m['saves'])}: from here to {num(m['cost'])}{'' if held else ' ' + m['unit']}"
                              + (f", {cli.times(m['times'])} as fast." if m["times"] and what == "time" else ".")
                              + (f" That is more than its own {cli.part(alone)}: the change could make the rest quicker too." if m["saves"] > alone + 0.005 else ""), f"  {i}. ")]
        out += cli.wrap((f"{r['name']}: " if r["name"] else "") + r["evidence"], "     ")
        if r["where"]:
            out += cli.columns([["   at", f"{cli.text(Path(str(w['file'])).name)}:{w['line']}", cli.part(w["share"]), w["text"] or ""] for w in r["where"]], right=(2,))
        if r["unit"]:
            out += cli.wrap(f"More of it is on {r['unit']} than anywhere else.", "     ")
        for a in r["advice"]:
            p = a["predicted"]
            most = (f" This is about {a['about']}, so it" if a["about"] else " It") + f" can save at most {cli.part(a['at_most']['saves'])}." if a["at_most"] else ""
            out += cli.wrap(f"Try: {a['try']}{'.' if most else ''}" + (f" Predicted: {cli.times(p['low'])} to {cli.times(p['high'])} the cost now." if p else most), "     ")
            if p and p["high"] < 1 - r["share"] - 0.005:
                out += cli.wrap("That prediction is more than this cause holds, so part of it must come from another one.", "     ")
        if not r["advice"]:
            out += cli.wrap("Nothing is suggested for it." if r["id"] != "unexplained" else "Nothing can be suggested for what isn't explained.", "     ")
        for c in r["closer"][:2]:
            out += cli.wrap(f"Look closer: {c['shows']} {c['source'][0].upper()}{c['source'][1:]}. {c.get('ask', '')}", "     ")
            out.append("       " + cli.pasteable(cli.text(closeups.command(c)), False))         # in one piece, to copy
        if r.get("experiment"):
            out += cli.wrap(gains.said(r["experiment"]), "     ")
        for t in r["tried"]:
            out += cli.wrap(f"Tried in attempt {t['n']}: {t['note']}. Result: {VERDICT[t['verdict']]}.", "     ")
    if todo.get("memory"):
        out += ["", *memory_text(todo["memory"], bold)]
    if todo["aside"]:
        out += ["", "  Not the program's, so not in the list:"] + [x for a in todo["aside"] for x in cli.wrap(a["said"], "  - ")]
    if spots:
        out += ["", "  The costliest lines, all causes together. A better line can save up to this much:"]
        out += cli.columns([[f"  {cli.text(Path(str(l['file'])).name)}:{l['line']}", cli.part(l["share"]), f"to {cli.num(l['at_most']['cost'])} {l['at_most']['unit']}", l["text"] or ", ".join(l["causes"][:3])] for l in spots], right=(1,))
        out += [x for l in spots if l.get("experiment") for x in cli.wrap(f"{Path(str(l['file'])).name}:{l['line']}: {gains.said(l['experiment'])}", "  ")]
    if held:
        return out + (["", bold("Keep in mind")] + [x for c in caveats for x in cli.wrap(c, "  - ")] if caveats else [])
    out += ["", bold("How much is left")]
    out += [x for l in left for x in cli.wrap(f"For {l['of']} the least is {cli.num(l['value'])} {l['unit']} ({l['source']}): {l['reason']}. "
                                              + (l["why"] if l["gap"] is None else f"That limit is above the cost, so it is wrong." if l["gap"] < 0.9 else f"Now it is {cli.times(l['gap'])} that."), "  ", "    ")] or [f"  Not known: this hardware gives no limit for this work{' in energy' * (what == 'energy')}."]
    return out + (["", bold("Keep in mind")] + [x for c in caveats for x in cli.wrap(c, "  - ")] if caveats else [])


def memory_text(m, bold) -> list[str]:
    out = flames.lines_text(m, bold)
    for a in m["advice"][:3] if m["problem"] else []:
        out += cli.wrap(f"Try: {a['try']}. It can save at most {flames.F.amount(a['at_most'], 'B')}.", "  ")
    return out


def energy_of(a) -> str:
    e = a.get("energy")
    if not e or not e["metric"]:
        return "-"
    return energy.amount(e["metric"]["value"]) + (f", {cli.times(e['ratio']['value'])}" if e["ratio"] else "")


def ending_text(v) -> list[str]:
    """How a goal ended, and what its explanation says."""
    e = v.get("end")
    if not e:
        return []
    x, note = e["explanation"], cli.wrap(e["note"], "  ") if e.get("note") else []
    if e["how"] in ("limit", "target", "no_limit") or not x:
        return cli.wrap({"limit": "It ended at the limit.", "target": "It ended at the target that was set, and not at the limit.", "no_limit": "It ended. No limit is worked out for a goal about memory or energy."}.get(e["how"], "It was stopped short of the limit, and what holds it there wasn't explained."), "  ") + note
    out = cli.wrap(f"It ended short of the limit. What holds it: {x['held_by']} Evidence: {', '.join(f'attempt {i}' if i.isdigit() else i for i in x['evidence'])}.", "  ")
    out += [y for a in x["tried"] for y in cli.wrap(f"tried{' (' + a['kind'] + ')' if a['kind'] else ''}: {a['note']}. {VERDICT[a['verdict']]}" + (f", {cli.times(a['ratio'])}" if a["ratio"] else "") + ".", "    - ", "      ")]
    return out + note + [y for k, w in x["not_tried"].items() for y in cli.wrap(f"not tried ({k}): {w}", "    - ", "      ")]


def goal_text(v, bold=lambda s: s) -> str:
    f, r, n = v["final"], v["total"], v["best"]
    e = v["total_energy"]
    if v["by"] == "energy" and (f or n) and e and e["ratio"]:
        q = e["ratio"]
        said = f"{title(v)} uses {cli.times(q['value'])} the first energy, between {cli.times(q['low'])} and {cli.times(q['high'])}" + (f", in {cli.times(r['value'])} the time" if r else "") + f". {f['why'] if f else 'The two were run at different times until you finish.'}"
    elif f:
        said = f"{title(v)} {'holds' if f['verdict'] in ('smaller', 'larger') else 'is'} {VERDICT[f['verdict']]}: {cli.times(r['value'])} the first cost, between {cli.times(r['low'])} and {cli.times(r['high'])}. {f['why']}" if r else f"{title(v)}: {f['why']}"
    elif n and r:
        said = f"{title(v)} is at {cli.times(r['value'])} its first cost, with attempt {n}. The two were timed at different times until you finish."
    else:
        said = f"{title(v)}: no gain{'' if v['status'] == 'finished' else ' yet'}, after {len(v['attempts'])} attempt{'' if len(v['attempts']) == 1 else 's'}."
    if v["by"] == "time" and e and e["ratio"] and (f or n):
        said += f" It uses {cli.times(e['ratio']['value'])} the energy" + (" (inside the noise)." if e["verdict"] == "unclear" else ".")
    c = v["check"]
    out = [bold(x) for x in cli.wrap(said)] + [""]
    out += cli.columns([["Goal", f"{v['id']}, {v['status']}" + (f": {v['note']}" if v["note"] else "")], ["Folder", v["subject"]["folder"]],
                        ["Check", shlex.join(c["command"]) if c["command"] else "the output must stay the same" if c["kind"] == "same_output" else f"the output must be as in {c['file']}"],
                        *([["Build", shlex.join(v["build"])]] if v["build"] else []), *([["Flags", v["flags"]]] if v.get("flags") else [])])
    near = [reach.pct(x) if x is not None else "-" for x in v["percent"]]
    any_ = any(a.get("instructions") for a in v["attempts"])

    def ran(a):
        w = a.get("instructions")
        return [("" if not w else f"{cli.times(w['ratio'])}" + ("" if w["clear"] else ", the same"))] if any_ else []
    first = best_joules(v["baseline"])
    rows = [["", "", "cost", "of limit", "beside", "energy", *["instructions"] * any_, ""],
            ["0", "first version", cost(v["baseline"]["metric"]), near[0], "", energy.amount(first["value"]) if first else "-", *[""] * any_, v["baseline"]["metric"]["source"]]]
    for a in v["attempts"]:
        ratio = f"{cli.times(a['ratio']['value'])} of {a['against']['n']}'s {cost({**a['against']['metric'], 'low': 0, 'high': 0}) if a['metric']['unit'] == 'B' else cli.num(a['against']['metric']['value'])}" if a["ratio"] else ""
        rows.append([f"{a['n']}{'*' if a['n'] == n else ''}", VERDICT[a["verdict"]], cost(a["metric"]), near[a["n"]], ratio, energy_of(a), *ran(a), a["note"] + ("" if a["verdict"] in GAIN else f". {a['why']}")])
    out += ["", bold("Attempts")] + cli.columns(rows) + (["  * the best so far"] if n else []) + (cli.wrap("Instructions are the processor's own exact count, beside the version it was timed against. It shows that a change did something even when the time is too noisy to tell. It never makes a version faster: fewer instructions can take longer.", "  ") if any_ else [])
    if v["attempts"] and v["attempts"][-1]["causes"]:
        a = v["attempts"][-1]
        unit = cli.text(a["metric"]["unit"])
        out += ["", bold(f"Attempt {a['n']}, cause by cause")] + cli.columns([["", "before", "after", ""]] + [[c["id"], cli.num(c["before"]), cli.num(c["after"]), unit] for c in a["causes"][:6]], right=(1, 2))
    out += (["", *reach.text(v["reach"], bold)] if v["reach"] else []) + ending_text(v)
    notes = f["notes"] if f else (v["attempts"][-1] if v["attempts"] else v["baseline"])["notes"]
    out += [""] * bool(notes) + [x for y in notes for x in cli.wrap(y, "  - ")]
    if v["ranked_by_time"] and v["status"] == "open":
        out += ["", *cli.wrap(v["ranked_by_time"])]
    if v["status"] == "open":
        out += ["", *steps_text(v, (), bold), "", *[bold(x) for x in cli.wrap(v["stop"]["said"])]]
        if v["best_files"]:
            out += cli.wrap(f"The best version's files, to go back to: {v['best_files']}")
    return "\n".join(out)


# --- the command ---

def words(s) -> list[str]:
    try:
        got = shlex.split(s)
    except ValueError as err:
        raise argparse.ArgumentTypeError(f"{s!r}: {err}") from err
    if not got:
        raise argparse.ArgumentTypeError("the command is empty")
    return got


def reason(s) -> tuple[str, str]:
    kind, _, why = s.partition("=")
    if kind not in reach.MUST or not why.strip():
        raise argparse.ArgumentTypeError(f"{s!r} should be KIND='WHY', where KIND is one of {', '.join(reach.MUST)}")
    return kind, why


def add(sub):
    """Put the verbs in cli.py's parser."""
    def verb(name, about):
        p = sub.add_parser(name, help=about)
        p.add_argument("--json", action="store_true")
        p.add_argument("--brief", action="store_true", help=argparse.SUPPRESS)      # for mcp.py
        return p
    n = verb("next", "what to do next for a saved answer: the bottlenecks in order and the most each could save. Runs nothing")
    n.add_argument("id", nargs="?", default="last")
    n.add_argument("--by", choices=("time", "energy"), default="time", help="rank by the time or by the energy each has")
    o = verb("optimize", "begin a goal: a baseline, and a check for right results")
    o.add_argument("what", nargs="?", metavar="FILE[:FUNCTION]")
    o.add_argument("--check", type=words, metavar="COMMAND", help="must exit with 0 when the results are right. Run one time for each attempt, in the folder, without a shell")
    o.add_argument("--same-output", action="store_true", help="with --run: what the program prints must stay the same")
    o.add_argument("--expect", metavar="FILE", help="with --run: what the program prints must be this")
    o.add_argument("--build", type=words, metavar="COMMAND", help="run before each attempt, in the folder, without a shell")
    o.add_argument("--repeat", action="store_true", help="with --run, or a FILE without a function: the program may run many times")
    o.add_argument("--once", action="store_true", help="with --run: start the program one time for each attempt, because it has side effects. A gain can't then be told from noise")
    o.add_argument("--memory", action="store_true", help="with --run: the goal is to hold less memory at the peak, not to be faster. The time is still kept")
    o.add_argument("--runs", type=int, metavar="N", help=f"timings of each version: {RUNS} for a program, {RUNS_FUNCTION} for a function. More make a small gain clearer")
    o.add_argument("--folder", help="what belongs to the program; the file's own folder, or the current one with --run")
    o.add_argument("--by", choices=("time", "energy"), default="time", help="what to make smaller. The other one is watched too, and a change that trades one for the other is said")
    o.add_argument("--note", default="", help="what the goal is, in your words")
    o.add_argument("--until", type=float, metavar="COST", help="a cost that is good enough, in the cost's own unit. Without one the goal is the hardware's limit")
    o.add_argument("--on", metavar="HARDWARE")
    o.add_argument("--target", metavar="ID")
    o.add_argument("--threads", type=int, metavar="N")
    o.add_argument("--flags", metavar="FLAGS", help="for a C or C++ file: the compiler's flags, the same for every version")
    o.add_argument("--set", action="append", type=cli.setting, metavar="name=value")
    o.add_argument("--run", nargs=argparse.REMAINDER, metavar="COMMAND", help="a whole program and its arguments. Must come last")
    t = verb("try", "after a change: build, check and time it beside the best version so far, and keep the result")
    t.add_argument("note", help="what you changed, in a few words")
    t.add_argument("--goal", help="its id; needed when several are open")
    t.add_argument("--cause", help="the bottleneck it is meant to fix, as `next` names it")
    t.add_argument("--kind", choices=list(reach.KINDS), help="what kind of change it is: " + "; ".join(f"{k}: {w}" for k, w in reach.KINDS.items()))
    t.add_argument("--again", action="store_true", help="run it even when this code was tried before")
    a = verb("attempts", "everything tried for a goal, what is left, and whether to stop. Runs nothing")
    a.add_argument("goal", nargs="?")
    a.add_argument("-n", type=int, help="one attempt, with its change")
    verb("goals", "every goal")
    m = verb("limit", "state a part of the least time that you counted, where nothing here could. Runs nothing")
    m.add_argument("goal", nargs="?")
    m.add_argument("--of", choices=("now", "task"), default="task", help="task: the least work any program for it needs. now: the work one version does")
    m.add_argument("--part", choices=list(reach.PARTS), required=True)
    m.add_argument("--count", type=float, required=True, metavar="N", help="how much there is to do; 0 when there is none")
    m.add_argument("--unit", help="of what: additions, bytes, rounds")
    m.add_argument("--rate", type=float, metavar="N", help="how many a second this hardware does at most. Never worked out from the program's own time")
    m.add_argument("--count-from", required=True, metavar="TEXT", help="where the count comes from")
    m.add_argument("--rate-from", metavar="TEXT", help="where the rate comes from")
    m.add_argument("--count-source", choices=reach.SOURCES, default="counted")
    m.add_argument("--rate-source", choices=reach.SOURCES)
    m.add_argument("-n", type=int, help="with --of now: which attempt, 0 for the first version. The best one when left out")
    f = verb("finish", "time the first version and the best side by side, and end the goal")
    f.add_argument("goal", nargs="?")
    f.add_argument("--held-by", metavar="TEXT", help="short of the limit: what holds the best version now")
    f.add_argument("--evidence", action="append", default=[], metavar="ID", help="what shows that: an attempt's number or a saved answer's id. Can be repeated")
    f.add_argument("--not-tried", action="append", type=reason, default=[], metavar="KIND=WHY", help=f"why a kind of change wasn't tried. One for each of {', '.join(reach.MUST)} that no attempt has")
    f.add_argument("--as-is", action="store_true", help="stop here with the last timing, and leave the gap unexplained")
    f.add_argument("--drop", action="store_true", help="stop here without running anything")


def main(args, bold) -> int:
    global AGENT
    AGENT = AGENT or getattr(args, "brief", False)
    if args.verb == "next":
        k = cli.find(args.id)
        todo = plan(k, by=args.by)
        if args.json:
            print(json.dumps({"id": k["id"], "command": k["request"].get("command"), **todo, "caveats": k["record"]["caveats"]}, indent=1))
        else:
            print("\n".join([*cli.wrap(f"{cli.where(k)}: {cost(todo['metric'])}, {todo['metric']['source']}"), "", *steps_text(todo, k["record"]["caveats"], bold)]))
        return 0
    if args.verb == "goals":
        every = goals()
        if args.json:
            print(json.dumps([{"id": g["id"], "status": g["status"], "subject": g["subject"], "note": g["note"], "attempts": len(g["attempts"]), "best": g["best"]} for g in every], indent=1))
        else:
            print("\n".join(cli.columns([[g["id"], g["status"], f"{len(g['attempts'])} tried", title(g)] for g in every])) or f"There is no goal yet. Begin one: {cli.pasteable(cli.PROG, False)} optimize FILE:FUNCTION --check 'COMMAND'")
        return 0
    if args.verb == "optimize":
        g = start(args.what, args.run, args.folder, args.on, args.target, args.threads, dict(args.set or []), args.build, args.check, args.same_output, args.expect, args.runs, args.once, args.repeat, args.note, args.flags, "memory" if args.memory else "time", args.by, args.until)
    elif args.verb == "try":
        g = attempt(find(args.goal), args.note, args.cause, args.again, args.kind)
    elif args.verb == "finish":
        g = finish(find(args.goal), args.drop, args.held_by, args.evidence, dict(args.not_tried), args.as_is)
    elif args.verb == "limit":
        g = limit(find(args.goal), args.of, args.part, args.count, args.unit, args.rate, args.count_from, args.rate_from, args.count_source, args.rate_source, args.n)
    else:
        g = find(args.goal)
        if args.n is not None:
            if not 1 <= args.n <= len(g["attempts"]):
                raise Refused(f"There is no attempt {args.n}. The goal has {len(g['attempts'])}.")
            a = g["attempts"][args.n - 1]
            print(json.dumps(a, indent=1) if args.json else "\n".join([f"Attempt {a['n']}: {cli.text(a['note'])}", f"{VERDICT[a['verdict']]}. {a['why']}", "", a["change"]["diff"]]))
            return 0
    v = view(g)
    print(json.dumps(brief(v)) if args.brief else json.dumps(v, indent=1) if args.json else goal_text(v, bold))
    return 0
