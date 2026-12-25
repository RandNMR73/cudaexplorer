"""The closer views of every kind of hardware, found by themselves: a loop cycle by cycle, one core over time, the caches, the network.

A folder of the project that has such views names them in its own `closeups.json`, and they appear in the agent tools and beside the
bottlenecks of `next`. Nothing here knows any of them. The file:

    {"for": ["mychip"],           the folders in perf/backends whose answers these views look closer at; [] for none
     "views": [{
        "id": "cache",            its name is FOLDER/cache
        "about": "...",           the question it answers, in one sentence
        "source": "modelled",     where its numbers come from: a word of record.py's SOURCES, or documented, first, then anything in brackets
        "run": ["explorer.py", "cache"],      a command from the top of the project. It must cost nothing and change nothing
        "text": ["--text"],       added when text is wanted; left out if it prints text by itself. --json must give the same as data
        "takes": {"file": ""},    file, name (an id or a recorded example) and record (a saved answer's id), each with its option, or "" for a plain word
        "optional": true,         when it can do without
        "function": ":",          how a function is named: ":" for FILE:FUNCTION, or an option such as "--kernel"
        "suffixes": [".c"],       of the file
        "options": {"line": {"type": "integer", "about": "..."}},       type is integer, string or boolean, and "flag" when it isn't --line. "values" lists the only ones allowed
        "causes": ["l1_miss"],    the causes in a record it says more about
        "program": "..."}]}       what to do first when the answer is about a whole program; left out if nothing
"""
from __future__ import annotations

import functools
import json
import re
import shlex
import sys
from pathlib import Path

import record

ROOT = Path(__file__).resolve().parents[1]
ROOM = 9000                     # characters of data in one answer, about 3,000 tokens
TEXT = 6000                     # and of text
SOURCES = (*record.SOURCES, "documented")
KINDS = {"integer": int, "string": str, "boolean": bool}


def problems(views) -> list[str]:
    """What is wrong with one closeups.json, in words."""
    bad = [f"for: {b} is not a folder in perf/backends" for b in views.get("for", []) if not (ROOT / "perf/backends" / b).is_dir()]
    for v in views.get("views", []):
        w = v.get("id", "?")
        bad += [f"{w}: {k} is missing" for k in ("id", "about", "source", "run", "takes", "causes") if k not in v]
        bad += [f"{w}: {k} is unknown" for k in set(v) - {"id", "about", "source", "run", "text", "takes", "optional", "function", "suffixes", "options", "causes", "program"}]
        if re.split(r"\W", v.get("source", ""))[0] not in SOURCES:
            bad.append(f"{w}: source must begin with one of {', '.join(SOURCES)}")
        bad += [f"{w}: the cause {c!r} is unknown" for c in v.get("causes", []) if c not in record.CAUSES]
        bad += [f"{w}: takes {k!r} is unknown" for k in v.get("takes", {}) if k not in ("file", "name", "record")]
        bad += [f"{w}: option {k} needs a type and what it is about" for k, o in v.get("options", {}).items() if o.get("type") not in KINDS or not o.get("about")]
    return bad


@functools.lru_cache(None)
def views() -> dict:
    """{"FOLDER/ID": view}. A file with a mistake is left out, and said on stderr."""
    out = {}
    for f in sorted(ROOT.glob("*/closeups.json")):
        try:
            got = json.loads(f.read_text(encoding="utf-8"))
            bad = problems(got)
        except (ValueError, AttributeError, TypeError) as err:
            bad = [str(err)]
        if bad:
            print(f"{f}: {'; '.join(bad)}", file=sys.stderr)
            continue
        out.update({f"{f.parent.name}/{v['id']}": {**v, "for": got["for"]} for v in got["views"]})
    return out


def menu() -> str:
    """Every view in a line, for the tool's description: an agent chooses from this."""
    out = []
    for k, v in views().items():
        takes = (" or ".join(v["takes"]) or "nothing") + (", optional" if v.get("optional") else "") + (f", {' '.join(v['suffixes'])}" if "suffixes" in v else "")
        out.append(f"{k}: {v['about']} ({', '.join(dict.fromkeys(re.findall('|'.join(SOURCES), v['source'])))}; takes {takes}).")
    return " ".join(out)


def options() -> str:
    """What each option means, said once for all the views that share it."""
    said = {}
    for name, v in views().items():
        for k, o in v.get("options", {}).items():
            said.setdefault((k, o["about"] + (f", one of {', '.join(map(str, o['values']))}" if "values" in o else ""), o["type"]), []).append(name)
    return " ".join(f"{k} ({t}; {', '.join(names)}): {about}." for (k, about, t), names in said.items())


def argv(name, args, data=False) -> list[str]:
    """The command for a view and an agent's arguments, or a ValueError that says what to do. Only what closeups.json lists gets through."""
    v = views().get(name)
    if not v:
        raise ValueError(f"There is no view {name}. There are: {', '.join(views())}.")
    given = [k for k in ("file", "name", "record") if k in args]
    if len(given) > 1 or any(k not in v["takes"] for k in given) or not given and not v.get("optional") and v["takes"]:
        raise ValueError(f"{name} takes {' or '.join(v['takes']) or 'none of file, name and record'}" + (", one of them." if len(v["takes"]) > 1 else "."))
    what, extra = [], []
    for k in given:
        x = args[k]
        if k == "file":
            if not Path(x).is_absolute() or not Path(x).exists():
                raise ValueError(f"There is no file {x}. Give its absolute path.")
            if "suffixes" in v and Path(x).suffix not in v["suffixes"]:
                raise ValueError(f"{name} takes {', '.join(v['suffixes'])}, and this is {Path(x).name}.")
        elif not re.fullmatch(r"\w[\w.@:-]*", x):
            raise ValueError(f"{k} must be an id or a name, not {x!r}.")
        if k == "file" and "function" in args and v.get("function") == ":":
            x += ":" + args["function"]
        flag = v["takes"][k]
        what.append(f"{flag}={x}" if flag else x)
    if "function" in args:
        if "file" not in args or not v.get("function"):
            raise ValueError(f"{name} doesn't take function here.")
        if not re.fullmatch(r"[\w.$:<>~]+", args["function"]):
            raise ValueError(f"function must be a name, not {args['function']!r}.")
        if v["function"] != ":":
            extra.append(f"{v['function']}={args['function']}")
    for k, x in args.get("options", {}).items():
        o = v.get("options", {}).get(k)
        if not o:
            raise ValueError(f"{name} has no option {k}. " + (f"It has {', '.join(v['options'])}." if v.get("options") else "It has none."))
        if type(x) is not KINDS[o["type"]] or "values" in o and x not in o["values"]:
            raise ValueError(f"{k}: {o['about']}. It must be " + (f"one of {', '.join(map(str, o['values']))}." if "values" in o else f"{'an' if o['type'] == 'integer' else 'a'} {o['type']}."))
        flag = o.get("flag", "--" + k)
        extra += [flag] * x if isinstance(x, bool) else [f"{flag}={x}"] if flag.startswith("--") else [flag, str(x)]
    return [str(ROOT / v["run"][0]), *v["run"][1:], *what, *extra, *(["--json"] if data else v.get("text", []))]


def size(x) -> str:
    n = len(json.dumps(x))
    many = f"{len(x)} items" if isinstance(x, list) else f"{', '.join(list(x)[:8])}{' and more' if len(x) > 8 else ''}" if isinstance(x, dict) else "text"
    return f"({many}; {n:,} characters)"


def outline(x):
    return {k: v if len(json.dumps(v)) <= 300 else size(v) for k, v in x.items()} if isinstance(x, dict) else size(x) if len(json.dumps(x)) > 300 else x


def part(doc, path, offset=0, limit=50) -> dict:
    """One place in a view's data, such as levels/0/lines, and never more than fits: a long list comes in pages, a large object as an outline."""
    for step in [s for s in path.split("/") if s]:
        try:
            doc = doc[int(step)] if isinstance(doc, list) else doc[step]
        except (LookupError, ValueError, TypeError):
            raise ValueError(f"There is no {step!r} in {path!r}. Here there is " + (f"a list of {len(doc)}." if isinstance(doc, list) else f"{', '.join(map(str, list(doc)[:40]))}." if isinstance(doc, dict) else "a single value.")) from None
    if isinstance(doc, list):
        items = doc[offset:offset + limit]
        while len(items) > 1 and len(json.dumps(items)) > ROOM:
            items = items[:len(items) // 2]
        cut = len(json.dumps(items)) > ROOM
        end = offset + len(items)
        return {"part": path, "total": len(doc), "offset": offset, "items": [outline(x) for x in items] if cut else items, **({"next_offset": end} if end < len(doc) else {}),
                **({"note": "An outline. Ask for one place in it, such as " + "/".join(x for x in (path, str(offset)) if x)} if cut else {})}
    if len(json.dumps(doc)) <= ROOM:
        return {"part": path, "value": doc}
    if not isinstance(doc, dict):
        return {"part": path, "value": str(doc)[:ROOM], "note": f"Cut at {ROOM:,} characters."}
    keys = list(doc)[offset:offset + limit]
    return {"part": path, "outline": outline({k: doc[k] for k in keys}), **({"next_offset": offset + limit} if offset + limit < len(doc) else {}), "note": "An outline. Ask for one place in it, such as " + "/".join(x for x in (path, keys[0]) if x)}


def page(text, offset=0, limit=80) -> dict:
    """Lines of a view's text, never more than fits."""
    rows = text.rstrip("\n").split("\n")
    end, room = offset, TEXT
    while end < min(len(rows), offset + limit) and (room >= len(rows[end]) or end == offset):
        room -= len(rows[end]) + 1
        end += 1
    return {"text": "\n".join(r if len(r) <= TEXT else r[:TEXT] + " (cut)" for r in rows[offset:end]), "total_lines": len(rows), **({"next_offset": end} if end < len(rows) else {})}


def closer(kept, cause, spots, most=3) -> list[dict]:
    """The views that say more about one cause of a saved answer, each with the arguments to call it with."""
    rec, out = kept["record"], []
    asked = kept.get("request") or {}
    lines = [s for s in spots if s["line"]]
    for name, v in views().items():
        if rec["backend"] not in v["for"] or cause not in v["causes"]:
            continue
        args, ask = {"view": name}, None
        file = (None if asked.get("command") else asked.get("file")) or next((str(s["file"]) for s in lines if Path(str(s["file"])).suffix in v.get("suffixes", [Path(str(s["file"])).suffix])), None)
        at = next((s["line"] for s in lines if str(s["file"]) == file), None)
        function = asked.get("function") or (None if asked.get("command") else rec["subject"]["function"])
        if asked.get("command") and at:                 # a whole program: the function of the line, when the answer says it
            function = next((l["function"] for l in rec.get("lines", []) if (str(l["file"]), l["line"]) == (file, at) and re.fullmatch(r"\w+", l.get("function") or "")), None)
        if "record" in v["takes"] and kept.get("id"):
            args["record"] = kept["id"]
        elif "file" in v["takes"] and file and Path(file).is_absolute() and Path(file).suffix in v.get("suffixes", [Path(file).suffix]):
            args["file"] = file
            if v.get("function"):
                if function:
                    args["function"] = function
                else:
                    ask = "Add function: the one to look into" + (f", such as the one with line {at}." if at else ".")
            if "line" in v.get("options", {}) and at:
                args["options"] = {"line": at}
            if asked.get("flags") and "flags" in v.get("options", {}):      # the build that was explained, not another
                args.setdefault("options", {})["flags"] = asked["flags"] if re.search(r"(^|\s)-O", asked["flags"]) else "-O3 " + asked["flags"]
            if asked.get("command") and "program" in v:
                ask = " ".join(x for x in (ask, v["program"]) if x)
        elif v["takes"]:
            continue
        out.append({"shows": v["about"], "source": v["source"], "arguments": args, **({"ask": ask} if ask else {})})
    return out[:most]


def command(row) -> str:
    """The same view as a command for a person."""
    a = row["arguments"]
    words = argv(a["view"], {k: x for k, x in a.items() if k != "view"})
    return shlex.join(["python3", *words])
