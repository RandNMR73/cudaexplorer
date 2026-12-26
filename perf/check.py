"""What a backend still needs, and its grade.

    python3 perf/check.py                 every backend, one line each
    python3 perf/check.py NAME            is it complete, and does all of it load? Runs nothing heavy
    python3 perf/check.py NAME --grade    run its planted programs and grade it (perf/FORMAT.md)
    python3 perf/check.py NAME --grade --answers FILE [--save FILE]
                                          grade it with other programs: FILE is written like cases.json and lies beside them
    python3 perf/check.py --new NAME      start a new one from a template
"""
from __future__ import annotations

import argparse
import ast
import importlib
import inspect
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backends  # noqa: E402
import depths  # noqa: E402
import record  # noqa: E402

TEMPLATE = '''"""{name}: explain why a program is slow on this hardware. See perf/ADDING_HARDWARE.md."""
from backends import Ready, Request

TITLE = "{name}"
SUFFIXES = ()           # the files it takes, such as (".cu",)
# DEPTHS = [...]        # how deep it goes, for which processors: "How deep it goes" in perf/ADDING_HARDWARE.md


def ready() -> Ready:
    """Can it run on this computer now? Quick, and it must not start, install or bill anything."""
    return Ready(False, "It isn't written yet.")


def targets() -> list[dict]:
    """The machines or chips it can explain: [{{"id", "name", "source"}}], the usual one first."""
    return []


def why(request: Request) -> dict:
    """Run it and return a record (perf/FORMAT.md)."""
    raise NotImplementedError
'''


def cases(name):
    f = backends.HERE / name / "planted" / "cases.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []


def unusable(mod) -> list[str]:
    """What backend.py imports from its own folder that doesn't load, and what it uses there that doesn't exist. Those imports are often inside
    functions, so loading backend.py proves nothing about them. A package that isn't installed is ready()'s to say, not a fault here."""
    start = Path(mod.__file__)
    folder, todo, done, out = start.parent, [start], set(), []
    while todo:
        file = todo.pop()
        if file in done:
            continue
        done.add(file)
        try:
            tree = ast.parse(file.read_text(encoding="utf-8"))
        except SyntaxError as err:
            out.append(f"{file.name} doesn't load: SyntaxError: {err}")
            continue
        wants, aliases = [], {}                     # (module, the name taken from it or None), and what this file calls each module
        for x in ast.walk(tree):
            if isinstance(x, ast.Import):
                for a in x.names:
                    wants.append((a.name, None))
                    aliases[a.asname or a.name] = a.name
            elif isinstance(x, ast.ImportFrom) and x.level < 2:
                for a in x.names:
                    whole = x.level and not x.module
                    wants.append((a.name, None) if whole else (x.module, a.name))
                    if whole:
                        aliases[a.asname or a.name] = a.name
        own = {n for n, _ in wants if (folder / f"{n}.py").is_file() and folder / f"{n}.py" != start}
        loaded = {}
        for n in sorted(own):
            todo.append(folder / f"{n}.py")
            try:
                relative = any(isinstance(x, ast.ImportFrom) and x.level == 1 and (x.module == n or not x.module and n in {a.name for a in x.names}) for x in ast.walk(tree))
                loaded[n] = importlib.import_module(f".{n}", mod.__name__) if relative else importlib.import_module(n)
            except ModuleNotFoundError as err:
                if (folder / f"{(err.name or '').split('.')[-1]}.py").is_file():
                    out.append(f"{n}.py doesn't load: {type(err).__name__}: {err}")
            except Exception as err:  # noqa: BLE001 - report it, whatever it is
                out.append(f"{n}.py doesn't load: {type(err).__name__}: {err}")
        uses = {(n, a) for n, a in wants if a and a != "*"}
        taken = {x.id for x in ast.walk(tree) if isinstance(x, ast.Name) and not isinstance(x.ctx, ast.Load)} | {x.arg for x in ast.walk(tree) if isinstance(x, ast.arg)}
        uses |= {(aliases[x.value.id], x.attr) for x in ast.walk(tree) if isinstance(x, ast.Attribute) and isinstance(x.ctx, ast.Load)
                 and isinstance(x.value, ast.Name) and x.value.id in aliases and x.value.id not in taken}
        out += [f"{file.name} uses {n}.{a}, which doesn't exist" for n, a in sorted(uses) if n in loaded and not hasattr(loaded[n], a)]
    return sorted(set(out))


def missing(name) -> list[str]:
    """What stops a backend from being complete, in words."""
    try:
        mod = backends.load(name)
    except Exception as err:  # noqa: BLE001 - report it, whatever it is
        return [f"backend.py doesn't load: {type(err).__name__}: {err}"]
    out = []
    for attr, want in backends.NEEDS.items():
        got = getattr(mod, attr, None)
        if isinstance(want, str):
            if not callable(got):
                out.append(f"{attr}{want} is missing")
            elif len(inspect.signature(got).parameters) != (want != "()"):
                out.append(f"{attr} must be {attr}{want}")
        elif not isinstance(got, want) or not got and not (attr == "SUFFIXES" and getattr(mod, "ASKED", ())):
            out.append(f"{attr} is missing or empty")
    if not out:
        if not isinstance(mod.ready(), backends.Ready):
            out.append("ready() must return a Ready")
        for t in mod.targets():
            if t.get("source") not in record.SOURCES or not t.get("id") or not t.get("name"):
                out.append(f"targets(): {t} needs id, name and a source from FORMAT.md")
        if not mod.targets():
            out.append("targets() is empty")
        try:
            backends.languages(mod)
        except (KeyError, TypeError, ValueError) as err:
            out.append(str(err))
        if not hasattr(mod, "DEPTHS"):
            out.append("DEPTHS is missing, so `explorer.py hardware NAME` can't say how deep it goes: see perf/ADDING_HARDWARE.md")
        out += depths.unbacked(name)
    out += unusable(mod)
    rows = cases(name)
    folder = backends.HERE / name / "planted"
    for c in rows:
        for k in ("file", "cause", "held_out"):
            if k not in c:
                out.append(f"planted/cases.json: {c.get('file', c)} has no {k}")
        if c.get("cause") is not None and c.get("cause") not in record.CAUSES:
            out.append(f"planted/cases.json: {c['cause']} is not a cause")
        if c.get("cause") not in (None, "compute") and not c.get("fixed"):
            out.append(f"planted/{c.get('file')} has no fixed version to prove the advice with")
        for k in ("file", "fixed"):
            if c.get(k) and not (folder / c[k]).exists():
                out.append(f"planted/{c[k]} doesn't exist")
    held = [c for c in rows if c.get("held_out")]
    if len(rows) < 10 or len(held) < 5 or not any(c.get("cause") == "compute" for c in held):
        out.append(f"planted programs: {len(rows)} with {len(held)} held out; it needs 10 or more, 5 held out, and a healthy one among those")
    return out


def answers(file) -> list[dict]:
    """Programs and their expected causes from a file outside the backend. All are held out unless a row says otherwise. Raises SystemExit with everything that is wrong,
    before anything has run."""
    file, bad = Path(file), []
    try:
        rows = json.loads(file.read_text(encoding="utf-8"))
        rows = rows if isinstance(rows, list) and rows and all(isinstance(c, dict) for c in rows) else None
    except (OSError, ValueError) as err:
        raise SystemExit(f"{file.name} can't be read: {err}") from err
    if rows is None:
        raise SystemExit(f"{file.name} must be a list of rows like those in planted/cases.json, and not empty.")
    for i, c in enumerate(rows, 1):
        c.setdefault("held_out", True)
        if c.get("cause") not in record.CAUSES:
            bad.append(f"row {i}: {c.get('cause')} is not a cause. There are: {', '.join(sorted(record.CAUSES))}")
        bad += [f"row {i}: there is no {k} {c.get(k)}" for k in ("file", "fixed") if (k == "file" or c.get(k)) and not (file.parent / str(c.get(k))).is_file()]
        if c.get("cause") != "compute" and not c.get("fixed"):
            bad.append(f"row {i}: no fixed version, so its proof counts as failed")
    if bad:
        raise SystemExit("\n".join(bad))
    return rows


def grade(name, only=None, say=print, may_spend=False, answered=None, save=None) -> dict:
    """Run the planted programs, or those of the file `answered`. The grade counts the held-out ones only. `may_spend` is a person's yes to the backend's cost.
    `save` is a file that holds what is known after each program, so that a run that is stopped keeps its rows."""
    folder = Path(answered).resolve().parent if answered else backends.HERE / name / "planted"
    rows, listed = [], answers(answered) if answered else cases(name)
    for c in listed:
        if only and c["file"] not in only:
            continue
        t0 = time.perf_counter()
        row = {"file": c["file"], "want": c["cause"], "held_out": c["held_out"], "got": None, "unexplained": None, "error": None}
        try:
            request = backends.planted(folder, c)
            request.may_spend = may_spend
            rec = backends.why(request, name)
            row.update(got=record.main_cause(rec), unexplained=rec["unexplained"], cost=rec["metric"]["value"], digest=rec["subject"]["digest"],
                       predicted=next((a["predicted"] for a in rec["advice"] if a["cause"] == c["cause"]), None))
            row["seconds"] = round(time.perf_counter() - t0, 2)
            if c.get("fixed"):
                row["proof"] = backends.load(name).prove(folder / c["file"], folder / c["fixed"], c) if hasattr(backends.load(name), "prove") else None
        except Exception as err:  # noqa: BLE001 - a failure is a wrong answer, not a crash
            row["error"] = f"{type(err).__name__}: {err}"[:300]
        row.setdefault("seconds", round(time.perf_counter() - t0, 2))
        ok = row["got"] == row["want"] and not row["error"]
        say(f"{'ok ' if ok else 'NO '} {'held ' if c['held_out'] else 'tuned'} {c['file']:<28} want {row['want']:<11} got {str(row['got']):<11} "
            f"unexplained {'-' if row['unexplained'] is None else format(row['unexplained'], '.0%'):<5} {row['seconds']} s {row['error'] or ''}")
        if row.get("proof"):
            p, a = row["proof"], row.get("predicted")
            say(f"      fixed: {p['ratio']:.3f} of the cost ({p['low']:.3f} to {p['high']:.3f}), predicted {a['low']} to {a['high']}" if a else f"      fixed: {p['ratio']:.3f} of the cost, with no prediction for {c['cause']}")
        rows.append(row)
        if save:
            Path(save).write_text(json.dumps({"backend": name, "of": len(listed), "rows": rows}, indent=1), encoding="utf-8")
    held = [r for r in rows if r["held_out"]]
    good = [r for r in held if r["got"] == r["want"] and not r["error"]]
    sick = [r for r in held if r["want"] != "compute"]

    def proven(r):
        p, a = r.get("proof"), r.get("predicted")
        return bool(p and a and p["high"] < 1 and a["low"] <= p["ratio"] <= a["high"])
    checks = {
        "right main cause": (bool(held) and len(good) >= 0.9 * len(held) and all(r in good for r in held if r["want"] == "compute"), f"{len(good)} of {len(held)}"),
        "time explained": (bool(held) and all(r["unexplained"] is not None and r["unexplained"] <= 0.05 for r in held),
                           f"{sum(r['unexplained'] is not None and r['unexplained'] <= 0.05 for r in held)} of {len(held)} at 95% or more"),
        "first answer": (bool(held) and not any(r["error"] for r in held) and max(r["seconds"] for r in held) < 10, f"slowest {max((r['seconds'] for r in held), default=0)} s"),
        "proof": (bool(sick) and all(map(proven, sick)), f"{sum(map(proven, sick))} of {len(sick)} fixes won inside the predicted range"),
    }
    return {"backend": name, "rows": rows, "checks": {k: {"ok": v[0], "detail": v[1]} for k, v in checks.items()}}


def new(name) -> Path:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise SystemExit("A backend's name is lower-case letters, digits and _, starting with a letter.")
    d = backends.HERE / name
    if d.exists():
        raise SystemExit(f"{d} is already there.")
    (d / "planted").mkdir(parents=True)
    (d / "backend.py").write_text(TEMPLATE.format(name=name), encoding="utf-8")
    (d / "planted" / "cases.json").write_text("[]\n", encoding="utf-8")
    return d


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", nargs="?")
    ap.add_argument("--grade", action="store_true")
    ap.add_argument("--only", action="append", help="one planted file (repeatable); such a run isn't a grade")
    ap.add_argument("--answers", metavar="FILE", help="with --grade: a file like cases.json, beside its programs, instead of the backend's own")
    ap.add_argument("--save", metavar="FILE", help="with --grade: write what is known as JSON after each program")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--new", metavar="NAME")
    a = ap.parse_args(argv)
    if a.new:
        print(f"Made {new(a.new)}. Next: python3 perf/check.py {a.new}")
        return 0
    if (a.answers or a.save) and not (a.name and a.grade):
        ap.error("--answers and --save go with NAME --grade")
    if a.name and a.grade:
        state, yes = backends.load(a.name).ready(), False
        if state.cost:
            from cli import ask_person
            cost = f"for each of the {len(answers(a.answers) if a.answers else cases(a.name))} planted programs and again to prove its fix, {state.cost}"
            yes = ask_person({"title": backends.load(a.name).TITLE, "cost": cost})
            if not yes:
                print(f"{a.name} costs money: {cost}. Nothing was run. A person has to agree at a terminal.", file=sys.stderr)
                return 2
        got = grade(a.name, a.only, say=(lambda *_: None) if a.json else (lambda s: print(s, flush=True)), may_spend=yes, answered=a.answers, save=a.save)
        if a.save:
            Path(a.save).write_text(json.dumps(got, indent=1), encoding="utf-8")
        if a.json:
            print(json.dumps(got, indent=1))
        else:
            for k, v in got["checks"].items():
                print(f"{'pass' if v['ok'] else 'FAIL'}  {k}: {v['detail']}")
        return 0 if all(v["ok"] for v in got["checks"].values()) and not a.only else 1
    bad = False
    for n in [a.name] if a.name else backends.names():
        gone = missing(n)
        bad |= bool(gone)
        print(f"{n}: " + ("complete" if not gone else f"{len(gone)} thing{'s' if len(gone) > 1 else ''} missing"))
        for g in gone if a.name else []:
            print("  -", g)
    return int(bad)


if __name__ == "__main__":
    raise SystemExit(main())
