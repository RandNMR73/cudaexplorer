"""ARM, x86-64 and RISC-V for the instruction atlas (isa/FORMAT.md). There are 28,000 forms, so their documents are made as they are asked for.

    sets()      the three instruction sets; RISC-V's are made in riscv.py
    listing()   what lines of a C file become here
    measure()   this Mac's own instructions, timed again
    differs()   where LLVM's table for this Mac's chip is far from what was measured
"""
from __future__ import annotations

import functools
import re
import sys
from pathlib import Path

from isa_engine import Refused, Set

from . import atlas, describe, riscv

M = atlas.measure
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SUFFIXES = (".c", ".cc", ".cpp", ".cxx")
CORE = {"P": "performance core", "E": "efficiency core"}
ACTS = {"load": "load", "store": "store", "branch": "branch", "call": "branch", "return": "branch", "conditional": "branch"}
OTHER = {"arm64": "x86_64", "x86_64": "arm64"}
TITLE = atlas.ARCHES
TRY = {"arm64": [["fmla v0.4s, v1.4s, v2.4s", "a line"], ["vfmaq_f32", "an intrinsic"], ["more than 4 cycles on this mac", "a measured time"], ["disagrees", "where LLVM's table is far from this Mac"]],
       "x86_64": [["c4 e2 75 b8 c2", "bytes"], ["_mm256_fmadd_ps", "an intrinsic"], ["needs avx512 compare", "an extension"], ["reads flags", "a property"]]}


def slug(chip):
    """A measured chip's id: LLVM's own name for it, so that its two kinds of time meet."""
    return M.slug(chip).replace("_", "-")


def split(name):
    """(the LLVM form, which way of writing it) of a form's id."""
    op, _, way = name.partition(":")
    return op, way and ":" + way


def flags(rows):
    """{verdict, say} from XED's flags: "sets OF, SF, ZF and PF", then what it clears, leaves undefined, reads or doesn't touch."""
    words = lambda x: x[0] if len(x) == 1 else ", ".join(x[:-1]) + " and " + x[-1]  # noqa: E731
    order, said = ("sets", "may set", "sets to 1", "clears", "leaves undefined", "reads"), []
    for when, got in rows:
        parts = [f"sets {words(got[k])} to 1" if k == "sets to 1" else f"leaves {words(got[k])} undefined" if k == "leaves undefined" else f"{k} {words(got[k])}" for k in order if k in got]
        wrote = {x for k in got if k != "reads" for x in got[k]}
        if {"ZF", "SF"} <= wrote and (left := [x for x in ("CF", "OF", "AF", "PF") if x not in wrote]):
            parts.append(f"doesn't touch {words(left)}")
        said.append([when, parts])
    if len(said) == 1 and not said[0][0]:
        first, *rest = said[0][1]
        return {"verdict": first, **({"say": "It " + (", ".join(rest[:-1]) + " and " if len(rest) > 1 else "") + rest[-1] + "."} if rest else {})}
    return {"verdict": "depends", "say": " ".join(f"{(w or 'Otherwise')[0].upper()}{(w or 'Otherwise')[1:]}, it {', '.join(p)}." for w, p in said)}


class Cpu(Set):
    words = {**atlas.SAME, "needs sse4": "sse4."}

    def __init__(self, arch):
        self.arch, self.b = arch, atlas.book(arch)
        d, arm = self.b.data, arch == "arm64"
        self._facts, self._rows, runs = {}, {}, atlas.timings() if arm else []
        chips = [{"id": c, "title": atlas.CHIPS.get(c, c), **({"detail": "LLVM uses the same table for " + ", ".join(x["same"])} if x["same"] else {})} for c, x in d["chips"].items()]
        for t in runs:
            c = next((c for c in chips if c["id"] == slug(t["chip"])), None)
            if not c:
                chips.insert(0, c := {"id": slug(t["chip"]), "title": t["chip"]})
            c["here"] = t["here"]
        chips.sort(key=lambda c: (not c.get("here"), c["id"] != "sapphirerapids"))
        extra = sorted({x["source"] for x in [*d["forms"], *self.b.pages.values()] if x.get("source")})
        self.head = {
            "format": 1, "id": arch, "title": TITLE[arch], "aliases": ["arm", "aarch64", "a64"] if arm else ["x86", "x64", "amd64", "intel", "amd", "x86-64"],
            "about": f"Every {TITLE[arch]} instruction LLVM {d['llvm']} knows.", "chips": chips, "encoding": {"bits": 32 if arm else None, "order": "little"},
            "sources": {"llvm": {"title": "LLVM's scheduling tables", "version": d["llvm"], "url": "https://llvm.org", "licence": "Apache-2.0 WITH LLVM-exception", "detail": "Nothing ran. LLVM uses one table, written for the A7, for every Apple chip up to the M5." if arm else "Nothing ran."},
                        **{slug(t["chip"]): {"title": f"Timed on {t['chip']}", "version": t["date"], "detail": f"{t['os']}. Loops of the instruction, timed twice on each kind of core, with loads from the first cache. Again: {t['again']}"} for t in runs}, **{x["id"]: {k: x[k] for k in ("title", "version", "url", "licence", "detail")} for x in d["official"]}, **{M.slug(x): {"title": x} for x in extra}},
            "states": [{"id": x} for x in sorted({atlas.FLAGS.get(r, r.lower()) for f in d["forms"] for k in ("reads", "writes") for r in f[k]})],
            "times": {"ports": {"title": "Runs on", "about": "The groups of execution units LLVM's table charges, and for how many cycles."}},
            "notes": {"official": {"title": "What Arm calls it" if arm else "What Intel calls it", "about": "From the maker's own data"}, "flags": {"title": "Flags, one by one"}, "needs": {"title": "How its needs are known"}, "match": {"title": "LLVM's table against this chip"}},
            "kinds": describe.KINDS, "try": TRY[arch], "home": "/cpu/",
            **({} if arm else {"caveats": ["Nothing here is measured: an ARM Mac would translate x86 code first, and that says nothing about an x86 chip."]})}

    # ------------------------------------------------ one of LLVM's forms, or one way of writing it

    def raw(self, id):
        op, way = split(id)
        f = self.b.forms.get(op)
        if f and way:
            f = next((v for v in atlas.timed(self.arch, f) if v["op"] == id), None)
        if not f:
            raise Refused(f"No form is called {id}.")
        return f

    def ways(self, f):
        """A form's id, after those of its cheaper ways to be written."""
        return [*(v["op"] for v in atlas.timed(self.arch, f)), f["op"]]

    def ids(self):
        return self.b.pages.keys()

    def row(self, id):
        if id not in self._rows:
            p, b = self.b.pages[id], self.b
            fs = sorted(b.of[id], key=lambda f: (f is not b.start[id], atlas.here(self.arch, f) is False, "exact" in f or "becomes" in f, f.get("enc") == "evex", len(f["ext"]) if self.arch == "x86_64" else 0))
            self._rows[id] = {"id": id, "say": p["say"], "kind": p["kind"], "also": list(p.get("also", {})), "forms": [x for f in fs for x in self.ways(f)]}
        return self._rows[id]

    def whole(self, id):
        return self.row(id)

    def head_of(self, id):
        p, b = self.b.pages[id], self.b
        near = self.near(b.of[id], 6)
        near += [{"set": OTHER[self.arch], "id": x, "close": "near", "say": "Paired by hand, by what they do"} for x in atlas.by_meaning(self.arch, id) if x not in {n["id"] for n in near}]
        out = {"id": id, "say": p["say"], "kind": p["kind"], "also": [{"id": a, "code": v[2], **({"say": v[3]} if v[3] else {})} for a, v in sorted(p.get("also", {}).items())], "code": self.c([f["op"] for f in b.of[id]], 12), "near": near}
        return out | ({"detail": p["detail"]} if p.get("detail") else {}) | ({"by": M.slug(p["source"])} if p.get("source") else {})

    def page(self, id):
        rows = []
        for name in self.row(id)["forms"]:
            f, facts = self.raw(name), self.facts(name)
            rows.append({"id": name, "text": f["text"], "code": f["hex"], "needs": facts["needs"], "width": f["w"], "brief": facts["brief"], **({"here": facts["here"]} if facts["here"] is not None else {})})
        return self.head_of(id) | {"forms": rows}

    def of(self, form_id):
        f = self.b.forms.get(split(form_id)[0])
        return f and f["m"]

    def needs(self, f):
        return [{"any": x} if isinstance(x, list) else x for x in f["ext"]]

    def facts(self, id):
        if id not in self._facts:
            f, brief = self.raw(id), []
            b, way = atlas.brief(f, self.arch), split(id)[1]
            if b:
                chip = next(t for t in atlas.timings() if split(id)[0] in t["forms"])["chip"]
                got = {"latency": b[1] if b[1] is not None else b[4], "every": b[2], "uops": b[3]}
                brief.append({"chip": slug(chip), "source": "measured", "where": CORE["P"], **{k: v for k, v in got.items() if v is not None}, **({"bound": {"latency": "most"}} if b[1] is None and b[4] is not None else {})})
            for c in self.chips:
                if way:
                    t = f["ways"].get(way, {}).get(c["id"])
                else:
                    t = f["t"].get(c["id"]) is not None and self.b.data["timings"][f["t"][c["id"]]]
                if t and t[0] >= 0:
                    brief.append({"chip": c["id"], "source": "modelled", **{k: round(v, 3) for k, v in zip(("latency", "every", "uops"), t) if v is not None}})
            state = lambda k: {atlas.FLAGS.get(r, r.lower()) for r in f[k]}  # noqa: E731
            self._facts[id] = {"reads": state("reads"), "writes": state("writes"), "needs": self.needs(f), "width": f["w"], "acts": sorted({ACTS[x] for x in f["is"] if x in ACTS} | {"privileged" for _ in "x" if f.get("official", {}).get("privileged")}), "here": atlas.here(self.arch, f), "brief": brief, "differs": [[{"cycles each": "every"}.get(w, w), brief[0]["chip"], mine, theirs, "modelled"] for w, mine, theirs in atlas.disagreement(self.b, f, self.arch)]}
        return self._facts[id]

    def times(self, f, id):
        out = []
        for m in atlas.measured(f, self.arch):
            base = {"source": "measured", "by": slug(m["chip"]), "chips": [slug(m["chip"])]}
            if "why" in m:
                out.append({"what": "latency", "value": None, "why": f"Not measured: {m['why']}.", **base})
                continue
            for core, where in CORE.items():
                val = lambda v: {"value": v[0], "spread": v[1], **({"high": round(v[0] * (1 + v[1]), 3)} if v[1] >= 0.1 else {}), "where": where, **base}  # noqa: B023, E731
                for x in m["lat"]:
                    if core in x:
                        out.append({"what": "latency", "input": x["from"], "output": x["to"], **val(x[core]), **({"bound": "most"} if x.get("atmost") else {}), **({"when": "other numbers"} if x.get("data") else {}), **({"why": f"The loop needs {x['with']} to carry the result back" + (", and that move's own time can't be taken out" if x.get("atmost") else "")} if x.get("with") else {})})
                for k, when in (("each", None), ("hard", "other numbers")):
                    if core in (m.get(k) or {}):
                        out.append({"what": "every", **val(m[k][core]), **({"when": when} if when else {})})
                if m["uops"].get(core) is not None:
                    out.append({"what": "uops", "value": m["uops"][core], "where": where, **base})
            out += [{"what": "every" if x.startswith("cycles each") else "latency", "value": None, "why": f"Left out because it never settled: {x}", **base} for x in m.get("unsure", [])]
        if not out:
            out.append({"what": "latency", "value": None, "source": "measured", "why": "x86 can't be timed here: this Mac would translate it to ARM first, and that says nothing about an x86 chip." if self.arch == "x86_64" else
                        "This Mac's chip doesn't have it." if atlas.here(self.arch, f) is False else "It hasn't been measured on this chip. Run: python3 explorer.py isa --measure"})
        way = split(id)[1]
        for m in atlas.modelled(self.b, f):
            m, base = {**m, **m["variants"].get(way, {})}, {"source": "modelled", "by": "llvm", "chips": [m["cpu"]]}
            if m.get("why"):
                out.append({"what": "latency", "value": None, "why": m["why"], **base})
                continue
            out += [{"what": a, "value": m[k], **base} for a, k in (("latency", "latency"), ("every", "each"), ("uops", "uops")) if m.get(k) is not None]
            out += [{"what": "latency", "input": r, "value": c, "why": "It can arrive later than the rest", **base} for r, c in m["early"]]
            if m["ports"]:
                out.append({"what": "ports", "text": ", ".join(f"{p} × {n}" for p, n in m["ports"]), **base})
        return out

    def state(self, flow):
        rows = {}
        for how, k in (("read", "reads"), ("write", "writes")):
            for name, kind in flow[k]:
                x = rows.setdefault((name, kind), {"name": name, "how": how, **({"implicit": True} if kind == "implicit" else {}), **({"role": "address"} if kind == "address" else {})})
                if x["how"] != how:
                    x["how"] = "both"
        return list(rows.values())

    def c(self, ops, most):
        got = atlas.c_of(self.b, ops, most)
        return [{"say": x["c"], **({"lines": x["rows"]} if len(x["rows"]) > 1 else {}), **({"needs": f"<{x['header']}>"} if x["header"] else {})} for x in got["plain"] + got["functions"]]

    def near(self, forms, most):
        out = []
        for x in atlas.equivalents(self.b, forms, most):
            to = atlas.resolve(x["arch"], x["names"][0])
            if to:
                out.append({"set": x["arch"], "id": to, "close": "near" if len(x["names"]) == 1 else "partly", "say": f"The same C becomes it: {x['c']}" if len(x["names"]) == 1 else f"{'; '.join(x['rows'])} together, for {x['c']}", "text": x["rows"][0]})
        return out

    def form(self, id):
        f, arm = self.raw(id), self.arch == "arm64"
        facts, n = self.facts(id), self.b
        out = {"id": id, "text": f["text"], "code": f["hex"], "needs": facts["needs"], "width": f["w"], "acts": facts["acts"], "state": self.state(atlas.flow(self.arch, f)), "times": self.times(f, id), "code_from": self.c([split(id)[0]], 8), "near": self.near([n.forms[split(id)[0]]], 4)}
        if facts["here"] is not None:
            out["here"] = facts["here"]
        if arm:
            free = f["free"]
            for x in f["fields"]:
                for b in x[1]:
                    free |= 1 << b
            mask = ~free & 0xffffffff
            out |= {"fields": atlas.fields_of(n.forms[split(id)[0]], f["word"]), "fixed": {"mask": f"{mask:08x}", "value": f"{f['word'] & mask:08x}"}}
        else:
            out["parts"] = atlas.parts_of(bytes.fromhex(f["hex"]))
        notes, o = [], f.get("official")
        if o:
            notes.append({"id": "official", "verdict": o["name"], "level": "good", "say": (f"It needs {o['needs']}." if o["needs"] else "Arm lists no feature for it.") if arm else f"It is in the set {o['needs']}.", "by": o["by"]})
            if o.get("flags"):
                notes.append({"id": "flags", **flags(o["flags"]), "level": "good", "by": o["by"]})
        if f.get("by") == "rule" and f["ext"] and not o:
            notes.append({"id": "needs", "verdict": "by our rule", "level": "unknown", "say": "Worked out from its encoding, not confirmed by a compiler or by Intel's data."})
        if notes:
            out["notes"] = notes
        return out | ({"by": M.slug(f["source"])} if f.get("source") else {})

    def everything(self):
        for id in self.ids():
            yield self.head_of(id) | {"forms": [self.form(x) for x in self.row(id)["forms"]]}

    # ------------------------------------------------ lines and names

    def line_of(self, x, id=None):
        name = id or x["op"] + x["variant"]
        if x["page"] and name not in self.row(x["page"])["forms"]:
            name = x["op"]
        got = {"set": self.id, "id": x["page"], "form": name if x["page"] else None, "text": x["text"], "code": x["code"], "say": x.get("say") or "", "state": self.state(x.get("flow") or {"reads": [], "writes": []}), "rest": x["rest"], **{k: x[k] for k in ("fields", "parts") if k in x}}
        if self.bits and x["page"]:
            got["fixed"] = self.form(name)["fixed"]
        return got

    def read(self, code, prefer=None):
        if self.bits and len(code) < 8:
            raise Refused("An ARM instruction is 4 bytes, 8 hex digits.")
        f = self.raw(prefer) if prefer and self.of(prefer) else None
        if f and f["hex"] == code:                      # LLVM may read an example back under another form's name
            return self.line_of(atlas.taken(self.arch, code, split(prefer)[0], f["text"]), prefer)
        return self.line_of(atlas.taken(self.arch, code[:8] if self.bits else code)) | ({"rest": code[8:]} if self.bits else {})

    def write(self, text):
        op, code, printed = atlas.assemble(self.arch, text)
        return self.line_of(atlas.taken(self.arch, code, op, printed))

    def split(self, code):
        return atlas.parts_of(bytes.fromhex(code))

    def likely(self, text):
        x86 = "%" in text or bool(re.search(r"\b([re][a-ds][xip]|[xyz]mm\d|ptr)\b", text))
        return 1.5 + (x86 == (self.arch == "x86_64")) if re.search(r"[\s,]", text) else 0.5

    def resolve(self, name):
        return atlas.resolve(self.arch, name)

    def becomes(self, name):
        i = self.b.function.get(name)
        return {} if i is None else {self.b.forms[op]["m"]: op for op, _ in reversed(self.b.c[i][1]) if op in self.b.forms}

    @functools.cached_property
    def _counts(self):
        fs = self.b.data["forms"]
        here, timed = sum(1 for f in fs if atlas.here(self.arch, f)), sum(1 for f in fs if any("why" not in m for m in atlas.measured(f, self.arch)))
        return {"Instructions": len(self.b.pages), "Forms": len(fs), "Forms this computer runs": here, "Forms measured": timed, "Intrinsics compiled": len(self.b.function), "Lines of C compiled": sum(not x[3] for x in self.b.c)}

    def counts(self):
        return self._counts

    def trusted(self):
        return "measured" if self.arch == "arm64" and atlas.timings() else "modelled"


def sets():
    return [Cpu("arm64"), Cpu("x86_64"), riscv.make(Set, Refused, atlas.mc)]


# ---------------------------------------------------------------- what a file's lines become

def source_lines(path, flags, arch):
    """The instructions each source line becomes with the installed compiler: {line: [text, ...]}. Nothing is run."""
    import subprocess
    import tempfile
    sys.path[:0] = [str(ROOT / "cpu")] * (str(ROOT / "cpu") not in sys.path)
    import core
    path = path.resolve()
    cxx = path.suffix.lower() != ".c"
    clang = core.LLVM / ("clang++" if cxx else "clang")
    cmd = [str(clang)] if clang.exists() else ["xcrun", "clang++" if cxx else "clang"]
    with tempfile.TemporaryDirectory(prefix="isa-") as tmp:
        out = Path(tmp, "out.s")
        how = {"arm64": ["-mcpu=native"], "riscv64": ["-march=rva22u64_v", "-ffreestanding"]}.get(arch) or ["-masm=intel", "-march=x86-64-v3"]
        goal = "riscv64-unknown-linux-gnu" if arch == "riscv64" else f"{arch}-apple-macosx13"
        try:
            given = core.check_flags(flags)
        except core.Refused as err:
            raise Refused(str(err)) from None
        r = subprocess.run([*cmd, f"--target={goal}", *how, *given, "-g1", "-S", str(path), "-o", str(out)], cwd=path.parent, capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise Refused("It doesn't build: " + next((x for x in r.stderr.splitlines() if "error:" in x), r.stderr[-300:]))
        mine = re.sub(rf'^(\s*\.file\s+\d+\s.*"){re.escape(path.name)}(")', r"\1kernel.c\2", out.read_text(), flags=re.M)     # the name parse_asm keeps lines of
        rows = core.parse_asm(mine, arch)["rows"]
    got = {}
    for x in rows:
        if x.get("text") and x.get("line"):
            got.setdefault(x["line"], []).append(x["text"].replace("\t", " "))
    return got


def listing(path, wanted, options):
    """isa/FORMAT.md's listing. wanted: [(line, share or None)]. options: flags, set, or the detail of a performance record."""
    flags = options.get("flags") or " ".join(re.findall(r"(?<!\S)-\S+", options.get("detail") or "")) or "-O3"
    from isa_engine import one
    s = one(options.get("set") or "arm64")
    text, got, out = path.read_text(errors="replace").splitlines(), source_lines(path, flags, s.arch), []
    if len(wanted) == 1 and wanted[0][1] is None and wanted[0][0] not in got:
        near = min(got, key=lambda n: abs(n - wanted[0][0]), default=None)
        raise Refused(f"Line {wanted[0][0]} becomes no instructions at {flags}." + (f" The nearest line that does is {near}." if near else ""))
    for n, share in wanted:
        seen = {}
        for t in got.get(n, []):
            seen[t] = seen.get(t, 0) + 1
        out.append({"line": n, "source": text[n - 1].strip() if n <= len(text) else "", "share": share, "rows": [{"times": k, **row_of(s, t)} for t, k in seen.items()]})
    return {"set": s.id, "file": str(path), "how": f"Built for {s.title} with {flags}.", "note": "Cycles are for the instruction alone on this Mac's performance cores, with loads from the first cache." if s.arch == "arm64" else "Cycles are from LLVM's table, for one chip." + (" A vector instruction's are for one register: with m2, m4 or m8 in vsetvli it takes longer." if s.arch == "riscv64" else ""), "lines": out}


def row_of(s, text):
    try:
        x = s.write(text)
        return {"text": x["text"], "id": x["id"], "form": x["form"], "say": x["say"], "brief": next(iter(s.facts(x["form"])["brief"]), None) if x["id"] else None}
    except Refused as err:
        return {"text": text, "id": None, "form": None, "say": str(err), "brief": None}


# ---------------------------------------------------------------- timing

def differs():
    """[{set, form, text, what, chip, measured, said, source}]"""
    return [{"set": "arm64", "form": op, "text": text, "what": {"cycles each": "every"}.get(what, what), "chip": "apple-m3", "measured": mine, "said": theirs, "source": "modelled"} for op, text, what, mine, theirs in atlas.differences()]


def measure(names):
    """Times this Mac's own instructions, all or the ones named, and saves what two runs agree on."""
    import datetime
    import json
    import subprocess
    if not M.has():
        raise Refused("Measuring needs an ARM Mac: x86 code would be translated here, and that times the translator.")
    b = atlas.book("arm64")
    want = {atlas.resolve("arm64", n) or n for n in names}
    for n in want:
        if n not in b.pages:
            raise Refused(f"No ARM instruction is called {n}.")
    forms = [f for f in b.data["forms"] if M.runs(f, M.has()) and (not want or f["m"] in want)]
    if not forms:
        raise Refused("This Mac's chip has none of those.")
    running = subprocess.run(["ps", "-Ao", "command"], capture_output=True, text=True).stdout
    if re.search(r"^\S*python\S* \S*check\.py (.* )?cpu\b.*--grade", running, re.M | re.I):
        raise Refused("perf/check.py is grading the CPU right now, and the two would disturb each other. Try again when it's done.")
    forms += [v for f in forms for v in M.variants(f)]
    say = lambda *a: print(*a, file=sys.stderr, flush=True)  # noqa: E731
    say(f"Timing {len(forms)} forms on {M.chip()}, twice, {datetime.date.today()}")
    got = M.settled(forms, say=say)
    path = atlas.DATA / "timing" / f"{M.slug(M.chip())}.json"
    old = json.loads(path.read_text()) if path.exists() else None
    known = ROOT / "perf/backends/cpu/costs" / path.name
    wrong = [x for x in M.against({**(old["forms"] if old else {}), **got["forms"]}, json.loads(known.read_text())) if not x[-1]] if known.exists() else []
    if wrong:
        raise Refused(f"These don't agree with perf/backends/cpu/costs, so nothing was saved: {wrong}")
    if old:
        for x in M.compare({k: old["forms"][k] for k in got["forms"] if k in old["forms"]}, got["forms"]):
            say("  changed", *x)
    if want and old:
        got = {**old, "forms": {**old["forms"], **got["forms"]}}
    M.save(got, b.data["forms"], path)
    say(f"Saved {len(forms)} forms in {path.relative_to(ROOT)}")
