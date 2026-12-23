"""The instruction atlas in the terminal, and for other programs.

    python3 explorer.py isa 'fmla v0.4s, v1.4s, v2.4s'     one line of assembly, or its hex: form, bits, what it reads and writes, times
    python3 explorer.py isa fmla                           a page: every form of a mnemonic, C that becomes it, the other architecture's nearest
    python3 explorer.py isa _mm256_fmadd_ps                the instruction an intrinsic becomes
    python3 explorer.py isa 'reads flags more than 1 cycle'  a search: by what it does, reads flags, needs avx512, latency>4, kind:divide, width 256
    python3 explorer.py isa kernel.c:12                    the instructions one source line becomes here, each with its times (--flags='-O2')
    python3 explorer.py isa --record last                  the same for the costliest lines of a saved answer from `explorer.py why`
    python3 explorer.py isa --flip 23 'add x0, x1, x2'     one bit changed; --set imm12=9 sets a field
    python3 explorer.py isa --differs                      where LLVM's table for this Mac's chip is far from what was measured
    python3 explorer.py isa --measure [fmla sdiv]          time this Mac's own instructions again (all of them: 2 to 3 minutes; best while the Mac is idle)
    python3 explorer.py isa --about                        what is covered

Add --json for other programs, --arch arm or x86 to choose one, --short for an answer an agent can read whole.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import atlas  # noqa: E402

ROOT = HERE.parents[1]
FORMS = 40


# ---------------------------------------------------------------- questions

def source_lines(file, line=None, flags="-O3", arch="arm64"):
    """The instructions each source line becomes with the installed compiler: {line: [text, ...]}. Nothing is run."""
    import subprocess
    import tempfile
    sys.path.insert(0, str(ROOT / "cpu"))
    import core
    path = Path(file).resolve()
    if not path.is_file():
        raise atlas.Unknown(f"There is no file {path}.")
    cxx = path.suffix in (".cc", ".cpp", ".cxx")
    clang = core.LLVM / ("clang++" if cxx else "clang")
    cmd = [str(clang)] if clang.exists() else ["xcrun", "clang++" if cxx else "clang"]
    with tempfile.TemporaryDirectory(prefix="isa-") as tmp:
        out = Path(tmp, "out.s")
        how = ["-mcpu=native"] if arch == "arm64" else ["-masm=intel", "-march=x86-64-v3"]
        r = subprocess.run([*cmd, f"--target={'arm64' if arch == 'arm64' else 'x86_64'}-apple-macosx13", *how, *core.check_flags(flags), "-g1", "-S", str(path), "-o", str(out)], cwd=path.parent, capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise atlas.Unknown("It doesn't build: " + next((x for x in r.stderr.splitlines() if "error:" in x), r.stderr[-300:]))
        mine = re.sub(rf'^(\s*\.file\s+\d+\s.*"){re.escape(path.name)}(")', r"\1kernel.c\2", out.read_text(), flags=re.M)     # the name parse_asm keeps lines of
        rows = core.parse_asm(mine, arch)["rows"]
    got = {}
    for x in rows:
        if x.get("text") and x.get("line"):
            got.setdefault(x["line"], []).append(x["text"].replace("\t", " "))
    if line and line not in got:
        near = min(got, key=lambda n: abs(n - line), default=None)
        raise atlas.Unknown(f"Line {line} becomes no instructions at {flags}." + (f" The nearest line that does is {near}." if near else ""))
    return {line: got[line]} if line else got


def explain_lines(file, wanted, flags, arch):
    """{file, flags, lines: [{line, source, share, instructions: [...]}]}, each instruction once with how often it appears."""
    if not Path(file).is_file():
        raise atlas.Unknown(f"There is no file {Path(file).absolute()}.")
    text = Path(file).read_text(errors="replace").splitlines()
    got, out = source_lines(file, None if len(wanted) != 1 or wanted[0][1] else wanted[0][0], flags, arch), []
    for n, share in wanted:
        seen = {}
        for t in got.get(n, []):
            seen[t] = seen.get(t, 0) + 1
        out.append({"line": n, "source": text[n - 1].strip() if n <= len(text) else "", "share": share, "instructions": [{"times": k, **row_of(t, arch)} for t, k in seen.items()]})
    return {"file": str(file), "flags": flags, "arch": arch, "lines": out}


def row_of(text, arch):
    try:
        x = atlas.look(text, arch)
        return {k: x.get(k) for k in ("text", "op", "page", "say", "brief")}
    except atlas.Unknown as err:
        return {"text": text, "op": None, "page": None, "say": str(err), "brief": None}


def of_record(name, arch):
    import subprocess
    code = "import sys, json; sys.path.insert(0, sys.argv[1]); import cli\ntry: print(json.dumps(cli.find(sys.argv[2])['record']))\nexcept cli.Refused as e: sys.exit(str(e))"
    r = subprocess.run([sys.executable, "-c", code, str(ROOT / "perf"), name], capture_output=True, text=True)
    if r.returncode:
        raise atlas.Unknown(r.stderr.strip().splitlines()[-1])
    rec = json.loads(r.stdout)
    top = sorted(rec["lines"], key=lambda x: -x["share"])[:5]
    here = [x for x in top if Path(x["file"]).name == Path(rec["subject"]["file"]).name]
    if not here:
        raise atlas.Unknown("That record names no lines of its own source file.")
    flags = " ".join(re.findall(r"(?<!\S)-\S+", rec["target"].get("detail") or "")) or "-O3"
    got = explain_lines(rec["subject"]["file"], [(x["line"], x["share"]) for x in here], flags, arch)
    got["note"] = "Built again now, so the instructions are today's. The shares are the record's."
    import hashlib
    now = hashlib.sha256(Path(rec["subject"]["file"]).read_bytes()).hexdigest()
    if len(rec["subject"].get("digest") or "") >= 8 and not now.startswith(rec["subject"]["digest"]):
        got["note"] += " Check the file hasn't changed since the record was made."
    return got


def answer(args):
    """The document for what was asked, with `is` saying which kind it is."""
    text, arch = " ".join(args.what).strip(), args.arch and atlas.arch_of(args.arch)
    if args.about:
        return {"is": "about", **atlas.about()}
    if args.differs:
        return {"is": "differs", "rows": atlas.differences()}
    if args.record:
        return {"is": "lines", **of_record(args.record, arch or "arm64")}
    if not text:
        raise atlas.Unknown("Say an instruction, a line of assembly, hex, an intrinsic or what it should do. --help has examples.")
    m = re.fullmatch(r"(.+\.(?:c|cc|cpp|cxx)):(\d+)", text)
    if m:
        return {"is": "lines", **explain_lines(m[1], [(int(m[2]), None)], args.flags, arch or "arm64")}
    if args.flip is not None or args.set:
        line = atlas.look(text, arch)
        if args.flip is not None:
            line = atlas.change(line["arch"], line["hex"], flip=args.flip)
        for s in args.set or []:
            name, _, v = s.rpartition("=")
            part, _, name = name.rpartition(".")
            line = atlas.change(line["arch"], line["hex"], field=name if line["arch"] == "arm64" or name != "value" else None, value=int(v, 0), part=part or None)
        return {"is": "line", **line}
    if not args.find:
        for a in [arch] if arch else atlas.ARCHES:
            if text in atlas.book(a).forms:
                return {**atlas.form(a, text), "is": "form"}
        if " " not in text and not atlas.hexes(text):
            for a in [arch] if arch else atlas.ARCHES:
                if atlas.resolve(a, text):
                    p = atlas.page(a, text)
                    return {"is": "page", **p, "first": atlas.form(a, p["start"])}
    got = atlas.find(text, arch, args.limit)
    if "line" in got and not args.find:
        x = got["line"]
        return {"is": "line", **x, "form": atlas.form(x["arch"], x["op"]) if x["page"] else None}
    if got["hits"] and got["hits"][0]["why"].endswith("becomes it") and not args.find:
        a, n = got["hits"][0]["arch"], got["hits"][0]["name"]
        one = next(op for op, _ in atlas.book(a).c[atlas.book(a).function[text.lower()]][1] if atlas.book(a).forms[op]["m"] == n)
        return {"is": "form", **atlas.form(a, one), "asked": text}
    return {"is": "search", **got}


def short(doc):
    """The same answer small enough for an agent to read whole, with its times named and what was left out counted."""
    def named(x):
        if isinstance(x, list):
            return [named(y) for y in x]
        if not isinstance(x, dict):
            return x
        x = {k: named(v) for k, v in x.items()}
        if isinstance(x.get("brief"), list):
            b = x.pop("brief")
            x["measured_cycles"] = {k: v for k, v in zip(("latency_least", "latency_most", "one_every", "uops", "latency_at_most"), b) if v is not None}
        elif "brief" in x:
            x.pop("brief")
        return x
    return named(_short(doc))


def _short(doc):
    d = dict(doc)
    if d["is"] == "page":
        d["first"] = _short({"is": "form", **d["first"]})
        d["forms_total"], d["forms"] = len(d["forms"]), [{k: f[k] for k in ("op", "text", "needs", "here", "brief")} for f in d["forms"][:FORMS]]
        d.pop("chips", None)
    elif d["is"] == "form":
        d["modelled"] = [{k: m[k] for k in ("cpu", "latency", "each", "uops", "why", "variants") if m.get(k) is not None and m[k] != {}} for m in d["modelled"]]
        d.pop("features", None)
        d.pop("model", None)
        d["modelled_note"] = "latency, each and uops come from LLVM's tables, not from a measurement"
    elif d["is"] == "line" and d.get("form"):
        d["form"] = _short({"is": "form", **d["form"]})
        d["form"].pop("line")
    elif d["is"] == "differs":
        d["total"], d["rows"] = len(d["rows"]), d["rows"][:FORMS]
    elif d["is"] == "about":
        for a in d["arches"].values():
            a.pop("chips", None)
    return d


# ---------------------------------------------------------------- for the browser page

def _call(f):
    def go(body):
        def get(name, kind=str):
            v = body.get(name)
            if v is not None and (not isinstance(v, kind) or isinstance(v, bool)):
                raise atlas.Unknown(f"{name} must be {'text' if kind is str else 'a whole number'}.")
            return v
        try:
            return f(get)
        except atlas.Unknown:
            raise
        except ValueError as err:
            raise atlas.Unknown(f"That can't be read: {err}") from None
    return go


def _change(get):
    code = get("hex") or ""
    if not re.fullmatch(r"([0-9a-f]{2}){1,15}", code):
        raise atlas.Unknown("hex must be the instruction's bytes.")
    if get("flip", int) is None and get("value", int) is None:            # nothing to change: just read it
        return atlas.taken(atlas.arch_of(get("arch")), code)
    return atlas.change(atlas.arch_of(get("arch")), code, get("flip", int), get("field"), get("value", int), get("part", int))


def warm():
    """Load both architectures ahead of the first question."""
    try:
        for a in atlas.ARCHES:
            atlas.book(a)
        atlas.have(), atlas.timings()
    except atlas.Unknown:
        pass


API = {"isa_about": _call(lambda get: atlas.about()), "isa_find": _call(lambda get: atlas.find(get("q") or "", get("arch"), get("limit", int) or 200)),
       "isa_page": _call(lambda get: atlas.page(get("arch"), get("name") or "")), "isa_form": _call(lambda get: atlas.form(get("arch"), get("op") or "")),
       "isa_look": _call(lambda get: atlas.look(get("text") or "", atlas.arch_of(get("arch")))), "isa_change": _call(_change),
       "isa_record": _call(lambda get: of_record(get("id") or "last", "arm64"))}


# ---------------------------------------------------------------- text

def n2(x):
    return "–" if x is None else f"{x:.2f}".rstrip("0").rstrip(".")


def lat(b):
    """The longest latency of a brief: "≤" where the loop could only bound it."""
    return "–" if not b else n2(b[1]) if b[1] is not None else "≤" + n2(b[4]) if b[4] is not None else "–"


def table(rows, head, out):
    rows = [[str(c) for c in r] for r in rows]
    wide = [max(len(r[i]) for r in [head, *rows]) for i in range(len(head))]
    for r in [head, *rows]:
        out.append(("  " + "  ".join(c.ljust(w) for c, w in zip(r, wide))).rstrip())


def say_line(d, out):
    out.append(f"{d['text'] or '(not an instruction)'}    {atlas.ARCHES[d['arch']]}" + (f", form {d['op']}, on the page {d['page']}" if d.get("page") else ""))
    if d.get("say"):
        out.append(d["say"])
    if d.get("bad"):
        out.append(d["bad"])
    if d.get("flow"):
        def names(rows):
            return ", ".join(f"{x} ({h})" if h else x for x, h in rows) or "nothing"
        out += [f"Reads {names(d['flow']['reads'])}. Writes {names(d['flow']['writes'])}."]
    out.append("")
    if d["arch"] == "arm64":
        bits = f"{int(d['word'], 16):032b}"
        out.append(f"Word {d['word']}, in memory {' '.join(d['hex'][i:i + 2] for i in range(0, 8, 2))}")
        out.append("  " + " ".join(bits[i:i + 4] for i in range(0, 32, 4)))
        if d["fields"]:
            table([[f["name"], span(f["bits"]), f["value"], f["means"]] for f in d["fields"]], ["field", "bits", "value", ""], out)
    else:
        out.append(f"Bytes {' '.join(d['hex'][i:i + 2] for i in range(0, len(d['hex']), 2))}")
        rows = []
        for p in d["parts"]:
            rows.append([p["name"], p["hex"], "", "", p["about"]])
            rows += [["", "", f[0], f[3], f[4]] for f in p["fields"]]
        if rows:
            table(rows, ["part", "bytes", "field", "value", ""], out)
    if d.get("rest"):
        out.append(f"  {len(d['rest']) // 2} more bytes follow and belong to other instructions.")


def span(bits):
    out, run = [], []
    for b in [*bits, None]:
        if run and b != run[-1] - 1 if b is not None else run:
            out.append(f"{run[0]}:{run[-1]}" if len(run) > 1 else str(run[0]))
            run = []
        if b is not None:
            run.append(b)
    return ", ".join(out)


def spread(v):
    """A time, and how far it went when the loop wasn't as fast each time it ran."""
    return n2(v[0]) + (f" to {n2(v[0] * (1 + v[1]))}" if v[1] >= 0.1 else "")


def say_form(d, out, head=True, variant=""):
    if head:
        out += [f"{d['text']}    {atlas.ARCHES[d['arch']]}, form {d['op']}, on the page {d['page']}"]
        out.append(atlas.book(d["arch"]).pages[d["page"]]["say"] or "")
        say_line_ = []
        say_line(d["line"], say_line_)
        out += say_line_[2:]
    if d["needs"]:
        out.append(f"Needs {', '.join(d['needs'])}" + {True: ". This Mac has it.", False: "." if d["arch"] == "x86_64" else ". This Mac doesn't have it.", None: "."}[d["here"]] + (" (by our rule, not checked with a compiler)" if d.get("by") == "rule" else ""))
    out.append("")
    if d["measured"]:
        for m in d["measured"]:
            out.append(f"Measured on {m['chip']}, {m['date']}, in cycles (performance core, efficiency core)")
            m = {**m, **m.get("variants", {}).get(variant, {})}
            if "why" in m:
                out.append(f"  Not measured: {m['why']}.")
                continue
            rows = [[f"latency {x['from']} to {x['to']}" + (", another value" if x.get("data") else ""), *[("at most " if x.get("atmost") else "") + spread(x[c]) if c in x else "–" for c in "PE"], f"with {x['with']} in the loop" if x.get("with") else ""] for x in m["lat"]]
            rows += [["one every", *[spread(m["each"][c]) if c in m["each"] else "–" for c in "PE"], ""]]
            if m.get("hard"):
                rows += [["one every, other numbers", *[spread(m["hard"][c]) if c in m["hard"] else "–" for c in "PE"], ""]]
            if m["uops"]:
                rows += [["micro-ops", *[str(m["uops"].get(c, "–")) for c in "PE"], ""]]
            table(rows, ["", "P", "E", ""], out)
            if m.get("variants"):
                out.append(f"  Timed as {m.get('text', d['text'])}.")
            if m.get("unsure"):
                out.append(f"  Never settled, so left out: {', '.join(m['unsure'])}.")
    else:
        out.append(f"Not measured. {d['why_none']}")
    out += ["", "Modelled: from LLVM's tables, not measured here"]
    d["modelled"] = [{**m, **m["variants"].get(variant, {})} for m in d["modelled"]]
    table([[m["label"], n2(m.get("latency")), n2(m.get("each")), m.get("uops", "–"), m.get("why") or ("early: " + ", ".join(f"{r} {n2(c)}" for r, c in m["early"]) if m.get("early") else "") ] for m in d["modelled"]], ["chip", "latency", "one every", "micro-ops", ""], out)
    apple = next((m for m in d["modelled"] if m["cpu"] == "apple-m3"), None)
    if apple:
        out.append("  LLVM uses one table, written for the A7, for every Apple chip up to the M5.")
    for what, mine, theirs in d["differs"].get(variant, []):
        out.append(f"  LLVM's {what} for this chip is {n2(theirs)}. It measured {n2(mine)}.")
    say_c(d, out)


def say_c(d, out):
    c = d["c"]
    if c["plain"] or c["functions"]:
        out += ["", "C that becomes it, tried with the installed compiler"]
        out += [f"  {x['c']}" + (f"    with {'; '.join(x['rows'])}" if len(x["rows"]) > 1 else "") for x in (c["plain"][:4] + c["functions"][:4])]
    if d["same"]:
        out += ["", f"The same C on {atlas.ARCHES[d['same'][0]['arch']]}"]
        out += [f"  {'; '.join(x['rows'])}" for x in d["same"][:4]]


def say(d):
    out = []
    if d["is"] == "line":
        say_line(d, out)
        if d.get("form"):
            say_form(d["form"], out, head=False, variant=d.get("variant", ""))
    elif d["is"] == "form":
        say_form(d, out)
    elif d["is"] == "page":
        out += [f"{d['name']}    {atlas.ARCHES[d['arch']]}, {d['kind']}, {len(d['forms'])} forms", d["say"] or ""]
        if d["asked"] != d["name"]:
            alias = next((a for a in d["also"] if a["name"] == d["asked"]), None)
            out.append(f"{d['asked']} is another name for part of it" + (f": {alias['say']}" if alias and alias["say"] else "."))
        out.append("")
        table([[f["text"], lat(f["brief"]), n2(f["brief"] and f["brief"][2]), {True: "yes", False: "no", None: "–"}[f["here"]], ", ".join(f["needs"]), f["op"]] for f in d["forms"][:FORMS]], ["form", "latency", "one every", "this Mac", "needs", "name"], out)
        if len(d["forms"]) > FORMS:
            out.append(f"  and {len(d['forms']) - FORMS} more; --json has them all")
        out.append("  Times are cycles measured on this Mac's performance cores." if any(f["brief"] for f in d["forms"][:FORMS]) else "  No times: none of these was measured here. One form's page has LLVM's.")
        if d["like"]:
            out += ["", f"Nearest on the other architecture, by what it does: {', '.join(d['like'])}"]
        elif not d["same"]:
            out += ["", "We know of no near instruction on the other architecture."]
        say_c(d, out)
    elif d["is"] == "search":
        if d.get("said"):
            out.append(d["said"])
        out.append(f"{d['total']} instructions, {d['forms']} forms" + (f" (the first {len(d['hits'])})" if d["total"] > len(d["hits"]) else "") if d["total"] else f"Nothing matches {d['query']}." + (f" Close: {', '.join(d['near'])}." if d.get("near") else ""))
        if d["hits"]:
            table([[h["name"], atlas.ARCHES[h["arch"]], h["match"], lat(h["brief"]), (h["say"] or "")[:90]] for h in d["hits"]], ["name", "", "forms", "latency", ""], out)
    elif d["is"] == "lines":
        for x in d["lines"]:
            out += [f"{Path(d['file']).name}:{x['line']}" + (f"  {x['share']:.0%} of the time" if x["share"] is not None else "") + f"  {x['source']}"]
            table([[f"{r['times']}×", r["text"], lat(r["brief"]), n2(r["brief"] and r["brief"][2]), r["say"] or ""] for r in x["instructions"]] or [["", "no instructions now", "", "", ""]], ["", "instruction", "latency", "one every", ""], out)
        out += [d.get("note", ""), f"Built for {atlas.ARCHES[d['arch']]} with {d['flags']}. Cycles measured alone on this Mac's performance cores, with loads from the first cache."]
    elif d["is"] == "differs":
        table([[r[1], r[2], n2(r[3]), n2(r[4])] for r in d["rows"]], ["form", "what", "measured", "LLVM"], out)
    elif d["is"] == "about":
        for a in d["arches"].values():
            out.append(f"{a['title']}: {a['names']} mnemonics, {a['forms']} forms, {a['intrinsics']} intrinsics and {a['c']} lines of C tried. {a['here']} forms run on this Mac; {a['measured']} are measured. LLVM {a['llvm']}.")
        for m in d["measured"]:
            out.append(f"Measured on {m['chip']} with {m['os']}, {m['date']}. Again: {m['again']}")
            out += [f"  {n} not measured: {why}" for why, n in m["why"].items()]
    return "\n".join(out)


# ---------------------------------------------------------------- measuring

def measure(names, arch=None):
    import datetime
    import subprocess
    M = atlas.measure
    if not M.has():
        raise atlas.Unknown("Measuring needs an ARM Mac: x86 code would be translated here, and that times the translator.")
    b = atlas.book("arm64")
    want = {atlas.resolve("arm64", n) or n for n in names}
    for n in want:
        if n not in b.pages:
            raise atlas.Unknown(f"No ARM instruction is called {n}.")
    forms = [f for f in b.data["forms"] if M.runs(f, M.has()) and (not want or f["m"] in want)]
    if not forms:
        raise atlas.Unknown("This Mac's chip has none of those.")
    running = subprocess.run(["ps", "-Ao", "command"], capture_output=True, text=True).stdout
    if re.search(r"^\S*python\S* \S*check\.py (.* )?cpu\b.*--grade", running, re.M | re.I):
        raise atlas.Unknown("perf/check.py is grading the CPU right now, and the two would disturb each other. Try again when it's done.")
    forms += [v for f in forms for v in M.variants(f)]
    say_ = lambda *a: print(*a, file=sys.stderr, flush=True)  # noqa: E731
    say_(f"Timing {len(forms)} forms on {M.chip()}, twice, {datetime.date.today()}")
    got = M.settled(forms, say=say_)
    path = atlas.DATA / "timing" / f"{M.slug(M.chip())}.json"
    old = json.loads(path.read_text()) if path.exists() else None
    known = ROOT / "perf/backends/cpu/costs" / path.name
    wrong = [x for x in M.against({**(old["forms"] if old else {}), **got["forms"]}, json.loads(known.read_text())) if not x[-1]] if known.exists() else []
    if wrong:
        raise atlas.Unknown(f"These don't agree with perf/backends/cpu/costs, so nothing was saved: {wrong}")
    if old:
        for x in M.compare({k: old["forms"][k] for k in got["forms"] if k in old["forms"]}, got["forms"]):
            say_("  changed", *x)
    if want and old:
        got = {**old, "forms": {**old["forms"], **got["forms"]}}
    M.save(got, b.data["forms"], path)
    atlas.timings.cache_clear()
    return {"is": "about", **atlas.about()}


def main(argv=None):
    p = argparse.ArgumentParser(prog="explorer.py isa", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", nargs="*")
    p.add_argument("--arch")
    p.add_argument("--json", action="store_true")
    p.add_argument("--short", action="store_true")
    p.add_argument("--find", action="store_true", help="always search, even when it is one instruction's name")
    p.add_argument("--limit", type=int, default=30)
    p.add_argument("--flags", default="-O3")
    p.add_argument("--flip", type=int, metavar="BIT")
    p.add_argument("--set", action="append", metavar="FIELD=VALUE", help="x86: PART.FIELD=VALUE, parts counted from 0")
    p.add_argument("--record", metavar="ID")
    p.add_argument("--differs", action="store_true")
    p.add_argument("--about", action="store_true")
    p.add_argument("--measure", action="store_true")
    args = p.parse_args(argv)
    try:
        got = measure(args.what) if args.measure else answer(args)
        if args.short:
            got = short(got)
        print(json.dumps(got, ensure_ascii=False) if args.json else say(got))
        return 0
    except (ValueError, OSError) as err:
        if type(err).__name__ in ("Unknown", "Refused", "FileNotFoundError") or isinstance(err, atlas.Unknown):
            raise SystemExit(str(err)) from err
        raise
    except Exception as err:
        if type(err).__name__ == "Refused":
            raise SystemExit(str(err)) from err
        raise


if __name__ == "__main__":
    raise SystemExit(main())
