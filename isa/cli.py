"""The instruction atlas in the terminal, for other programs, and for the browser page. It names no hardware: every folder with an isa/ of its own brings some.

    python3 explorer.py isa 'fmla v0.4s, v1.4s, v2.4s'     one line, or its bytes in hex: form, bits, what it reads and writes, times
    python3 explorer.py isa fmla                           an instruction: every form, source that becomes it, the nearest elsewhere
    python3 explorer.py isa _mm256_fmadd_ps                the instruction a function becomes
    python3 explorer.py isa 'reads flags more than 1 cycle'  a search: by what it does, reads flags, needs avx512, latency>4, kind:divide, unit:math
    python3 explorer.py isa kernel.c:12                    what one source line becomes here, each with its times (--flags='-O2')
    python3 explorer.py isa --record last                  the same for the costliest lines of a saved answer from `explorer.py why`
    python3 explorer.py isa --flip 23 'add x0, x1, x2'     one bit changed; --set imm12=9 sets a field
    python3 explorer.py isa --differs                      where a stated time for a chip is far from what was measured on it
    python3 explorer.py isa --measure [fmla sdiv]          time this computer's own instructions again, where a set can (best while it is idle)
    python3 explorer.py isa --about                        what is covered

Add --json for other programs, --isa NAME to choose a set, --short for an answer an agent can read whole. isa/FORMAT.md describes every field.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

if "isa_engine" not in sys.modules:
    _spec = importlib.util.spec_from_file_location("isa_engine", Path(__file__).resolve().parent / "engine.py")
    sys.modules["isa_engine"] = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(sys.modules["isa_engine"])
engine = sys.modules["isa_engine"]
check, Refused = engine.check, engine.Refused
ROWS = 40
WORD = {"latency": "latency", "every": "one every", "uops": "micro-ops"}
EFFECT = {"stalls": "the hardware waits", "old": "it reads the old value", "undefined": "the result is undefined", "hangs": "it can hang"}


# ---------------------------------------------------------------- questions

def answer(a):
    """The document for what was asked, with `is` saying which kind it is."""
    text, name = " ".join(a.what).strip(), a.isa
    if a.about:
        return {"is": "about", **engine.about()}
    if a.differs:
        return {"is": "differs", "rows": engine.differs()}
    if a.record:
        return {"is": "lines", **engine.of_record(a.record)}
    if not text:
        raise Refused("Say an instruction, a line of assembly, its bytes, a function or what it should do. --help has examples.")
    m = re.fullmatch(r"(.+\.\w+):(\d+)", text)
    if m and (Path(m[1]).is_file() or "/" in m[1]):
        return {"is": "lines", **engine.listing(m[1], [(int(m[2]), None)], {"flags": a.flags} if a.flags else {}, name)}
    if a.flip is not None or a.set:
        x = engine.look(text, name)
        if a.flip is not None:
            part, _, bit = a.flip.rpartition(".")
            x = engine.change(x["set"], x["code"], int(part or 0), bit=int(bit), form=x["form"])
        for s in a.set or []:
            left, _, v = s.rpartition("=")
            part, _, field = left.rpartition(".")
            x = engine.change(x["set"], x["code"], int(part or 0), field=field, value=engine.number(v, field), form=x["form"])
        return {"is": "line", **x}
    if not a.find:
        for s in engine.sets(name):
            if s.of(text):
                return {"is": "form", **engine.form(s.id, text)}
        if " " not in text and not engine.hexes(text):
            got = [s for s in engine.sets(name) if s.resolve(text)]
            if got:
                p = engine.page(got[0].id, text)
                return {"is": "page", **p, "first": engine.form(p["set"], p["forms"][0]["id"]), "also_in": [s.id for s in got[1:]]}
    got = engine.find(text, name, a.limit)
    if "line" in got and not a.find:
        x = got["line"]
        return {"is": "line", **x, "whole": engine.form(x["set"], x["form"]) if x["id"] else None}
    if got["hits"] and got["hits"][0]["why"].endswith("becomes it") and not a.find:
        return {"is": "form", **engine.form(got["hits"][0]["set"], got["hits"][0]["form"]), "asked": text}
    return {"is": "search", **got}


def short(d):
    """The same answer small enough for an agent to read whole, with what was left out counted."""
    d = dict(d)
    if d["is"] == "page":
        d["first"] = short({"is": "form", **d["first"]})
        d["forms_total"], d["forms"] = len(d["forms"]), [{**{k: f[k] for k in ("id", "text", "needs", "here", "absent") if k in f}, "brief": f["brief"][:1]} for f in d["forms"][:ROWS]]
    elif d["is"] == "form":
        best = min((t["source"] for t in d.get("times", []) if t.get("source") and (t.get("value") is not None or t.get("text"))), key=check.SOURCES.index, default=None)
        used = {x.get("by") for k in ("times", "rules", "notes", "state") for x in d.get(k, [])} | {d.get("by")}
        d["times"] = [t for t in d.get("times", []) if t.get("source") in (best, None) and best != "modelled" or t.get("why") and t.get("source") != "modelled"]
        d["sources"] = {k: v["title"] for k, v in engine.one(d["set"]).head["sources"].items() if k in used}
        d["reading"] = "brief has one row for each chip and source, in cycles; times has the best source's in full. modelled is from a table, not a measurement; documented is the vendor's word."
    elif d["is"] == "line" and d.get("whole"):
        d["whole"] = short({"is": "form", **d["whole"]})
        d["whole"].pop("line")
    elif d["is"] == "differs":
        d["total"], d["rows"] = len(d["rows"]), d["rows"][:ROWS]
    elif d["is"] == "about":
        d["sets"] = [{k: s[k] for k in ("id", "title", "aliases", "about", "counts", "sources", "caveats") if k in s} | {"chips": [c["id"] for c in s["chips"]]} for s in d["sets"]]
    return d


# ---------------------------------------------------------------- for the browser page

def _call(f):
    def go(body):
        def get(name, kind=str):
            v = body.get(name)
            if v is not None and (not isinstance(v, kind) or isinstance(v, bool)):
                raise Refused(f"{name} must be {'text' if kind is str else 'a whole number'}.")
            return v
        try:
            return f(get)
        except Refused:
            raise
        except ValueError as err:
            raise Refused(f"That can't be read: {err}") from None
    return go


def _change(get):
    if get("bit", int) is None and get("value", int) is None:              # nothing to change: just read it
        if not re.fullmatch(r"([0-9a-f]{2}){1,64}", get("code") or ""):
            raise Refused("code must be the instruction's bytes in hex.")
        return engine.one(get("set")).read(get("code"), get("form"))
    return engine.change(get("set"), get("code"), get("part", int) or 0, get("bit", int), get("field"), get("value", int), get("form"))


API = {"about": _call(lambda get: engine.about()), "find": _call(lambda get: engine.find(get("q") or "", get("set"), min(500, max(1, get("limit", int) or 200)))),
       "page": _call(lambda get: engine.page(get("set"), get("id") or "")), "form": _call(lambda get: engine.form(get("set"), get("id") or "")),
       "look": _call(lambda get: engine.look(get("text") or "", get("set"))), "change": _call(_change), "record": _call(lambda get: engine.of_record(get("id") or "last"))}


def warm():
    """Load every set ahead of the first question."""
    engine.about()


# ---------------------------------------------------------------- text

def n2(x):
    return "–" if x is None else f"{x:.2f}".rstrip("0").rstrip(".") if isinstance(x, float) else str(x)


def without(d):
    return f"Nothing has all of these words, so this is without {' and '.join('“' + w + '”' for w in d['without'])}."


def of(b, what):
    """One number of a brief row, with ≤ or ≥ where it is a bound."""
    return "–" if not b or b.get(what) is None else {"most": "≤", "least": "≥"}.get(b.get("bound", {}).get(what), "") + n2(b[what])


def table(rows, head, out):
    rows = [[str(c) for c in r] for r in rows]
    wide = [max(len(r[i]) for r in [head, *rows]) for i in range(len(head))]
    for r in ([head] if any(head) else []) + rows:
        out.append(("  " + "  ".join(c.ljust(w) for c, w in zip(r, wide))).rstrip())


def span(bits):
    """[7, 6, 5, 1] as 7:5, 1."""
    runs = []
    for b in bits:
        if runs and runs[-1][1] == b + 1:
            runs[-1][1] = b
        else:
            runs.append([b, b])
    return ", ".join(str(a) if a == b else f"{a}:{b}" for a, b in runs)


def title(d):
    return engine.one(d["set"]).title


def flow(rows):
    def names(how):
        return ", ".join(x["name"] + (" (for the address)" if x.get("role") == "address" else " (not written in the line)" if x.get("implicit") else "") + (f" when {x['when']}" if x.get("when") else "") + only(x) for x in rows if x["how"] in (how, "both")) or "nothing"
    return f"Reads {names('read')}. Writes {names('write')}."


def only(x):
    return f" ({', '.join(x['chips'])} only)" if x.get("chips") else ""


def say_line(d, out):
    out.append(f"{d['text'] or '(not an instruction)'}    {title(d)}" + (f", form {d['form']} of {d['id']}" if d["id"] else ""))
    out += [x for x in (d.get("say"), d.get("bad")) if x]
    if d["id"] and d.get("state"):
        out.append(flow(d["state"]))
    out.append("")
    s = engine.one(d["set"])
    pairs = " ".join(re.findall("..", d["code"]))
    if s.bits:
        word = int.from_bytes(bytes.fromhex(d["code"]), s.order)
        bits = f"{word:0{s.bits}b}"
        out.append(f"Word {word:0{s.bits // 4}x}, in memory {pairs}")
        out.append("  " + " ".join(bits[i:i + 4] for i in range(0, s.bits, 4)))
        if d.get("fields"):
            table([[f["name"], span(check.bits_of(f)), f["value"], f.get("means") or f.get("say") or ""] for f in d["fields"]], ["field", "bits", "value", ""], out)
    else:
        out.append(f"Bytes {pairs}")
        rows = []
        for p in d.get("parts", []):
            rows.append([p["name"], p["code"], "", "", p.get("say", "")])
            rows += [["", "", f["name"], f["value"], f.get("means") or f.get("say") or ""] for f in p.get("fields", [])]
        if rows:
            table(rows, ["part", "bytes", "field", "value", ""], out)
    if d.get("rest"):
        out.append(f"  {len(d['rest']) // 2} more bytes follow and belong to other instructions.")
    for x in d.get("others", []):
        out.append(f"  {x['say']}: {x['text']}, form {x['form']}, bytes {' '.join(re.findall('..', x['code']))}." if x.get("say") else f"  The same bytes are {x['text']} on {title(x)}.")


def on(page, f):
    """Which chips have a form, in a few words."""
    chips, gone = engine.one(page["set"]).chips, {*page.get("absent", []), *f.get("absent", [])}
    have, none = [c["title"] for c in chips if c["id"] not in gone], [c["title"] for c in chips if c["id"] in gone]
    return "all" if not none else ", ".join(have) if len(have) <= len(none) else "not " + ", ".join(none)


def amount(t, unit):
    """One time in words."""
    if t.get("value") is None:
        return t.get("text") or "–"
    return {"most": "at most ", "least": "at least "}.get(t.get("bound"), "") + n2(t["value"]) + (f" to {n2(t['high'])}" if t.get("high") else "") + unit


def say_times(d, out):
    s = engine.one(d["set"])
    chips, extra, any_ = {c["id"]: c["title"] for c in s.chips}, s.head.get("times", {}), False
    for source in check.SOURCES:
        rows = [t for t in d.get("times", []) if t.get("source") == source and (t.get("value") is not None or t.get("text"))]
        if not rows:
            continue
        any_ = True
        if source == "modelled" or len({tuple(t.get("chips", [])) for t in rows}) > 3:       # many chips: one row for each
            brief = [b for b in d["brief"] if b["source"] == source]
            out += ["", f"{source.capitalize()}: {s.head['sources'].get(rows[0].get('by'), {}).get('title', source)}" + (". Nothing ran" if source == "modelled" else "")]
            table([[chips[b["chip"]], *(of(b, w) for w in WORD)] for b in brief], ["chip", *WORD.values()], out)
            continue
        for by in dict.fromkeys(t.get("by") for t in rows):
            mine = [t for t in rows if t.get("by") == by]
            out += ["", f"{source.capitalize()}: {s.head['sources'][by]['title'] if by else source}, in cycles"]
            wheres = list(dict.fromkeys(t.get("where") for t in mine))
            keys = {}
            for t in mine:
                what = WORD.get(t["what"]) or extra.get(t["what"], {}).get("title", t["what"])
                if t.get("input") or t.get("output"):
                    what += f" {t.get('input', '')} to {t.get('output', 'the result')}".replace("  ", " ")
                keys.setdefault((what + (f", {t['when']}" if t.get("when") else "") + only(t if len(s.chips) > 1 and t.get("chips") != mine[0].get("chips") or not wheres[0] else {}), t.get("why", "")), {})[t.get("where")] = amount(t, "" if t.get("unit", "cycles") == "cycles" or t["what"] == "uops" else " " + t["unit"])
            table([[k, *(v.get(w, "–") for w in wheres), why] for (k, why), v in keys.items()], ["", *(w or "" for w in wheres), ""], out)
    for t in d.get("times", []):
        if t.get("value") is None and not t.get("text") and t.get("source") != "modelled":
            out += ["", t["why"]]
    if not any_ and not any(t.get("why") for t in d.get("times", [])):
        out += ["", "No time is documented or measured."]
    for what, chip, mine, theirs, source in d.get("differs") or []:
        out.append(f"  The {source} number for {chips[chip]} is far off: {WORD[what]} {n2(theirs)}, but it measured {n2(mine)}.")


def say_form(d, out, head=True):
    s = engine.one(d["set"])
    if head:
        lines = []
        say_line({**d["line"], "say": d["line"].get("say")}, lines)
        out += lines
    need = engine.needs(d)
    if need:
        out.append(f"Needs {', '.join(x.replace('+', ' and ') for x in need)}." + {True: " This computer has it.", False: " This computer can't run it."}.get(d.get("here"), ""))
    x = s.whole(d["of"])
    who = [f"Carried out by {', '.join(x['unit'])}." if x.get("unit") else "", f"Issued by {', '.join(x['issued_by'])}." if x.get("issued_by") else "", f"Not on {', '.join(sorted({*x.get('absent', []), *d.get('absent', [])}))}." if x.get("absent") or d.get("absent") else ""]
    if any(who):
        out.append(" ".join(w for w in who if w))
    if d.get("rules"):
        out += ["", "Order software must keep"]
        out += [f"  {r['before']} after {r['after']}: too soon, and {EFFECT[r['effect']]}." + (f" Needs {r['need']} between." if r.get("need") else "") + (f" {r['say']}" if r.get("say") else "") + only(r) for r in d["rules"]]
    if d.get("notes"):
        out.append("")
        out += [f"{s.head['notes'][n['id']]['title']}: {n['verdict']}{only(n)}." + (f" {n['say']}" if n.get("say") else "") + (f" {n['evidence']}" if n.get("evidence") else "") for n in d["notes"]]
    say_times(d, out)
    say_code(d.get("code_from", []), d.get("near", []), out)


def say_code(code, near, out):
    if code:
        out += ["", "Source that becomes it"]
        out += [f"  {x['say']}" + (f"    with {'; '.join(x['lines'])}" if x.get("lines") else "") + only(x) for x in code[:8]]
        out += [f"  and {len(code) - 8} more; --json has them all"] if len(code) > 8 else []
    if near:
        out += ["", "Nearest elsewhere"]
        out += [f"  {engine.one(n['set']).title if n['set'] in {s.id for s in engine.sets()} else n['set']} {n['id']}, {n['close']}. {n.get('say', '')}".rstrip() for n in near[:6]]


def say(d):
    out = []
    if d["is"] == "line":
        say_line(d, out)
        if d.get("whole"):
            say_form(d["whole"], out, head=False)
    elif d["is"] == "form":
        say_form(d, out)
    elif d["is"] == "page":
        out += [f"{d['id']}    {title(d)}, {d['kind']}, {len(d['forms'])} form{'s' * (len(d['forms']) != 1)}", d["say"]]
        if d["asked"].lower() != d["id"].lower():
            alias = next((a for a in d["also"] if a["id"] == d["asked"]), None)
            out.append(f"{d['asked']} is another name for part of it" + (f": {alias['say']}" if alias and alias.get("say") else "."))
        if d["also_in"]:
            out.append(f"Also in {', '.join(engine.one(x).title for x in d['also_in'])}: add --isa")
        if len(d["forms"]) == 1:
            out.append("")
            say_form(d["first"], out)
            return "\n".join(out)
        shown, first = d["forms"][:ROWS], next((f["brief"][0] for f in d["forms"] if f["brief"]), None)
        pick = lambda f: next((b for b in f["brief"] if first and (b["chip"], b["source"]) == (first["chip"], first["source"])), None)  # noqa: E731
        out.append("")
        where = any(f.get("absent") for f in d["forms"])
        table([[f["text"], *([on(d, f)] if where else []), of(pick(f), "latency"), of(pick(f), "every"), {True: "yes", False: "no"}.get(f.get("here"), "–"), ", ".join(engine.needs(f)), f["id"]] for f in shown], ["form", *(["on"] if where else []), "latency", "one every", "here", "needs", "name"], out)
        if len(d["forms"]) > ROWS:
            out.append(f"  and {len(d['forms']) - ROWS} more; --json has them all")
        if first:
            chip = next(c["title"] for c in engine.one(d["set"]).chips if c["id"] == first["chip"])
            out.append(f"  Cycles, {first['source']}, {chip}" + (f", {first['where']}" if first.get("where") else "") + ".")
        else:
            out.append("  No time is documented or measured.")
        say_code(d.get("code", []), d.get("near", []), out)
    elif d["is"] == "search":
        out += [d["said"]] if d.get("said") else []
        out += [without(d)] if d.get("without") else []
        out.append(f"{d['total']} instructions, {d['forms']} forms" + (f" (the first {len(d['hits'])})" if d["total"] > len(d["hits"]) else "") if d["total"] else f"Nothing matches {d['query']}." + (f" Close: {', '.join(d['near'])}." if d.get("near") else " Search by what it does instead, such as: square root"))
        if d.get("times_from"):
            out.append("Times are " + ", ".join(f"{v} for {engine.one(k).title}" for k, v in d["times_from"].items()) + ".")
        if d["hits"]:
            table([[h["id"], title(h), h["match"], of(h["brief"] and h["brief"][0], "latency"), h["brief"][0]["source"] if h["brief"] else "", h["say"][:90]] for h in d["hits"]], ["name", "", "forms", "latency", "", ""], out)
    elif d["is"] == "lines":
        for x in d["lines"]:
            out.append(f"{Path(d['file']).name}:{x['line']}" + (f"  {x['share']:.0%} of the time" if x["share"] is not None else "") + f"  {x['source']}")
            table([[f"{r['times']}×", r["text"], of(r["brief"], "latency"), of(r["brief"], "every"), r["say"] or ""] for r in x["rows"]] or [["", "no instructions now", "", "", ""]], ["", "instruction", "latency", "one every", ""], out)
        out.append(f"{d['how']} {d.get('note', '')}".strip())
    elif d["is"] == "differs":
        table([[r["text"], WORD[r["what"]], n2(r["measured"]), n2(r["said"])] for r in d["rows"]], ["form", "what", "measured", "stated"], out)
    elif d["is"] == "about":
        for s in d["sets"]:
            out.append(f"{s['title']} (--isa {s['id']}): " + ", ".join(f"{k.lower()} {v:,}" for k, v in s["counts"].items()) + ".")
            out += [f"  {v['title']}" + (f", {v['version']}" if v.get("version") else "") + (f". {v['detail']}" if v.get("detail") else "") for v in s["sources"].values()]
            out += ["  " + c for c in s.get("caveats", [])]
        out += [f"{k} doesn't load: {v}" for k, v in d["broken"].items()]
    return "\n".join(out)


def measure(names, name):
    able = [b for b in engine.books().values() if b.can("measure") and (not name or name == b.name or engine.one(name).book is b)]
    if not able:
        raise Refused("No instruction set here can be timed on this computer.")
    for b in able:
        b.module.measure(names)


def main(argv=None):
    p = argparse.ArgumentParser(prog="explorer.py isa", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", nargs="*")
    p.add_argument("--isa", "--arch", metavar="NAME", help="only this instruction set, or the sets of this folder")
    p.add_argument("--json", action="store_true")
    p.add_argument("--short", action="store_true")
    p.add_argument("--find", action="store_true", help="always search, even when it is one instruction's name")
    p.add_argument("--limit", type=int, default=30)
    p.add_argument("--flags", help="for FILE:LINE, what to build with")
    p.add_argument("--flip", metavar="[PART.]BIT", help="parts count from 0, for sets whose instructions vary in size")
    p.add_argument("--set", action="append", metavar="[PART.]FIELD=VALUE")
    p.add_argument("--record", metavar="ID")
    p.add_argument("--differs", action="store_true")
    p.add_argument("--about", action="store_true")
    p.add_argument("--measure", action="store_true")
    a = p.parse_args(argv)
    try:
        if a.measure:
            measure(a.what, a.isa)
            return 0
        got = answer(a)
        got = short(got) if a.short else got
        print(json.dumps(got, ensure_ascii=False) if a.json else say(got))
        return 1 if got["is"] == "search" and not got["hits"] and "line" not in got else 0           # as grep does: nothing was found
    except Refused as err:
        raise SystemExit(str(err)) from err
    except ValueError as err:
        raise SystemExit(f"That can't be read: {err}") from err


if __name__ == "__main__":
    raise SystemExit(main())
