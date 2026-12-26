"""Why is this slow? One command for every kind of hardware in perf/backends.

    python3 explorer.py why FILE[:FUNCTION]     run it, and say what limits it and what to try. A Python file is run as a whole program
    python3 explorer.py why --run COMMAND...    run a whole program with its arguments, in any language, and say the same. On this computer, unless --on says where
                                                  This can run your program twice (`hardware` says where). Put --once before --run when it sends,
                                                  writes, deletes or charges for anything
    python3 explorer.py why --last              the newest answer again, without running anything
    python3 explorer.py history [FILE]          saved answers, the newest first
    python3 explorer.py compare [A B]           two answers for the same work, by default the last two
    python3 explorer.py hardware                what this can explain here, and what the rest needs
    python3 explorer.py hardware "EPYC 9654"    how deep it goes for any processor, known or not, and the next step
    python3 explorer.py next | optimize | try | attempts | goals | finish     from an answer to a faster program (docs/OPTIMIZE.md)

Every record is kept in ~/.cache/kernel-explorer/records (or $KERNEL_EXPLORER_HOME/records). Agents use perf/mcp.py.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backends  # noqa: E402
import depths  # noqa: E402
import flame  # noqa: E402
import energy  # noqa: E402
import record  # noqa: E402

PROG = "python3 explorer.py"
ROOT = Path(__file__).resolve().parents[1]
TYPED = re.compile(r"\bpython3 ((?:[a-z_]+/)*[a-z_]+\.py)\b")          # one of our own scripts, as the texts here name it
COMMAND = re.compile(r"`((?:python3|cd) [^`]+)`")                      # a command inside a text, whole, to paste
WIDTH = 100
RUN_BY = {".py": "python3", ".js": "node", ".mjs": "node", ".cjs": "node", ".rb": "ruby"}      # what a person types to run such a file
OURS = (TypeError, KeyError, IndexError, AttributeError, NameError, NotImplementedError, AssertionError, ZeroDivisionError, ImportError)


class Refused(Exception):
    """Something the person or agent can act on. The text says how."""


def pasteable(x, always=True):
    """A text, or everything in a record, with the commands for our own scripts naming them in full, so that they work from any folder.
    Without `always`, not when the current folder is the one they are named from."""
    if isinstance(x, dict):
        return {k: pasteable(v, always) for k, v in x.items()}
    if isinstance(x, list):
        return [pasteable(v, always) for v in x]
    if not isinstance(x, str) or "python3 " not in x or not always and Path.cwd() == ROOT:
        return x
    return TYPED.sub(lambda m: f"python3 {shlex.quote(str(ROOT / m[1]))}" if (m[1] == "explorer.py" or "/" in m[1]) and (ROOT / m[1]).is_file() else m[0], x)


# --- the hardware ---

def hardware(only=None, suffix=None) -> list[dict]:
    """Every backend and whether it can run here. One that is broken is a row with an error. With a suffix, only those that take it are asked."""
    rows = []
    for name in [only] if only else backends.names():
        row = {"name": name, "title": name, "suffixes": [], "ready": False, "why": "", "setup": "", "cost": "", "targets": [], "programs": False, "once": False, "runs": 1, "window": False, "attach": False, "own_energy": False, "default": False, "flags": False, "languages": [], "asked": [], "depths": []}
        try:
            mod = backends.load(name)
            row.update(title=mod.TITLE, suffixes=list(mod.SUFFIXES), programs=bool(getattr(mod, "PROGRAMS", False)), once=bool(getattr(mod, "ONCE", False)), runs=getattr(mod, "RUNS", 1), window=bool(getattr(mod, "WINDOW", False)), attach=bool(getattr(mod, "ATTACH", False)), own_energy=bool(getattr(mod, "OWN_ENERGY", False)), default=bool(getattr(mod, "DEFAULT", False)), flags=bool(getattr(mod, "FLAGS", False)), languages=backends.languages(mod), asked=list(getattr(mod, "ASKED", ())))
            if suffix is not None and suffix not in mod.SUFFIXES:
                rows.append(row)
                continue
            row["depths"] = [{k: r[k] for k in ("depth", "state", "can", "cannot")} for r in depths.rows(mod)]
            state = mod.ready()
            row.update(ready=bool(state.ok), why=state.why, setup=state.setup, cost=state.cost)
            row["targets"] = [{k: t.get(k) for k in ("id", "name", "source")} for t in mod.targets()]
        except Exception as err:  # noqa: BLE001 - a half-written backend must not hide the others
            row.update(ready=False, why=f"It doesn't load: {type(err).__name__}: {err}", setup=f"python3 perf/check.py {name}")
        rows.append(row)
    return rows


def choose(path, on=None) -> dict:
    """The row of the backend to use: the named one, or the only one that takes the file and can run it free."""
    names, suffix = backends.names(), Path(path).suffix.lower()
    if not names:
        raise Refused("There is no hardware in perf/backends yet. perf/ADDING_HARDWARE.md says how to add one.")
    if on:
        if on not in names:
            raise Refused(f"There is no hardware called {on}. Use --on with one of: {', '.join(names)}.")
        fits = hardware(on)
    else:
        rows = hardware(suffix=suffix)
        fits = [r for r in rows if suffix in r["suffixes"]]
        if not fits:
            broken = [r["name"] for r in rows if r["why"].startswith("It doesn't load")]
            known = "; ".join(f"{r['name']} takes {' '.join(r['suffixes'])}" for r in rows if r["suffixes"])
            if suffix in RUN_BY:
                raise Refused(f"{Path(path).name} is a whole program, so give it as a command: --run {RUN_BY[suffix]} {shlex.quote(str(path))}")
            raise Refused(f"No hardware here takes {suffix or 'a file with no suffix'}: {known or 'none loads'}."
                          + (f" Not loading: {', '.join(broken)}. See `{PROG} hardware`" if broken else ""))
        if len(fits) > 1:
            left = backends.settle([r["name"] for r in fits], path)
            fits = [r for r in fits if r["name"] in left] or fits
        free = [r for r in fits if r["ready"] and not r["cost"]]
        if len(fits) > 1 and len(free) != 1:
            raise Refused(f"More than one kind of hardware takes {Path(path).name}. Choose with --on: {', '.join(r['name'] for r in free or fits)}.")
        fits = free or fits
    row = fits[0]
    if not row["ready"]:
        raise Refused(f"{row['title']} can't run here: {row['why']} {row['setup']}".strip())
    return row


def choose_for_program(on=None) -> dict:
    """The row of the backend to run a whole program on: the named one, or the one that runs any program of this computer and costs nothing. A command doesn't show
    which other hardware it uses, so that must be named."""
    rows = [r for r in hardware(on) if r["programs"]] if on is None or on in backends.names() else []
    if on and not rows:
        choose_from = [r["name"] for r in hardware() if r["programs"]]
        raise Refused(f"{on} can't explain a whole running program. " + (f"These can: {', '.join(choose_from)}." if choose_from else "No hardware here can yet."))
    if not rows:
        raise Refused("No hardware here can explain a whole running program yet. Name a source file instead.")
    usual = [r for r in rows if r["default"] and not r["cost"]]
    if len(usual) == 1 and (usual[0]["ready"] or len(rows) == 1):
        rows = usual
    if len(rows) > 1:
        raise Refused(f"Say which hardware the program runs on, with --on: {', '.join(r['name'] for r in rows)}. Such as: `{PROG} why --on {rows[0]['name']} --run COMMAND`")
    if not rows[0]["ready"]:
        raise Refused(f"{rows[0]['title']} can't run here: {rows[0]['why']} {rows[0]['setup']}".strip())
    return rows[0]


@contextlib.contextmanager
def quiet():
    """Send what a backend, or a program it starts, prints to stderr, so stdout holds the answer only."""
    sys.stdout.flush()
    keep = os.dup(1)
    try:
        os.dup2(2, 1)
        with contextlib.redirect_stdout(sys.stderr):
            yield
    finally:
        os.dup2(keep, 1)
        os.close(keep)


def explain(row, path, function=None, target=None, threads=None, inputs=None, may_spend=False, command=(), once=False, keep=True, window=None, running=None, attach=None, flags=None, record_anyway=False) -> dict:
    """Run a backend and save what it says. `may_spend` is only ever a person's answer to the question in `ask_person`."""
    title = row["title"]
    if flags and (command or not row.get("flags")):
        raise Refused("--flags goes with a source file. A program is run as it was built." if command else f"{title} takes no --flags.")
    if record_anyway and (command or not row.get("flags")):
        raise Refused("--record goes with a C or C++ function on a processor.")
    if row["cost"] and not may_spend:
        raise Refused(f"{title} costs money: {row['cost']}. Nothing was run. A person has to run it in their own terminal and agree there.")
    ids = [t["id"] for t in row["targets"]]
    if target and target not in ids:
        raise Refused(f"{title} has no target {target}. Use --target with one of: {', '.join(map(str, ids)) or 'none'}.")
    if threads is not None and threads < 1:
        raise Refused("--threads needs a number from 1.")
    if window and not row.get("window"):
        raise Refused(f"{title} can't record a window of a run yet. Nothing was run.")
    if attach and not row.get("attach"):
        raise Refused(f"{title} can't look into a program that is running already.")
    path = Path(path).resolve() if path else None
    before = sha(path) if path else None
    ask = backends.Request(path=path, function=function, target=target, inputs=dict(inputs or {}), threads=threads, may_spend=may_spend, command=tuple(command), options={**({"once": True} if once else {}), **({"window": tuple(window)} if window else {}), **({"attach": tuple(attach)} if attach else {}), **({"flags": flags} if flags else {}), **({"record": True} if record_anyway else {})})
    try:
        rec = backends.why(ask, row["name"])
        drawn = rec.pop("flame", None)            # kept beside the record: it is large, and few who read an answer need it
    except (Exception, SystemExit) as err:  # noqa: BLE001 - whatever a backend raises, say it in words
        said = str(err).strip() or type(err).__name__
        if isinstance(err, OURS):
            said = f"it failed with {type(err).__name__}: {said}. That is a fault in the tool, not in your file: python3 perf/check.py {row['name']}"
        raise Refused(said if said.startswith(title) else f"{title}: {said}") from err
    request = {"file": str(path) if path else None, "command": list(command), "folder": str(Path.cwd()) if command else None, "function": function, "target": target, "threads": threads, "inputs": ask.inputs, **({"once": True} if once else {}), **({"flags": flags} if flags else {}), **({"window": list(window)} if window else {}), **({"attached": attach[1]} if attach else {})}
    if command or path:
        from always import recorder
        request.update({k: v for k, v in recorder.version_of(Path.cwd() if command else path.parent).items() if k in ("version", "commit")})
    if attach:
        request["command"], request["folder"] = [ask.options.get("program") or str(attach[0])], None         # so that two looks at one program can be compared, whatever its number was
    if running is not None and ask.options.get("running"):
        running.append(ask.options["running"])
    for part in ("answer", "caveats", "advice"):
        rec[part] = pasteable(rec[part])
    return save(rec, request, before, drawn) if keep else {"id": None, "when": time.time(), "request": request, "file_sha256": before, "record": rec}


# --- history ---

def folder() -> Path:
    """Beside the explorer's own state, by the same rule as its server."""
    return Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer")) / "records"


def sha(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def flame_file(ident) -> Path:
    return folder().parent / "flames" / f"{ident}.json"


def flame_of(k) -> dict:
    """The flame graph's data for a saved answer (perf/flame.py)."""
    try:
        got = json.loads(flame_file(k["id"]).read_text(encoding="utf-8"))
        if not flame.problems(got):
            return got
    except (OSError, ValueError, TypeError, KeyError):
        pass
    raise Refused(f"The answer {k['id']} has no flame graph. Whole programs have one, from hardware that can run them: `{PROG} why --run COMMAND`")


def write_new(file, what):
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_name(f".{file.stem}.{os.getpid()}")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump(what, f, separators=(",", ":"))
    os.replace(tmp, file)


def save(rec, request, file_sha, drawn=None) -> dict:
    """Keep a record with its id, time and request. A folder that can't be written costs the history, not the answer."""
    now = time.time()
    kept = {"id": time.strftime("%Y%m%d-%H%M%S-", time.localtime(now)) + secrets.token_hex(2), "when": now, "request": request,
            "file_sha256": file_sha, "record": rec}
    try:
        if drawn and not flame.problems(drawn):
            write_new(flame_file(kept["id"]), drawn)
        write_new(folder() / f"{kept['id']}.json", kept)
    except OSError as err:
        print(f"Not saved in the history: {err}", file=sys.stderr)
        kept["id"] = None
    return kept


def read(file) -> dict | None:
    """One kept record, or None for a file that isn't one."""
    try:
        k = json.loads(file.read_text(encoding="utf-8"))
        return k if not record.problems(k["record"]) and isinstance(k["request"], dict) and k["id"] == file.stem and k["when"] >= 0 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def saved(path=None):
    """The kept records, the newest first, one at a time. A file that isn't one is passed over."""
    want = str(Path(path).resolve()) if path else None
    files = sorted(folder().glob("*.json"), key=lambda f: f.name, reverse=True)
    kept = []
    for f in files:
        k = read(f)
        if k and want in (None, k["request"].get("file")):
            # ids sort by the second; two in one second are put right by the time inside
            if kept and kept[0]["id"][:15] != k["id"][:15]:
                yield from sorted(kept, key=lambda x: -x["when"])
                kept = []
            kept.append(k)
    yield from sorted(kept, key=lambda x: -x["when"])


def find(name) -> dict:
    """One kept record by its id, or by any part of it that fits only one. `last` is the newest."""
    if name == "last":
        got = next(saved(), None)
        if not got:
            raise Refused(f"Nothing is saved yet. Start with: `{PROG} why FILE:FUNCTION`")
        return got
    hits = [f for f in folder().glob("*.json") if name and name in f.stem]
    if len(hits) != 1:
        raise Refused(f"{'More than one' if hits else 'No'} saved record matches {name!r}. `{PROG} history` lists them.")
    got = read(hits[0])
    if not got:
        raise Refused(f"The saved record {hits[0].stem} can't be read. Run it again.")
    return got


def subject(k):
    s = k["record"]["subject"]
    file = s["file"] if k["request"].get("command") else k["request"].get("file") or s["file"]      # a command's file is what starts it, such as python3
    return k["record"]["backend"], Path(str(file)).name, s["function"]


def last_two() -> tuple[dict, dict]:
    """The newest record and the one before it for the same function."""
    new = find("last")
    old = next((k for k in saved() if k["id"] != new["id"] and subject(k) == subject(new)), None)
    if not old:
        raise Refused(f"There is only one record of {where(new)}. Change the code, run `{PROG} why` again, then compare.")
    return old, new


def shares_of(rec) -> dict:
    """Each cause's share of the cost. The profiler's own work has a row of its own, `profiler`: in a cause's row it would look like the program's."""
    out, ours = {}, 0.0
    for c in rec["causes"]:
        mine = min(c["share"], sum(p["share"] for p in c.get("parts") or [] if p["name"] == record.OURS))
        ours += mine
        if c["share"] - mine > 1e-9 or not mine:
            out[c["id"]] = c["share"] - mine
    return {**out, **({"profiler": ours} if ours else {}), "unexplained": rec["unexplained"] if rec["unexplained"] > 1e-9 else 0.0}          # less is only rounding


FIXED = ("length of the window", "time it was watched")         # costs that somebody chose, not the program


def compare(a, b) -> dict:
    """What changed from A to B, or Refused when they aren't the same work on the same machine, counted the same way."""
    ra, rb = a["record"], b["record"]
    wrong = []

    def same(what, x, y):
        if x != y:
            wrong.append(f"{what} ({text(x)} and {text(y)})")
    same("different hardware", ra["backend"], rb["backend"])
    same("different machines", ra["target"]["name"], rb["target"]["name"])
    same("different functions", ra["subject"]["function"], rb["subject"]["function"])
    if ra["subject"]["digest"] != rb["subject"]["digest"]:       # changed code is what this is for, but in the same file
        same("different files", subject(a)[1], subject(b)[1])
    same("different commands", a["request"].get("command") or [], b["request"].get("command") or [])
    same("different inputs", ra["workload"]["inputs"], rb["workload"]["inputs"])
    same("different flags", a["request"].get("flags") or "none given", b["request"].get("flags") or "none given")
    same("different metrics", [ra["metric"]["name"], ra["metric"]["unit"]], [rb["metric"]["name"], rb["metric"]["unit"]])
    same("numbers from different sources", ra["metric"]["source"], rb["metric"]["source"])
    if wrong:
        how = "--on HARDWARE --run COMMAND, both with --once or both without" if a["request"].get("command") else "FILE:FUNCTION"
        raise Refused(f"These two can't be compared: {'; '.join(wrong)}. Run both the same way: `{PROG} why {how}`")
    ma, mb = ra["metric"], rb["metric"]
    ratio = {"value": mb["value"] / ma["value"] if ma["value"] else None, "low": mb["low"] / ma["high"] if ma["high"] else None,
             "high": mb["high"] / ma["low"] if ma["low"] else None}
    count = ma["unit"] == "instructions"                         # an emulator's cost: fewer of them can still take longer
    lone = ma["source"] == "measured" and min(ma["samples"], mb["samples"]) == 1        # nothing says how much two runs of the same code differ
    if count or lone or None in ratio.values() or ratio["low"] <= 1 <= ratio["high"]:
        verdict = "unclear"
    else:
        verdict = "faster" if ratio["high"] < 1 else "slower"
    shares = [shares_of(r) for r in (ra, rb)]
    causes = [{"id": i, "before": shares[0].get(i, 0) * ma["value"], "after": shares[1].get(i, 0) * mb["value"]} for i in shares[0] | shares[1]]
    causes.sort(key=lambda c: -abs(c["after"] - c["before"]))
    notes = ["The cost is a count of instructions, not a time, so it can't say which is faster."] if count else []
    fixed = ma["name"].startswith(FIXED)
    if fixed:
        notes.append("Each was watched for a fixed time, so its length says nothing about speed. What can differ is how the time was spent.")
    elif lone:
        notes.append(f"One of them ran only one time, so the noise isn't known. {PROG} optimize times both versions side by side.")
    if ra["target"]["detail"] != rb["target"]["detail"]:
        notes.append(f"The build or machine details differ: {text(ra['target']['detail'])}; then {text(rb['target']['detail'])}.")
    if a["request"].get("file") != b["request"].get("file"):
        notes.append(f"Two copies of the file: {a['request'].get('file')}; then {b['request'].get('file')}.")
    if a["request"].get("threads") != b["request"].get("threads"):
        notes.append(f"Threads asked for: {a['request'].get('threads') or 'the default'}; then {b['request'].get('threads') or 'the default'}.")
    if ra["subject"]["digest"] == rb["subject"]["digest"]:
        notes.append("The source is the same in both, so any difference comes from the build, the settings or noise.")
    if ma["source"] in ("measured", "sampled", "translated"):
        notes.append("These are two separate runs. Anything else the machine was doing is in the difference.")
    used = None
    if ra.get("energy") or rb.get("energy"):
        used = energy.compare(ra.get("energy"), rb.get("energy"))
        used["warning"] = None if count else energy.warning(ratio["value"], used)
        if used["warning"]:
            notes.insert(0, used["warning"])
    return {"a": a["id"], "b": b["id"], "verdict": verdict, "energy": used, "cost_ratio": ratio, "source": ma["source"], "before": ma, "after": mb, "causes": causes,
            "notes": notes}


# --- text ---

def text(x) -> str:
    """Anything from a record as one safe line: no line breaks and no terminal codes."""
    x = x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)
    return "".join(c if c.isprintable() else " " for c in re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", " ".join(x.split())))


def num(v) -> str:
    return f"{v:,.0f}" if abs(v) >= 1000 else f"{v:.3g}"


def times(v) -> str:
    return f"{v:.3g}x" if v < 100 else f"{v:,.0f}x"


def part(v) -> str:
    return "<1%" if 0 < v < 0.005 else f"{v:.0%}"


def names_of(causes) -> list[str]:
    """The cause names in a line's or unit's `causes`, the largest first."""
    return [text(c["id"]) for c in sorted(causes, key=lambda c: -c["share"])]


def where(k) -> str:
    """What was explained, as it was asked for: FILE:FUNCTION, or the command."""
    if k["request"].get("command"):
        said = text(shlex.join(map(str, k["request"]["command"])))
        return said if len(said) <= 60 else said[:57] + "..."
    _, file, function = subject(k)
    return text(f"{file}:{function}" if function else file)


def wrap(s, first="", rest=None) -> list[str]:
    """A text in lines. A command in it gets a line of its own and stays in one piece, however long, so that it can be pasted."""
    rest, out = " " * len(first) if rest is None else rest, []
    for i, piece in enumerate(COMMAND.split(pasteable(text(s), False))):
        if i % 2:
            out += [] if out else [first.rstrip()] if first.strip() else []
            out.append(rest + "    " + piece)
        elif piece := piece.strip() if not i else piece.lstrip(" .,;:)").rstrip():
            out += textwrap.wrap(piece, WIDTH, initial_indent=first if not out else rest, subsequent_indent=rest, break_long_words=False, break_on_hyphens=False)
    return out or [first.rstrip()]


def columns(rows, right=()) -> list[str]:
    """Rows of cells as aligned lines, two spaces in. The last cell wraps under itself."""
    if not rows:
        return []
    n = max(map(len, rows))
    wide = [max(len(r[i]) for r in rows) for i in range(n - 1)]
    out = []
    for r in rows:
        head = "  " + "".join((c.rjust(w) if i in right else c.ljust(w)) + "  " for i, (c, w) in enumerate(zip(r, wide)))
        if len(head) > WIDTH - 30:
            out += [head.rstrip()] + (wrap(r[-1], "      ") if r[-1] else [])
        else:
            out += wrap(r[-1], head) if r[-1] else [head.rstrip()]
    return out


def source_line(k, l) -> str:
    """The text of a costly line, when the file is still the one that was measured."""
    if k["request"].get("command"):         # a program's lines come from many files; one changed since then would show the wrong text
        file = Path(str(l["file"]))
        if not file.is_absolute() or not file.is_file() or file.stat().st_mtime > k["when"]:
            return ""
        rows = file.read_text(encoding="utf-8", errors="replace").splitlines()
        return text(rows[l["line"] - 1])[:60] if isinstance(l["line"], int) and 0 < l["line"] <= len(rows) else ""
    file = Path(str(k["request"].get("file") or ""))
    if Path(str(l["file"])).name != file.name or not k.get("file_sha256") or sha(file) != k["file_sha256"]:
        return ""
    rows = file.read_text(encoding="utf-8", errors="replace").splitlines()
    return text(rows[l["line"] - 1])[:60] if isinstance(l["line"], int) and 0 < l["line"] <= len(rows) else ""


def unit_lines(units) -> list[str]:
    """Each unit under its parent, or one row for each kind when there are many."""
    if len(units) <= 16:
        deep, rows = {}, []
        for u in units:
            deep[u["id"]] = deep.get(u["parent"], -1) + 1
            rows.append(["  " * deep[u["id"]] + text(u["id"]), text(u["kind"]), f"busy {part(u['busy'])}" + states_of(u), f"work {part(u['share'])}", u["source"],
                         ", ".join(names_of(u["causes"])[:3])])
        return columns(rows)
    rows, kinds = [], {}
    for u in units:
        kinds.setdefault(text(u["kind"]), []).append(u)
    for kind, us in kinds.items():
        us.sort(key=lambda u: u["busy"])
        ends = f"least busy {text(us[0]['id'])}, most {text(us[-1]['id'])}" if len(us) > 1 else text(us[0]["id"])
        rows.append([f"{len(us)} x {kind}", f"busy {part(us[0]['busy'])} to {part(us[-1]['busy'])}", f"middle {part(us[len(us) // 2]['busy'])}",
                     ", ".join(sorted({u["source"] for u in us})), ends])
    return columns(rows)


def states_of(unit) -> str:
    """For a thread: the rest of its life, in line for a core or stopped."""
    s = unit.get("states")
    return f", ready {part(s['ready'])}, blocked {part(s['blocked'])}" if s else ""


def seconds(t) -> str:
    if t is None:
        return "-"
    for unit, by in (("s", 1), ("ms", 1e3), ("us", 1e6)):
        if t * by >= 1:
            return f"{num(t * by)} {unit}"
    return f"{num(t * 1e9)} ns"


def operation_lines(ops, most=8) -> list[str]:
    """The calls that held the run up most, with the usual and the worst time of one."""
    top = sorted(ops, key=lambda o: (-(o["blocking"] or 0), -o["seconds"]["total"]))[:most]
    rows = [["", "held up", "calls", "usual", "worst", ""]]
    for o in top:
        at = f"{Path(str(o['file'])).name}:{o['line']}" if o["file"] and o["line"] else ""
        other = text(o["with"] or "")
        rows.append([text(o["name"]) + (f" {other if len(other) <= 40 else '...' + other[-37:]}" if other else ""), part(o["blocking"]) if o["blocking"] is not None else "-",
                     f"{o['count']:,}" + (f" ({o['failed']:,} failed)" if o["failed"] else ""), seconds(o["seconds"]["median"]), seconds(o["seconds"]["longest"]),
                     ", ".join(x for x in (o["cause"], text(at), o["source"]) if x)])
    return columns(rows, right=(1, 2, 3, 4)) + ([f"  and {len(ops) - most} more: add --json."] if len(ops) > most else [])


def stage_lines(stages, most=12) -> list[str]:
    """The stages that take the most time, and what halving each one would save."""
    top = sorted(stages, key=lambda s: -s["share"])[:most]
    rows = [["stage", "time", "halving it saves", "source", "why"]]
    for s in top:
        g = s["saves"]
        saved = "not known" if g is None else part(g["high"]) if part(g["low"]) == part(g["high"]) else f"{part(g['low'])} to {part(g['high'])}"
        said = text(s["name"]) + (f" (in {text(s['parent'])})" if s["parent"] is not None else "")
        rows.append([said if len(said) <= 64 else f"{said[:40]}...{said[-21:]}", part(s["share"]), saved, s["source"],
                     "; ".join(x for x in (", ".join(names_of(s["causes"])[:2]), text(s.get("detail") or "")) if x)])
    return columns(rows, right=(1,)) + ([f"  and {len(stages) - most} more: add --json."] if len(stages) > most else [])


def device_lines(rows) -> list[str]:
    """What the accelerator did all the time."""
    return columns([[text(r["name"]), part(r["share"]), "#" * round(r["share"] * 20), r["source"]] for r in sorted(rows, key=lambda r: -r["share"])], right=(1,))


def amount(v, unit) -> str:
    """A number of a series: bytes as a person reads them."""
    if unit == "B":
        for name, by in (("GiB", 1 << 30), ("MiB", 1 << 20), ("KiB", 1 << 10)):
            if abs(v) >= by:
                return f"{num(v / by)} {name}"
    return f"{num(v)} {unit}".strip() if unit != "%" else f"{num(v)}%"


def series_lines(rows, most=12) -> list[str]:
    """Numbers followed over the run: the least, the average and the most of each."""
    out = [["", "least", "average", "most", ""]] + [[text(r["name"]), amount(r["least"], r["unit"]), amount(r["mean"], r["unit"]), amount(r["most"], r["unit"]), f"{r['count']:,} readings, {r['source']}"] for r in rows[:most]]
    return columns(out, right=(1, 2, 3)) + ([f"  and {len(rows) - most} more: add --json."] if len(rows) > most else [])


def counter_lines(rows, most=24) -> list[str]:
    """What the hardware counted, with the counters each number came from."""
    def shown(v, unit):
        return f"{num(v / 1e9)} GB/s" if unit == "B/s" else f"{num(v)}%" if unit == "%" else amount(v, unit)
    out = columns([[text(r["name"]), text(r["of"])[:40], shown(r["value"], r["unit"]), text(r["said"])] for r in rows[:most]], right=(2,))
    return out + ([f"  and {len(rows) - most} more: add --json."] if len(rows) > most else [])


def overhead_lines(rows, most=10) -> list[str]:
    """The kinds of overhead that cost most, and then every kind that can't be seen, with the reason."""
    known = sorted((o for o in rows if o["seen"] != "unseen"), key=lambda o: (-(o["blocking"] or 0), -(o["seconds"] or 0), -(o["count"] or 0)))
    out = [["", "held up", "times", "in all", ""]]
    for o in known[:most]:
        at = f"{Path(str(o['file'])).name}:{o['line']}" if o["file"] and o["line"] else ""
        out.append([text(o["name"]), part(o["blocking"]) if o["blocking"] is not None else "-", f"{o['count']:,}" if o["count"] is not None else "-", seconds(o["seconds"]),
                    ", ".join(x for x in (text(at), "estimated" if o["seen"] == "estimated" else o["source"]) if x)])
    out = columns(out, right=(1, 2, 3)) + ([f"  and {len(known) - most} more that cost less: add --json."] if len(known) > most else [])
    out += wrap("held up: the part of the run that waited for it. in all: its time over every thread, also while others did the work.", "  ", "  ")
    unseen = {}
    for o in rows:
        if o["seen"] == "unseen":
            unseen.setdefault(text(o["why"]), []).append(text(o["name"]))
    return out + [x for why, names in unseen.items() for x in wrap(f"Not seen: {', '.join(names)}. Why: {why}", "  ", "    ")]


def energy_lines(k) -> list[str]:
    """Where the energy went, by cause and by line, each beside its share of the time: the two differ, and that is what to look for."""
    e, rec = k["record"]["energy"], k["record"]
    total, out = e.get("joules"), []
    if not total:
        return out
    time_, at = {c["id"]: c["share"] for c in rec["causes"]}, {(l["file"], l["line"]): l["share"] for l in rec["lines"]}
    if e.get("causes"):
        rows = [[f"  {c['id']}", energy.amount(c["joules"]), part(c["joules"] / total), part(time_.get(c["id"], 0.0)), c["kind"]] for c in e["causes"][:8]]
        out += ["", *columns([["  by cause", "energy", "of it", "of the time", ""], *rows], right=(1, 2, 3))]
    if e.get("lines"):
        rows = [[f"  {text(Path(str(l['file'])).name)}:{l['line']}", energy.amount(l["joules"]), part(l["joules"] / total), part(at.get((l["file"], l["line"]), 0.0)), source_line(k, l)] for l in e["lines"][:5]]
        out += ["", *columns([["  by line", "energy", "of it", "of the time", ""], *rows], right=(1, 2, 3))]
    return out


def limit_text(rec) -> str:
    m, l = rec["metric"], rec["limit"]
    if not l:
        return "not known for this work"
    said = f"{num(l['value'])} {text(l['unit'])}, set by {text(l['reason'])} ({l['source']})"
    if l["unit"] != m["unit"] or not l["value"] > 0:
        return said
    far = m["value"] / l["value"]
    return (f"{times(far)} the least possible: " if far >= 1.1 else "at the limit: " if far > 0.9 else f"{times(far)} the limit, so the limit is wrong: ") + said


def closer(k) -> list[dict]:
    """What shows the same work more closely, as its backend says: [{text, command, page}]. A fault there costs the hint, not the answer."""
    try:
        f = getattr(backends.load(k["record"]["backend"]), "closer", None)
        return f(k) if f else []
    except Exception:           # noqa: BLE001  whatever it is
        return []


def answer_text(k, bold=lambda s: s) -> str:
    """A saved record for a person: the sentence first, then what it rests on."""
    rec, m = k["record"], k["record"]["metric"]
    new = record.untried_in(rec["caveats"])
    out = [bold(x) for x in wrap(rec["answer"])] + (["", *wrap(new)] if new else []) + [""]
    spread = f"{num(m['low'])} to {num(m['high'])}, " if m["low"] != m["high"] else ""
    count = f"{m['samples']} sample{'' if m['samples'] == 1 else 's'}, "
    given = ", ".join(f"{text(n)}={text(v)}" for n, v in rec["workload"]["inputs"].items()) if isinstance(rec["workload"]["inputs"], dict) else rec["workload"]["inputs"]
    machine = text(rec["target"]["name"]) + (f", {text(rec['target']['detail'])}" if rec["target"]["detail"] else "")
    out += columns([["What", f"{where(k)} on {machine}"],
                    ["Cost", f"{amount(m['value'], 'B') if m['unit'] == 'B' else num(m['value']) + ' ' + text(m['unit'])} ({text(m['name'])}; {spread}{count}{m['source']})"],
                    ["Limit", limit_text(rec)],
                    ["Inputs", (given or "none") + (" (made up by the tool)" if rec["workload"]["generated"] else "")]])
    if m["unit"] != "B":                                         # a recording of memory says nothing about time
        out += ["", bold("Where the time went")]
        rows = [[c["id"], part(c["share"]), "#" * round(c["share"] * 20), c["source"],
                 (f"{text(c['detail'])}: " if c.get("detail") else "") + text(c["evidence"])] for c in sorted(rec["causes"], key=lambda c: -c["share"])]
        known = [f"{text(r['name'])} {part(r['share'])}" for r in rec.get("device_time") or [] if r["cause"] is None and r["share"] >= 0.005]
        out += columns(rows + [["unexplained", part(rec["unexplained"]), "#" * round(rec["unexplained"] * 20), "",
                                ("no evidence says why: " + ", ".join(known) if known else "no evidence says where this went") if rec["unexplained"] else ""]], right=(1,))
    if rec.get("device_time"):
        out += ["", bold("What the accelerator did")] + device_lines(rec["device_time"])
    if rec["lines"]:
        out += ["", bold("Costliest lines")]
        out += columns([[f"{text(Path(str(l['file'])).name)}:{l['line']}", part(l["share"]), ", ".join(names_of(l["causes"])[:2]), l["source"], source_line(k, l)]
                        for l in sorted(rec["lines"], key=lambda l: -l["share"])[:5]], right=(1,))
    if rec.get("operations"):
        out += ["", bold("What it waited for and called")] + operation_lines(rec["operations"])
    if rec.get("memory"):
        import flames
        got = flames.memory(k)
        if got:
            out += ["", *flames.lines_text(got, bold)]
    if rec.get("energy"):
        out += ["", bold("Energy")] + [x for said in energy.said(rec["energy"]) for x in wrap(said, "  ")] + energy_lines(k)
    if rec.get("overheads"):
        out += ["", bold("Overhead, one by one")] + overhead_lines(rec["overheads"])
    if rec.get("stages"):
        out += ["", bold("Stages")] + stage_lines(rec["stages"])
    if rec.get("counters"):
        out += ["", bold("Counters")] + counter_lines(rec["counters"])
    if rec.get("series"):
        out += ["", bold("Over time")] + series_lines(rec["series"])
    if len(rec["units"]) > 1:
        out += ["", bold("Units")] + unit_lines(rec["units"])
    if rec["advice"]:
        out += ["", bold("What to try")]
        for i, a in enumerate(rec["advice"], 1):
            p = a["predicted"]
            out += wrap(f"{a['try']} [{a['cause']}]", f"  {i}. ")
            most = f"Saves at most {a['at_most']:.0%} of the time." if a.get("at_most") is not None else ""
            out += wrap(f"Predicted: {times(p['low'])} to {times(p['high'])} the cost now, not yet tried." if p else most or "No prediction of the gain.", "     ")
            out += wrap(a["why"], "     ") if a["why"] else []
    if rec["caveats"]:
        out += ["", bold("Keep in mind")] + [x for c in rec["caveats"] if c != new for x in wrap(c, "  - ")]
    if k.get("file_sha256") and sha(k["request"].get("file") or "") != k["file_sha256"]:
        out += ["", "The file has changed since this ran, or is gone."]
    look = closer(k)
    if look:
        out += ["", bold("Look closer")] + [x for c in look for x in wrap(f"{text(c['text'])}:", "  ") + [f"    {pasteable(text(c['command']), False)}"]]
    if k["id"] and flame_file(k["id"]).is_file():
        import flames
        with contextlib.suppress(Refused):          # a file of paths that can't be read costs the paths, not the answer
            f = flame_of(k)
            out += ["", bold("By path of calls"), *wrap(f"--width can be {', '.join(w['id'] for w in f['widths'])}:", "  "), f"    {pasteable(PROG, False)} flame {k['id']} --width {flames.chosen(f)['id']}"]
    more = [f"{len(rec[n])} {n if len(rec[n]) > 1 else n[:-1]}" for n in ("moves", "spans") if rec[n]]
    out += ["", (f"Saved as {k['id']}." if k["id"] else "Not saved.") + (f" It also holds {' and '.join(more)}: add --json." if more else "")]
    return "\n".join(out)


def depth_text(d, bold=lambda s: s) -> str:
    """How deep it goes for one processor: the sentence, each way in with what it can't say, and the next step."""
    out = [bold(x) for x in wrap(d["says"])]
    if d["what"] and d["known"]:
        out += wrap(f"It is {d['what']}." if d["what"].startswith(("a ", "an ", "Apple's")) else f"Read by: {d['what']}.")
    for w in d["ways"]:
        out += [""] + [bold(x) for x in wrap(f"Depth {w['depth']}, {depths.DEPTHS[w['depth']]} (--on {w['backend']}): {depths.STATES[w['state']]}")]
        out += columns([[k, text(w[v])] for k, v in (("needs", "needs"), ("says", "can"), ("not", "cannot")) if w.get(v)])
        out += wrap(w["do"], "  do  ")
    if d["inside"]:
        out += [""] + wrap("Depth 5, " + depths.DEPTHS[5] + ": " + "; ".join(f"{c['name']}, {c['facts']} facts: `{PROG} chips {c['id']}`" for c in d["inside"][:4]))
    out += [""] + [x for n in d["notes"] for x in wrap(n, "  - ")]
    return "\n".join(out + [bold("To go deeper")] + wrap(d["next"], "  "))


def compare_text(d, a, b, bold=lambda s: s) -> str:
    r, ma, mb = d["cost_ratio"], d["before"], d["after"]
    if ma["unit"] == "instructions":
        said = f"Whether {where(b)} is faster isn't known. It ran {times(r['value'])} the instructions." if r["value"] else f"Whether {where(b)} is faster isn't known."
    elif ma["name"].startswith(FIXED):
        said = f"How {where(b)} spent the time that was watched, before and after. Which is faster isn't known."
    elif d["verdict"] == "unclear":
        said = f"No clear difference for {where(b)}: " + ("the two runs' spreads overlap." if min(ma["samples"], mb["samples"]) > 1 else f"{times(r['value'])} the cost, from too few runs to know the noise." if r["value"] else "the cost is too small.")
    else:
        said = f"{where(b)} is {d['verdict']}: {times(r['value'])} the cost, between {times(r['low'])} and {times(r['high'])}."
    unit = text(ma["unit"])
    rows = [["", "before", "after", "change", ""], ["cost", num(ma["value"]), num(mb["value"]), f"{mb['value'] - ma['value']:+.3g}", f"{unit}, {d['source']}"]]
    rows += [["  " + ("this profiler" if c["id"] == "profiler" else c["id"]), num(c["before"]), num(c["after"]), f"{c['after'] - c['before']:+.3g}", ""] for c in d["causes"]]
    e = d["energy"]
    if e and e["ratio"]:
        x, y = e["before"], e["after"]
        rows.append(["energy", energy.amount(x["value"]), energy.amount(y["value"]), times(e["ratio"]["value"]), energy.SAY[x["source"]]])
        said += {"less": " It uses less energy.", "more": " It uses more energy.", "unclear": f" {e['why']}"}[e["verdict"]]
    elif e:
        said += f" {e['why']}"
    return "\n".join([bold(x) for x in wrap(said)] + [""] + columns(rows, right=(1, 2, 3)) + [""] + [x for n in d["notes"] for x in wrap(n, "  - ")]
                     + [f"Compared {a['id']} with {b['id']}."])


def found(path=None, labels=None, **how):
    """The saved answers that fit, the newest first. With a search it comes from the history's index (perf/always/store.py)."""
    if not any(how.values()) and not labels:
        yield from saved(path)
        return
    from always import store
    if labels:                      # only recorded runs have those
        return
    with store.Store() as s:
        ids = s.answers(read, folder(), file=str(Path(path).resolve()) if path else None, **how)
    for i in ids:
        k = read(folder() / f"{i}.json")
        if k:
            yield k


def history_rows(path=None, limit=20, **how) -> list[dict]:
    import attempts
    out = []
    for k in found(path, **how):
        if len(out) >= limit:
            break
        r = k["record"]
        out.append({"id": k["id"], "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(k["when"])), "file": k["request"].get("file"),
                    "command": k["request"].get("command"), "title": where(k), "function": r["subject"]["function"], "backend": r["backend"], "target": r["target"]["name"], "cost": r["metric"]["value"],
                    "unit": r["metric"]["unit"], "source": r["metric"]["source"], "main_cause": max(attempts.fixable(r)["causes"], key=lambda c: c["share"], default={"id": None})["id"], "answer": r["answer"]})
    return out


# --- the command ---

def split(what) -> tuple[Path, str | None]:
    """FILE[:FUNCTION]. A function may hold colons itself, and so may a file that exists."""
    if Path(what).is_file():
        return Path(what), None
    for m in re.finditer(":", what):
        if Path(what[:m.start()]).is_file():
            return Path(what[:m.start()]), what[m.end():] or None
    file = what.split(":")[0]
    raise Refused(f"{file} is a folder. Name a file in it." if Path(file).is_dir() else f"There is no file {file} in {Path.cwd()}. Check the path.")


def setting(s) -> tuple[str, object]:
    """name=value, where a value is a number, true, false or a word."""
    name, eq, v = s.partition("=")
    if not eq or not name.strip() or not v:
        raise argparse.ArgumentTypeError(f"{s!r} should be name=value, such as n=4096")
    for kind in (int, float):
        with contextlib.suppress(ValueError):
            return name.strip(), kind(v)
    return name.strip(), {"true": True, "false": False}.get(v, v)


def ask_person(row) -> bool:
    """A yes typed at a terminal. There is no option for it, so no script or agent can say it by passing an argument."""
    if not (sys.stdin and sys.stdin.isatty() and sys.stderr.isatty()):
        return False
    print(f"{row['title']} costs money: {row['cost']}. Run it? [y/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def as_program(what, on=None) -> list | None:
    """The command that runs a file which is a program and not a function to look into: a Python file, for example, or something built. None for all others."""
    try:
        path, function = split(what)
    except Refused:                     # said by whoever needs the file, after what is wrong with the options
        return None
    suffix = path.suffix.lower()
    by = RUN_BY.get(suffix)
    if not by and (suffix or not os.access(path, os.X_OK)):
        return None
    rows = hardware(suffix=suffix)
    if any(suffix and suffix in r["suffixes"] for r in rows) or on and not next((r["default"] for r in rows if r["name"] == on), False):
        return None
    if function:
        raise Refused(f"{path.name} is explained as a whole program, and the answer names its functions and lines: `{PROG} why {shlex.quote(str(path))}`")
    return [by, str(path)] if by else [str(path) if "/" in str(path) else f"./{path}"]


def why(args, bold):
    if args.watch is not None and args.pid is None:
        raise Refused(f"--for goes with --pid: {PROG} why --pid NUMBER --for 10")
    if args.pid is not None:
        if args.run is not None or args.what or args.last or args.id or args.set or args.window or args.once or args.stop_after or args.target or args.threads:
            raise Refused(f"--pid looks at a program that runs already, so it goes with --for and --on only: {PROG} why --pid {args.pid} --for 10")
        with quiet():
            row = choose_for_program(args.on or "cpu")
            k = explain(row, None, command=[f"process {args.pid}"], attach=(args.pid, args.watch or 5.0))
        show(args, k, bold)
        return 0
    if args.what and args.run is None and not (args.last or args.id):
        with quiet():
            args.run = as_program(args.what, args.on)
        if args.run:
            if args.set:
                raise Refused(f"--set goes with a function. To give a program arguments: `{PROG} why --run {shlex.join(args.run)} ARGUMENTS`")
            args.what = None
    if args.run is not None:
        if not args.run or args.what or args.last or args.id or args.set:
            raise Refused(f"Give --run last, with the command after it: `{PROG} why --run ./program ARGUMENTS`")
        found = shutil.which(args.run[0])
        if not found:
            file = Path(args.run[0])
            by = RUN_BY.get(file.suffix.lower()) or "" if file.is_file() else None
            raise Refused(f"There is no program {args.run[0]} here. " + ("Check the name." if by is None else f"The file is: `{PROG} why --run {shlex.join([by, *args.run]) if by else shlex.join(['./' + args.run[0], *args.run[1:]])}`"))
        with quiet():
            row = choose_for_program(args.on)
        if args.once and not row["once"]:
            raise Refused(f"{row['title']} doesn't promise to start a program only once, so --once is refused. Nothing was run.")
        if args.stop_after and not args.window:
            raise Refused("--stop-after goes with --window A:B. Nothing was run.")
        if not args.kept and row["runs"] == 2 and not args.once and not args.window:
            print(pasteable(f"Starting {shlex.join(args.run)} twice, once alone and once watched. With --once before --run it starts one time.", False), file=sys.stderr)
        yes = bool(row["cost"]) and not args.json and not args.kept and ask_person(row)
        running = []
        with quiet():
            k = explain(row, found, None, args.target, args.threads, None, yes, args.run, args.once, window=args.window, running=running, flags=args.flags, record_anyway=args.record)
        if running:
            show(args, k, bold)
            code = wait_for(running[0], args.stop_after)
            return 0 if args.kept else code            # whoever asked for the id reads our code as ours, not the program's
    elif args.window or args.stop_after:
        raise Refused(f"--window goes with a whole program, before --run: {PROG} why --on HARDWARE --window 60:90 --run ./program its arguments")
    elif args.once:
        raise Refused(f"--once goes with a whole program, before --run: `{PROG} why --once --run ./program ARGUMENTS`")
    elif args.last or args.id:
        if args.last and args.what:
            path, _ = split(args.what)
            k = next(saved(path), None)
            if not k:
                raise Refused(f"Nothing is saved for {path}. Run it: `{PROG} why {args.what}`")
        else:
            k = find(args.id or "last")
    else:
        if not args.what:
            raise Refused(f"Name a file: `{PROG} why FILE:FUNCTION` Or --last for the newest answer.")
        path, function = split(args.what)
        with quiet():
            row = choose(path, args.on)
        yes = bool(row["cost"]) and not args.json and not args.kept and ask_person(row)
        with quiet():
            k = explain(row, path, function, args.target, args.threads, dict(args.set or []), yes, flags=args.flags, record_anyway=args.record)
    show(args, k, bold)
    ran = not (args.last or args.id or args.kept)           # reading an old answer works whatever the program did, and so does handing one on
    return int(ran and bool(k["record"].get("failed")))


def show(args, k, bold):
    print(json.dumps(k) if args.kept else json.dumps(k["record"], indent=1) if args.json else answer_text(k, bold), flush=True)


def wait_for(proc, stop) -> int:
    """The program goes on after its window. It is the person's: stay with it until it ends, or end it when they asked for that."""
    if proc.poll() is not None:
        return proc.returncode if not stop else 0
    if stop:
        proc.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(10)
        if proc.poll() is None:
            print("The program was asked to stop and is still running. Press Ctrl-C to leave it to end by itself.", file=sys.stderr, flush=True)
    else:
        print("\nThe program is still running, with nothing being recorded. This waits for its end; Ctrl-C stops it.", file=sys.stderr, flush=True)
    try:
        code = proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        raise
    return 0 if stop else code


def a_pid(s) -> int:
    if not s.isdecimal() or not 1 < int(s) < 1 << 31:
        raise argparse.ArgumentTypeError(f"{s!r} should be the number of a process, as ps or Activity Monitor shows it")
    return int(s)


def some_seconds(s) -> float:
    with contextlib.suppress(ValueError):
        if 1 <= float(s) <= 300:
            return float(s)
    raise argparse.ArgumentTypeError(f"{s!r} should be a number of seconds from 1 to 300")


def a_window(s) -> tuple:
    """A:B, in seconds from the start of the program."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?):(\d+(?:\.\d+)?)", s)
    if not m or not 0.1 <= float(m[2]) - float(m[1]) <= 300:
        raise argparse.ArgumentTypeError(f"{s!r} should be two times in seconds after the start, at most 300 apart, such as 60:90")
    return float(m[1]), float(m[2])


def main(argv=None):
    ap = argparse.ArgumentParser(prog="explorer.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="verb", required=True)
    w = sub.add_parser("why", help="run a function and say what limits it")
    w.add_argument("what", nargs="?", metavar="FILE[:FUNCTION]")
    w.add_argument("--on", metavar="BACKEND", help="the hardware, when more than one takes the file")
    w.add_argument("--target", metavar="ID", help="a chip or build from `hardware`")
    w.add_argument("--threads", type=int, metavar="N", help="how many run in parallel; the program decides when left out")
    w.add_argument("--set", action="append", type=setting, metavar="name=value", help="an argument's value, or an array's length (repeatable)")
    w.add_argument("--flags", metavar="FLAGS", help="for a C or C++ file: the compiler's flags, such as --flags='-O2 -std=c++17 -Iinclude'. They come after those of the project's compile_commands.json, if it has one")
    w.add_argument("--record", action="store_true", help="for a C or C++ function: record the counters also when nothing is left for them to explain")
    w.add_argument("--json", action="store_true", help="the whole record (perf/FORMAT.md)")
    w.add_argument("--last", action="store_true", help="the newest saved answer, for FILE if one is named; runs nothing")
    w.add_argument("--id", help="a saved answer from `history`; runs nothing")
    w.add_argument("--run", nargs=argparse.REMAINDER, metavar="COMMAND", help="a whole program and its arguments, run as it is. Some hardware runs your program twice: see --once. Must come last")
    w.add_argument("--once", action="store_true", help="with --run: start the program one time only. Without it, it can be started twice: use this for anything that sends, writes, "
                   "deletes or charges. The time without the profiler is then not known")
    w.add_argument("--window", type=a_window, metavar="A:B", help="with --run: record only from A to B seconds after the start, such as 60:90, of a run of any length. It starts one time, and "
                   "goes on after the window until it ends by itself")
    w.add_argument("--stop-after", action="store_true", help="with --window: stop the program when the window has been recorded")
    w.add_argument("--pid", type=a_pid, metavar="NUMBER", help="a program of yours that is running already: look at it from outside for some seconds and leave it running")
    w.add_argument("--for", dest="watch", type=some_seconds, metavar="SECONDS", help="with --pid: how long to look, 5 when left out, at most 300")
    w.add_argument("--kept", action="store_true", help=argparse.SUPPRESS)       # the record with its id, for mcp.py
    h = sub.add_parser("history", help="saved answers, the newest first")
    h.add_argument("file", nargs="?")
    h.add_argument("-n", type=int, default=20, help="how many (20)")
    h.add_argument("--json", action="store_true")
    c = sub.add_parser("compare", help="two saved answers for the same work")
    c.add_argument("ids", nargs="*", metavar="A B", help="ids from `history`, or `last`; the last two of one function when left out")
    c.add_argument("--json", action="store_true")
    r = sub.add_parser("hardware", help="what can be explained here")
    r.add_argument("name", nargs="*", metavar="NAME", help="any processor, known or not: how deep this goes for it, and the next step")
    r.add_argument("--json", action="store_true")
    import attempts
    import flames
    import query
    from always import commands
    attempts.add(sub)
    flames.add(sub)
    query.add(sub)
    commands.add(sub, h, c)
    args = ap.parse_args(argv)
    colour = sys.stdout.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"

    def bold(s):
        return f"\x1b[1m{s}\x1b[0m" if colour else s

    def stop(*_):
        raise KeyboardInterrupt
    with contextlib.suppress(ValueError):       # not the main thread
        signal.signal(signal.SIGTERM, stop)     # so a backend's own programs are stopped too
    try:
        if args.verb == "why":
            return why(args, bold)
        if args.verb == "history":
            done = commands.history(args, bold)
            if done is not None:
                return done
            rows = history_rows(args.file, args.n, **commands.how(args), function=args.function)
            if args.json:
                print(json.dumps(rows, indent=1))
            elif not rows:
                print(f"Nothing is saved{f' for {args.file}' if args.file else ' yet'}. Start with: {pasteable(PROG, False)} why FILE:FUNCTION")
            else:
                print("\n".join(columns([[x["id"], x["title"], text(x["backend"]), f"{num(x['cost'])} {text(x['unit'])}",
                                          x["source"], x["main_cause"] or "unexplained"] for x in rows], right=(3,))))
            return 0
        if args.verb in commands.VERBS:
            return commands.main(args, bold)
        if args.verb == "compare":
            done = commands.compare(args, bold)
            if done is not None:
                return done
            if len(args.ids) not in (0, 2):
                raise Refused(f"Name two records, or none for the last two. `{PROG} history` lists them.")
            a, b = map(find, args.ids) if args.ids else last_two()
            d = compare(a, b)
            print(json.dumps(d, indent=1) if args.json else compare_text(d, a, b, bold))
            return 0
        if args.verb == "flame":
            return flames.main(args, bold)
        if args.verb == "query":
            return query.main(args, bold)
        if args.verb in attempts.VERBS:
            return attempts.main(args, bold)
        if args.name:
            with quiet():
                try:
                    d = depths.look(" ".join(args.name))
                except ValueError as err:
                    raise Refused(str(err)) from None
            print(json.dumps(d, indent=1) if args.json else depth_text(d, bold))
            return 0
        with quiet():
            rows = hardware()
        if args.json:
            print(json.dumps(rows, indent=1))
        elif not rows:
            print("There is no hardware in perf/backends yet. perf/ADDING_HARDWARE.md says how to add one.")
        for x in [] if args.json else rows:
            print("\n".join(wrap(f"{x['name']}: {x['title']}. {'Ready' if x['ready'] else 'Not ready'}{'.' if x['ready'] and not x['cost'] else ''}"
                                 + (f", but it costs money: {x['cost']}." if x["ready"] and x["cost"] else "") + (f" {x['why']} {x['setup']}" if not x["ready"] else ""), "", "  ")))
            print("\n".join(columns([["takes", ", or ".join([" ".join(x["suffixes"])] * bool(x["suffixes"]) + [f"{' '.join(x['asked'])} with --on {x['name']}"] * bool(x["asked"]) + ["any program with --run" + (" (runs it twice, or one time with --once)" if x["runs"] == 2 else "")] * x["programs"])]]
                                    + [[s, ", ".join(y["name"] for y in x["languages"] if y["state"] == s)] for s in backends.STATES if any(y["state"] == s for y in x["languages"])]
                                    + [[f"depth {y['depth']}", f"{y['can']} ({depths.STATES[y['state']]})"] for y in x["depths"]] + [["target", f"{t['id']}  {t['name']} ({t['source']})"] for t in x["targets"]])))
        if not args.json:
            print(f"\nAny other processor, known here or not: {pasteable(PROG, False)} hardware NAME says how deep this goes for it and what to do next.")
        return 0
    except (Refused, commands.S.Refused) as err:
        print("\n".join(wrap(str(err))), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    import cli      # by its name, so that attempts.py and this are one module and not two
    raise SystemExit(cli.main())
