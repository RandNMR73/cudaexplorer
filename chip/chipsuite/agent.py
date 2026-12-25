"""What the agent tools of the suite do (tools.json has their descriptions; perf/mcp.py offers them, and `explorer.py chip agent NAME` on the command line).
Every answer is small: a summary, and the places to ask for the rest."""
from __future__ import annotations

import csv
import json
import re
import signal
import sys
from pathlib import Path

from . import Refused, folder, jobs, past, stages

TOOLS = {t["name"]: t for t in json.loads((Path(__file__).with_name("tools.json")).read_text(encoding="utf-8"))["tools"]}
KINDS = {"boolean": bool, "string": str, "integer": int, "object": dict}
ROOM = 7000                                                             # characters of text in one answer
MOST_JSON = 150_000_000


def call(name, args) -> dict:
    if name not in TOOLS:
        raise Refused(f"There is no tool {name}. There are: {', '.join(TOOLS)}.")
    schema = TOOLS[name]["inputSchema"]
    if not isinstance(args, dict):
        raise Refused("The arguments must be a JSON object.")
    for k, v in args.items():
        p = schema["properties"].get(k)
        if not p:
            raise Refused(f"There is no argument {k}. There are: {', '.join(schema['properties'])}.")
        if not isinstance(v, KINDS[p["type"]]) or isinstance(v, bool) != (p["type"] == "boolean") or p["type"] == "integer" and not p.get("minimum", v) <= v <= p.get("maximum", v):
            raise Refused(f"{k} must be of type {p['type']}" + (f", {p.get('minimum', 0)} to {p['maximum']}." if "maximum" in p else "."))
    for k in schema["required"]:
        if k not in args:
            raise Refused(f"The argument {k} is needed.")
    return globals()[name](**args)


def design_of(text) -> folder.Folder:
    """A whole path or a name on the list. A relative path would depend on where a server happens to run."""
    if text.startswith(("/", "~")):
        return folder.Folder(text)
    if "/" in text:
        raise Refused(f"Give the design's absolute path, not {text}.")
    return folder.find(text)


def closeups():
    """The paging of the other agent tools."""
    if str(folder.ROOT / "perf") not in sys.path:
        sys.path.append(str(folder.ROOT / "perf"))
    import closeups as there
    return there


def cut(text, most=400) -> str:
    text = str(text)
    return text if len(text) <= most else text[:most] + f" … ({len(text):,} characters)"


# --- designs

def designs(design=None, file=None, offset=0, limit=200) -> dict:
    if design is None:
        if file is not None:
            raise Refused("Give the design that the file is in.")
        return {"designs": [{"name": f.path.name, "title": f.title, "path": str(f.path), **({"comes_with_the_explorer": True} if f.shipped else {})} for f in folder.known()],
                "stages": [staged(s) for s in stages.every()], "new_design": f"python3 {folder.ROOT / 'explorer.py'} chip new FOLDER makes a small one that works; chip add FOLDER puts a folder on this list."}
    f = design_of(design)
    if file is not None:
        got = f.read(file)
        return {"file": file, **lines(enumerate(got["text"].splitlines(), 1), offset, limit), "total_lines": len(got["text"].splitlines())}
    d = f.described()
    listed = f.shipped or f.path in [p.resolve() for p in folder.listed()]
    return {**{k: d[k] for k in ("title", "path", "about", "top", "clock", "reset", "reset_low", "parameters", "testbench", "program", "process", "period_ns", "small", "guessed", "wrong")},
            "files": [{"name": x["name"], "kind": x["kind"], "modules": [m["name"] for m in x["modules"]]} for x in d["files"][:100]], "files_in_all": len(d["files"]),
            "can_be_changed_here": listed and not f.shipped, "stages": [{"id": s.id, **last(stages.kept(f, s.id), s)} for s in stages.every()]}


def staged(s) -> dict:
    d = s.described()
    out = {"id": d["id"], "title": d["title"], "shows": d["shows"], "ready": d["ready"]}
    if not d["ready"]:
        return {**out, "why": d["why"], "get": [t["get"] for t in d["tools"] if not t["path"] and t["get"]]}
    return {**out, "runs_code": d["runs_code"], "proves_not": d["proves_not"],
            "options": {k: f"{o['about']} (default {json.dumps(o['default'])}" + (f"; one of {', '.join(json.dumps(v) if v == '' else str(v) for v in o['values'])})" if o.get("values") else ")") for k, o in d["options"].items()}}


def last(r, s) -> dict:
    if r:
        return {"status": r["status"], "answer": cut(r["answer"]), "run": r.get("run"), "files_changed_since": r["stale"]}
    d = s.described()
    return {"status": "not run yet"} if d["ready"] else {"status": "can't run here", "why": d["why"]}


# --- running

def run_stage(design, stage, options=None, note="", run_code=False, wait=20) -> dict:
    s, f = stages.find(stage), design_of(design)
    if s.get("RUNS_CODE") and not run_code:
        raise Refused(f"{s.get('TITLE')} runs the design's own code on this computer, with the person's rights and without a sandbox. Nothing ran. "
                      "Set run_code to true only if the person wrote that code, or said they trust it and want it run.")
    if len(note) > 300:
        raise Refused("note can have 300 characters.")
    job, gone = None, False

    def leave(*_):                                                      # whoever asked has gone, and never learned the job's id
        nonlocal gone
        gone = True
        if job:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            jobs.stop(job)
            raise SystemExit(1)
    before = signal.signal(signal.SIGTERM, leave)
    try:
        job = jobs.start(stage, f, options, note)
        if gone:
            leave()
        got = jobs.wait(job, wait)
    finally:
        signal.signal(signal.SIGTERM, before)
    return ended(got)


def stage_job(job, stop=False, wait=20) -> dict:
    return ended(jobs.stop(job) if stop else jobs.wait(job, wait))


def ended(got) -> dict:
    if got["state"] == "running":
        return {"job": got["job"], "state": "running", "doing": got["said"], "seconds": got["seconds"], "next": "Call stage_job with this job to wait on or to stop it."}
    if got["state"] == "refused":
        raise Refused(got["error"])
    if got["state"] == "stopped":
        return {"job": got["job"], "state": "stopped", "note": "It was stopped with everything it started. An earlier result, if there is one, is as it was."}
    f = folder.Folder(got["path"])
    r = stages.kept(f, got["stage"])
    if not r or r.get("run") != got["run"]:
        r = past.read(stages.place(f, got["stage"]), got["run"])
        return {"job": got["job"], "state": "done", "run": r["run"], "status": r["status"], "answer": r["answer"], "numbers": r["numbers"][:30], "note": "A newer run has replaced its tables and files."}
    return {"job": got["job"], "state": "done", **brief(f, r), **since_last(f, r)}


def since_last(f, r) -> dict:
    """What the change did, in little, with every run: a loop needs no other call."""
    at = stages.place(f, r["stage"])
    earlier = [n for n in past.numbers_of(at) if n < r["run"]]
    if not earlier:
        return {"since_last": None}
    c = past.compare(past.read(at, earlier[-1]), past.read(at, r["run"]))
    moved = [n for n in c["numbers"] if n["change"]]
    return {"since_last": {"before": {k: v for k, v in c["before"].items() if k in ("run", "status", "note")}, "changed": short(c["changed"]), "numbers": moved[:20], "same_numbers": len(c["numbers"]) - len(moved),
                           "not_compared": len(c["not_compared"]), "new_messages": len(c["messages"]["new"]), "gone_messages": len(c["messages"]["gone"]), "notes": c["notes"]}}


def short(changed) -> dict:
    return {k: v for k, v in {**changed, "files": changed["files"][:20]}.items() if v}


# --- results

def brief(f, r) -> dict:
    """Enough to act on, and where the rest is."""
    count = {k: n for k in stages.LEVELS if (n := sum(m["level"] == k for m in r["messages"]))}
    first = sorted(r["messages"], key=lambda m: stages.LEVELS.index(m["level"]))[:8]
    at = stages.place(f, r["stage"])
    made = [o for o in r["outputs"] if not o.get("drawing")]
    there = closeups()
    return {"design": r["path"], "stage": r["stage"], "run": r.get("run"), "status": r["status"], "answer": cut(r["answer"], 1000), "files_changed_since": r["stale"], "options": r["options"],
            "numbers": r["numbers"][:30], **({"more_numbers": len(r["numbers"]) - 30} if len(r["numbers"]) > 30 else {}), "message_counts": count,
            "messages": [{k: cut(v) if isinstance(v, str) else v for k, v in m.items() if v is not None and k != "inside"} for m in first],
            "tables": [{"part": f"tables/{i}/rows", "title": t["title"], "columns": t["columns"], "rows": len(t["rows"]), "source": t["source"], **({"basis": t["basis"]} if t.get("basis") else {})} for i, t in enumerate(r["tables"][:20])],
            **({"data": there.outline(r["data"]) if isinstance(r["data"], dict) and len(r["data"]) <= 40 else there.size(r["data"])} if r.get("data") else {}),
            "files": [{"file": o["file"], "about": cut(o["about"], 200), "bytes": (at / o["file"]).stat().st_size if (at / o["file"]).is_file() else None} for o in made[:40]],
            **({"printed": cut(r["printed"], 1500)} if r["printed"] else {}), "caveats": r["caveats"], "proves": r["proves"], "proves_not": r["proves_not"], "seconds": r["seconds"]}


def stage_result(design, stage, part=None, file=None, find=None, around=0, where=None, sort=None, offset=0, limit=None) -> dict:
    f = design_of(design)
    r = stages.kept(f, stages.find(stage).id)
    if not r:
        raise Refused(f"{stage} hasn't finished a run on {f.title} yet.")
    head = {"stage": stage, "run": r.get("run"), "files_changed_since": r["stale"]}
    if file is None:
        if find or around or where or sort:
            raise Refused("find, around, where and sort go with file.")
        return {**head, **placed(r, part, offset, limit or 50)} if part else brief(f, r)
    full = stages.output(f, stage, file)
    if not full.resolve().is_relative_to(stages.place(f, stage).resolve()):
        raise Refused(f"{file} isn't among this result's own files.")
    head.update(file=file, bytes=full.stat().st_size)
    kind = full.suffix.lower()
    if part is not None and kind != ".json" or (where or sort) and kind != ".csv" or (find or around) and kind in (".csv", ".json"):
        raise Refused("part goes with a .json file, where and sort with a .csv, and find and around with other text.")
    with open(full, "rb") as raw:
        if b"\0" in raw.read(8192):
            return {**head, "path": str(full), "note": "It isn't text, so only where it is and its size can be given."}
    if kind == ".json":
        if head["bytes"] > MOST_JSON:
            return {**head, "path": str(full), "note": f"It is over {MOST_JSON // 1_000_000} MB. Read it with a program of your own."}
        try:
            return {**head, **placed(json.loads(full.read_text(errors="replace")), part or "", offset, limit or 50)}
        except ValueError as err:
            if isinstance(err, Refused):
                raise
            raise Refused(f"{file} isn't valid JSON.") from None
    if kind == ".csv":
        return {**head, **rows(full, where, sort, offset, limit or 50)}
    with open(full, encoding="utf-8", errors="replace") as text:
        found = searched(text, find, around) if find else ((n, s.rstrip("\n")) for n, s in enumerate(text, 1))
        return {**head, **lines(found, offset, limit or 100)}


def placed(doc, part, offset, limit) -> dict:
    try:
        return closeups().part(doc, part, offset, limit)
    except ValueError as err:
        raise Refused(str(err)) from None


def lines(found, offset, limit) -> dict:
    """Numbered lines, from a stream of (number, text): a large file is never held whole."""
    out, room, more = [], ROOM, False
    for i, (n, s) in enumerate(found):
        if i < offset:
            continue
        s = f"{n}: {cut(s, 800)}" if n else "…"
        if len(out) >= limit or out and len(s) > room:
            more = True
            break
        out.append(s)
        room -= len(s) + 1
    return {"text": "\n".join(out), **({"next_offset": offset + len(out)} if more else {})}


def searched(text, words, around):
    """The lines with these words and those around them; (0, "") between two places."""
    words, held, after, shown = words.lower(), [], 0, 0
    for n, s in enumerate(text, 1):
        s = s.rstrip("\n")
        if words in s.lower():
            if around and shown and (held[0][0] if held else n) > shown + 1:
                yield 0, ""
            yield from held
            yield n, s
            held, after, shown = [], around, n
        elif after:
            yield n, s
            after, shown = after - 1, n
        elif around:
            held = [*held, (n, s)][-around:]


def number(x):
    try:
        return float(x)
    except ValueError:
        return None


def rows(full, where, sort, offset, limit) -> dict:
    with open(full, newline="", encoding="utf-8", errors="replace") as f:
        told = csv.reader(f)
        head = next(told, [])

        def column(name):
            if name not in head:
                raise Refused(f"There is no column {name}. There are: {', '.join(head)}.")
            return head.index(name)
        tests = []
        for w in filter(None, (x.strip() for x in (where or "").split(";"))):
            m = re.fullmatch(r"([^=<>]+?)\s*([=<>])\s*(.*)", w)
            if not m or m[2] != "=" and number(m[3]) is None:
                raise Refused(f"where: {w} should be column=value, column>number or column<number.")
            tests.append((column(m[1]), m[2], m[3]))

        def fits(row):
            for i, how, want in tests:
                has = row[i] if i < len(row) else ""
                a, b = number(has), number(want)
                if how == "=" and has != want and (a is None or a != b) or how != "=" and (a is None or not (a > b if how == ">" else a < b)):
                    return False
            return True
        got = (r for r in told if r and fits(r))
        if sort:
            i, down = column(sort.lstrip("-")), sort.startswith("-")
            known, rest = [], []
            for r in got:
                (known if number(r[i] if i < len(r) else "") is not None else rest).append(r)
            got = [*sorted(known, key=lambda r: float(r[i]), reverse=down), *sorted(rest, key=lambda r: r[i:i + 1], reverse=down)]
        out, total, room = [], 0, ROOM
        for r in got:
            total += 1
            if total > offset and len(out) < limit and (room > 0 or not out) and total == offset + len(out) + 1:
                r = [cut(c, 300) for c in r]
                room -= len(json.dumps(r))
                out.append(r)
    return {"columns": head, "rows": out, "total": total, **({"next_offset": offset + len(out)} if offset + len(out) < total else {})}


# --- one run against another

def compare_runs(design, stage, before=None, now=None, list=False, diff=False) -> dict:             # noqa: A002  the argument's name
    f = design_of(design)
    at = stages.place(f, stages.find(stage).id)
    there = past.numbers_of(at)
    if list:
        got = [past.read(at, n) for n in there[-15:]]
        return {"stage": stage, "runs_kept": len(there), "runs": [{**{k: r[k] for k in ("run", "status", "note", "options", "when")}, "answer": cut(r["answer"], 200), "numbers": {n["name"]: f"{n['value']} {n.get('unit', '')}".strip() for n in r["numbers"][:12]}} for r in got]}
    now = now or (there[-1] if there else 0)
    before = before or next((n for n in reversed(there) if n < now), 0)
    if not before:
        raise Refused(f"There is nothing to compare yet: {stage} has {len(there)} finished run{'' if len(there) == 1 else 's'} on {f.title}" + (", and none before that one." if there else "."))
    c = past.compare(past.read(at, before), past.read(at, now))
    m, text = c["messages"], c.pop("diff")
    c["messages"] = {k: [{a: cut(b, 300) if isinstance(b, str) else b for a, b in x.items()} for x in m[k][:10]] for k in m} | {"new_in_all": len(m["new"]), "gone_in_all": len(m["gone"])}
    c["changed"] = short(c["changed"])
    c["numbers"], c["not_compared"] = c["numbers"][:40], c["not_compared"][:20]
    return {**c, **({"diff": cut(text, ROOM)} if diff else {})}


# --- writing

def change_design(design, file, new, old=None) -> dict:
    f = design_of(design)
    if not f.shipped and f.path not in [p.resolve() for p in folder.listed()]:
        raise Refused(f"{f.path} isn't on the list of designs, so nothing is written there. Whoever owns it can add it: python3 {folder.ROOT / 'explorer.py'} chip add {f.path}")
    if old is None:
        got, line = f.save(file, new, None), 1
        if not got["saved"]:
            raise Refused(f"{file} is there already. Give old, the text to replace in it.")
    else:
        was = f.read(file)
        n = was["text"].count(old) if old else 0
        if n != 1:
            raise Refused(f"old is in {file} {n} times. It must be there once: give more of the text around it. Nothing was written." if n else f"old isn't in {file} as it is now. Nothing was written.")
        line = was["text"][:was["text"].index(old)].count("\n") + 1
        if not f.save(file, was["text"].replace(old, new), was["hash"])["saved"]:
            raise Refused(f"{file} changed on disk in this moment. Nothing was written. Read it again.")
    after = folder.Folder(f.path)
    return {"saved": True, "file": file, "line": line, "wrong_with_the_design": after.wrong}
