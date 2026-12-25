"""The atlas itself: finds the instruction sets in this project, and answers about them. It names no hardware.

FORMAT.md says what a set holds; ADDING_AN_ISA.md how to add one. `Set` works from a document alone. A folder whose instructions are too many to keep
written out, or that has a real assembler, gives a subclass instead, which makes the same documents as they are asked for.
"""
from __future__ import annotations

import difflib
import gzip
import importlib.util
import itertools
import json
import re
import subprocess
import sys
import threading
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def beside(name):
    """A file of this folder as the module isa_NAME. Many folders here have a check.py or a cli.py, so none is imported by its bare name."""
    key = f"isa_{name}"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, HERE / f"{name}.py")
        sys.modules[key] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules[key])
    return sys.modules[key]


sys.modules.setdefault("isa_engine", sys.modules[__name__])         # what a book.py imports from
check = beside("check")

NAMED = {"latency": "latency", "lat": "latency", "every": "every", "each": "every", "throughput": "every", "uops": "uops", "uop": "uops", "micro-ops": "uops"}


class Refused(ValueError):
    """Something a person or agent asked for that can't be had, in words they can act on."""


# ---------------------------------------------------------------- finding the sets

_lock = threading.RLock()
_books: dict = {}
_broken: dict = {}
FOLDERS = ROOT                      # tests point this somewhere else


def names():
    """The folders that bring instruction sets: any with isa/book.py or isa/*.isa.json."""
    return sorted({p.parents[1].name for g in ("*/isa/book.py", "*/isa/*.isa.json", "*/isa/*.isa.json.gz") for p in FOLDERS.glob(g)})


class Book:
    """One folder: its sets, and its book.py if it has one."""

    def __init__(self, name):
        self.name, self.dir, self.module = name, FOLDERS / name / "isa", None
        self.sets = []
        if (self.dir / "book.py").exists():
            key = f"isa_book_{name}"
            spec = importlib.util.spec_from_file_location(key, self.dir / "book.py", submodule_search_locations=[str(self.dir)])        # so it can say "from . import"
            self.module = sys.modules[key] = importlib.util.module_from_spec(spec)
            try:
                spec.loader.exec_module(self.module)
                self.sets += self.module.sets()
            except BaseException:
                del sys.modules[key]
                raise
        for f in sorted([*self.dir.glob("*.isa.json"), *self.dir.glob("*.isa.json.gz")]):
            doc = json.loads(gzip.decompress(f.read_bytes()) if f.suffix == ".gz" else f.read_text())
            bad = check.problems(doc)
            if bad:
                raise Refused(f"{f.name} has mistakes in it: {'; '.join(bad[:3])}. All of them: python3 isa/check.py {f}")
            self.sets.append(Set(doc))
        for s in self.sets:
            s.book = self

    def can(self, what):
        return getattr(self.module, what, None)


def books():
    """Every folder that loads. One that doesn't is in broken() and stops nobody else."""
    with _lock:
        for n in names():
            if n not in _books and n not in _broken:
                try:
                    _books[n] = Book(n)
                except Exception as err:  # noqa: BLE001 - a half-written set must not hide the others
                    _broken[n] = f"{type(err).__name__}: {err}"
        return dict(_books)


def broken():
    books()
    return dict(_broken)


def sets(name=None):
    """Every set, or those a name means: a set's id or alias, or a folder."""
    every = [s for b in books().values() for s in b.sets]
    if name in (None, ""):
        return every
    low = str(name).lower()
    got = [s for s in every if low == s.id or low in s.aliases] or [s for s in every if s.book.name == low]
    if not got:
        why = f" {low} doesn't load: {_broken[low]}" if low in _broken else ""
        raise Refused(f"No instruction set is called {name}. There are: {', '.join(s.id for s in every) or 'none'}.{why}")
    return got


def one(name):
    return sets(name)[0]


# ---------------------------------------------------------------- one set

def holds(rows, chip, same):
    """The entries that hold for a chip: one that names it replaces the one for all that is about the same thing (same: the keys that say so)."""
    mine = [x for x in rows if chip in x.get("chips", [])]
    named = {tuple(x.get(k) for k in same) for x in mine}
    return [x for x in rows if "chips" not in x and tuple(x.get(k) for k in same) not in named or chip in x.get("chips", [])]


ABOUT = {"times": ("what", "input", "output", "where", "when", "source"), "state": ("name", "how"), "notes": ("id",), "rules": ("after", "before"), "near": ("set", "id"), "fields": ("name",)}


def briefs(form, chips):
    """A form's times in one row for each chip and source: [{chip, latency, every, uops, bound, high, source}], measured ones first."""
    out = []
    for c in chips:
        rows = [t for t in holds(form.get("times", []), c["id"], ABOUT["times"]) if t.get("value") is not None and not t.get("when")]
        for source in sorted({t["source"] for t in rows}, key=check.SOURCES.index):
            mine = [t for t in rows if t["source"] == source]
            where = mine[0].get("where")                    # the first kind of core stands for the chip
            row = {"chip": c["id"], "source": source, **({"where": where} if where else {})}
            for what in check.TIMES:
                got = [t for t in mine if t["what"] == what and t.get("where") == where]
                sure = [t for t in got if not t.get("bound")] or got
                if sure:
                    top = max(sure, key=lambda t: t["value"])
                    row[what] = top["value"]
                    if top.get("bound"):
                        row.setdefault("bound", {})[what] = top["bound"]
            out.append(row)
    return sorted(out, key=lambda r: check.SOURCES.index(r["source"]))


class Set:
    """An instruction set kept as one document. A subclass that makes its documents as they are asked for replaces what is under "made or kept"."""
    words: dict = {}                # what a person may type -> what the descriptions say; "a|b" for either
    book = None

    def __init__(self, doc):
        self.head = {k: v for k, v in doc.items() if k != "instructions"}
        self.kept = {x["id"]: x for x in doc.get("instructions", [])}
        self.place = {f["id"]: (x["id"], f) for x in self.kept.values() for f in x["forms"]}
        self._facts: dict = {}

    id = property(lambda self: self.head["id"])
    title = property(lambda self: self.head["title"])
    chips = property(lambda self: self.head["chips"])
    bits = property(lambda self: self.head["encoding"].get("bits"))
    order = property(lambda self: self.head["encoding"]["order"])
    aliases = property(lambda self: {a.lower() for a in self.head.get("aliases", [])})

    # ------------------------------------------------ made or kept

    def ids(self):
        return self.kept.keys()

    def row(self, id):
        """What a search needs of an instruction: {id, say, kind, also: [names], forms: [ids, the usual one first]}."""
        x = self.kept[id]
        return {"id": id, "say": x["say"], "kind": x["kind"], "also": [a["id"] for a in x.get("also", [])], "forms": [f["id"] for f in x["forms"]]}

    def page(self, id):
        """The instruction, its forms cut down to a table's rows."""
        x = self.kept[id]
        rows = [{**{k: f[k] for k in ("id", "text", "needs", "here", "width", "absent", "by") if k in f}, "code": self.code(f), "brief": self.facts(f["id"])["brief"]} for f in x["forms"]]
        return {**x, "forms": rows}

    def whole(self, id):
        """What an instruction says for every form: its state, times, rules, notes, units and where it is absent."""
        return self.kept[id]

    def form(self, id):
        """One whole form."""
        return self.place[id][1]

    def of(self, form_id):
        """The instruction a form belongs to, or None."""
        return self.place.get(form_id, (None,))[0]

    def facts(self, form_id):
        """What a search can ask of a form: {reads, writes: names, needs, width, acts, here, brief, differs}."""
        if form_id not in self._facts:
            x, f = self.kept[self.place[form_id][0]], self.place[form_id][1]
            state = [*x.get("state", []), *f.get("state", [])]
            brief = briefs({"times": [*x.get("times", []), *f.get("times", [])]}, self.on(f))
            self._facts[form_id] = {"reads": {s["name"].lower() for s in state if s["how"] != "write"}, "writes": {s["name"].lower() for s in state if s["how"] != "read"}, "needs": f.get("needs", []), "width": f.get("width"), "acts": f.get("acts", []), "here": f.get("here"),
                                    "brief": brief, "differs": apart(brief)}
        return self._facts[form_id]

    def trusted(self):
        """The source a search goes by when none is named: the best one this set has. They are never mixed."""
        if not hasattr(self, "_trusted"):
            got = {b["source"] for id in self.ids() for f in self.row(id)["forms"] for b in self.facts(f)["brief"]}
            self._trusted = min(got, key=check.SOURCES.index, default=None)
        return self._trusted

    def everything(self):
        """Every instruction with its whole forms, for the checker."""
        return self.kept.values()

    def resolve(self, name):
        """The instruction a typed name leads to, or None."""
        low = name.lower()
        for id in self.ids():
            if id.lower() == low:
                return id
        return next((id for id in self.ids() if low in (a.lower() for a in self.row(id)["also"])), None)

    def becomes(self, name):
        """{instruction: form} for something else that turns into it, such as a function's name. A set with none leaves this alone."""
        return {}

    def likely(self, text):
        """How much a line looks like this set's: the likeliest is tried first."""
        return 1 if self.resolve(re.split(r"[\s(]", text.strip())[0]) else 0

    def code(self, f):
        """A form's example as hex bytes."""
        if "code" in f or not self.bits:
            return f.get("code")
        word = int(f["fixed"]["value"], 16) if "fixed" in f else 0
        for x in f.get("fields", []):
            word = put(word, x, x.get("value", x.get("fixed", 0)))
        return word.to_bytes(self.bits // 8, self.order).hex()

    def mask(self, f):
        """(which bits must be so, what they are)."""
        m, v = (int(f["fixed"]["mask"], 16), int(f["fixed"]["value"], 16)) if "fixed" in f else (0, 0)
        for x in f.get("fields", []):
            if "fixed" in x:
                for b in check.bits_of(x):
                    m |= 1 << b
                v = put(v, x, x["fixed"])
        return m, v

    def read(self, code, prefer=None):
        """A line taken apart from its bytes in hex. prefer: the form to keep when several fit."""
        n = self.bits // 8 if self.bits else 0
        if len(code) < n * 2:
            raise Refused(f"Every {self.title} instruction is {n} bytes, {n * 2} hex digits.")
        word, fits = int.from_bytes(bytes.fromhex(code[:n * 2]), self.order), []
        for at, (id, (_, f)) in enumerate(self.place.items()):
            m, v = self.mask(f)
            if m and word & m == v:
                fits.append((id != prefer, -bin(m).count("1"), at, id))
        if not fits:
            raise Refused("Those bits are no instruction this atlas knows.")
        id, f = self.place[min(fits)[3]]
        got = self.line(id, f, code[:n * 2], word) | {"rest": code[n * 2:]}
        return got if prefer else got | self.twins(f, [(self.place[x[3]][1], code[:n * 2]) for x in sorted(fits)])

    def on(self, f):
        """The chips that have a form."""
        gone = {*f.get("absent", []), *self.kept[self.of(f["id"])].get("absent", [])}
        return [c for c in self.chips if c["id"] not in gone]

    def twins(self, f, fits):
        """{others}: what the same line or bytes are on the chips that don't have this form. fits: [(form, code)], the likeliest first."""
        left, out = {c["id"] for c in self.chips} - {c["id"] for c in self.on(f)}, []
        for g, code in fits:
            here = [c for c in self.on(g) if c["id"] in left]
            if here:
                left -= {c["id"] for c in here}
                x = self.read(code, g["id"])
                out.append({k: x[k] for k in ("set", "id", "form", "text", "code")} | {"say": f"What it is on {' and '.join(c['title'] for c in here)}"})
        return {"others": out} if out else {}

    def line(self, id, f, code, word):
        shown = [{**x, "value": check.pull(word, x)} for x in f.get("fields", [])]
        for x in shown:
            x["means"] = x.get("values", {}).get(str(x["value"]), x.get("means", "") if code == f.get("code") else "")
        text = f["text"] if code == self.code(f) else f"{id}({', '.join(x['name'] + '=' + str(x['value']) for x in shown if 'fixed' not in x)})"
        return {"set": self.id, "id": id, "form": f["id"], "text": text, "code": code, "say": self.kept[id]["say"], "fields": shown, **({"fixed": f["fixed"]} if "fixed" in f else {}), "state": [*self.kept[id].get("state", []), *f.get("state", [])]}

    def write(self, text):
        """A line taken apart from its text: NAME, NAME(field=1, other=2), or NAME(1, 2) with every field in order."""
        m = re.fullmatch(r"\s*([\w.+-]+)\s*\(?([^()]*)\)?;?\s*", text)
        id = m and self.resolve(m[1])
        if not id:
            raise Refused(f"{self.title} has no instruction written “{text.strip()[:80]}”.")
        given, got, why = [x.strip() for x in m[2].split(",") if x.strip()], [], None
        for f in self.kept[id]["forms"]:
            free = [x for x in f.get("fields", []) if "fixed" not in x]
            pairs = [x.split("=", 1) for x in given] if all("=" in x for x in given) else [[x["name"], v] for x, v in zip(free, given)] if len(given) == len(free) else None
            names_ = {x["name"].lower(): x for x in free}
            if pairs is None or any(k.strip().lower() not in names_ for k, _ in pairs):
                continue
            word = int.from_bytes(bytes.fromhex(self.code(f)), self.order)
            try:
                for k, v in pairs:
                    word = put(word, names_[k.strip().lower()], number(v, k.strip()), checked=True)
            except Refused as err:                          # too big for this form, but another chip's may hold it
                why = why or err
                continue
            got.append((f, word.to_bytes(self.bits // 8, self.order).hex()))
        if got:
            return self.read(got[0][1], got[0][0]["id"]) | self.twins(got[0][0], got[1:])
        if why:
            raise why
        fs = [", ".join(x["name"] for x in f.get("fields", []) if "fixed" not in x) for f in self.kept[id]["forms"]]
        raise Refused(f"{id} takes its fields by name or all in order: {' or '.join(dict.fromkeys(fs))}.")

    def split(self, code):
        """The parts of bytes that are no instruction, so that they can still be put right. Only for sets that vary in size."""
        return []

    def counts(self):
        """What is covered, for the start page: {title: number}."""
        fs = [self.facts(f) for id in self.ids() for f in self.row(id)["forms"]]
        got = Counter(s for f in fs for s in {b["source"] for b in f["brief"]})
        return {"Instructions": len(self.ids()), "Forms": len(fs), **{f"Forms with {s} times": n for s, n in got.items()}}


def apart(brief):
    """[[what, chip, measured, said, by which source]] where a chip's measured time and a stated one are more than 30% apart."""
    out = []
    for m in (b for b in brief if b["source"] == "measured"):
        for o in (b for b in brief if b["chip"] == m["chip"] and b["source"] in ("modelled", "documented", "simulated")):
            for what in ("latency", "every"):
                x, y = m.get(what), o.get(what)
                if x and y and what not in {**m.get("bound", {}), **o.get("bound", {})} and not 1 / 1.3 < y / x < 1.3:
                    out.append([what, m["chip"], x, y, o["source"]])
    return out


def number(text, name):
    try:
        return int(str(text).strip(), 0)
    except ValueError:
        raise Refused(f"{name} takes a whole number.") from None


def put(word, f, value, checked=False):
    """The word with one field set to a value, as it is meant."""
    bits = check.bits_of(f)
    if checked and not 0 <= value < 1 << len(bits):
        raise Refused(f"{f['name']} has {len(bits)} bit{'s' * (len(bits) > 1)}, so it holds 0 to {(1 << len(bits)) - 1}.")
    if checked and "fixed" in f and value != f["fixed"]:
        raise Refused(f"{f['name']} is always {f['fixed']} here. Flip its bits to reach another instruction.")
    if f.get("inverted"):
        value ^= (1 << len(bits)) - 1
    for i, b in enumerate(reversed(bits)):
        word = word & ~(1 << b) | (value >> i & 1) << b
    return word


# ---------------------------------------------------------------- lines

def hexes(text):
    """(how it was written, hex digits) of pasted bytes or a word, or None. "word" was written in one piece, so where a set's size fits it has its highest digit first."""
    t = text.strip().rstrip(",").lower()
    pieces = re.split(r"[\s,]+", t)
    if len(pieces) > 1 and all(re.fullmatch(r"(0x|\\x)?[0-9a-f]{2}", p) for p in pieces):
        return "bytes", "".join(p[-2:] for p in pieces)
    if re.fullmatch(r"(0x)?([0-9a-f]{2}){2,64}", t) and re.search(r"\d", t):
        return "word", t.removeprefix("0x")
    return None


def look(text, set_=None):
    """One line, or its bytes, taken apart by the set named or the first that takes it."""
    text, why = text.strip(), None
    if not text or len(text) > 300 or "\n" in text:
        raise Refused("Give one instruction, or its bytes in hex.")
    code = hexes(text)
    for s in sorted(sets(set_), key=lambda s: -s.likely(text)):
        try:
            if not code:
                return s.write(text)
            how, h = code
            if how == "word" and len(h) * 4 in getattr(s, "sizes", (s.bits,)) and s.order == "little":        # sizes: those of a set that has a few
                h = bytes.fromhex(h)[::-1].hex()
            got = s.read(h)
            if set_ is None:                                # the same bits can be an instruction elsewhere
                got["others"] = got.get("others", []) + [x for o in sets() if o is not s and (x := tried(o, h))]
            return got
        except Refused as err:
            why = why or err
    if why and set_ is None and len(sets()) > 1 and "has no instruction written" in str(why):         # not one set's word when all were asked
        raise Refused(f"No set here reads this line: “{text[:80]}”.")
    raise why or Refused("There is no instruction set here.")


def tried(s, code):
    """{set, id, text, code} if a set reads those bytes whole."""
    try:
        got = s.read(code)
        return None if got.get("rest") else {k: got[k] for k in ("set", "id", "text", "code")}
    except Refused:
        return None


def change(set_, code, part=0, bit=None, field=None, value=None, form=None):
    """The same bytes with one bit flipped, or one field set, read again. Bits are numbered within the part; a set with a fixed size has one part."""
    s = one(set_)
    if not re.fullmatch(r"([0-9a-f]{2}){1,64}", code or ""):
        raise Refused("code must be the instruction's bytes in hex.")
    try:
        line = s.read(code, form)
    except Refused:
        line = {"fields": [], "parts": s.split(code)}
    parts = [{"code": code[:s.bits // 4], "order": s.order, "fields": line["fields"]}] if s.bits else line["parts"]
    if not 0 <= part < len(parts or []):
        raise Refused(f"There is no part {part} here.")
    at, p = sum(len(x["code"]) for x in parts[:part]), parts[part]
    size, order = len(p["code"]) * 4, p.get("order", "big")
    word = int.from_bytes(bytes.fromhex(p["code"]), order)
    if bit is not None:
        if not 0 <= bit < size:
            raise Refused(f"It has bits 0 to {size - 1}.")
        word ^= 1 << bit
    else:
        f = next((x for x in p.get("fields", []) if x["name"] == field), None)
        if not f:
            raise Refused(f"There is no field called {field} here.")
        word = put(word, f, value, checked=True)
    new = code[:at] + word.to_bytes(size // 8, order).hex() + code[at + size // 4:]
    try:
        return s.read(new, form)
    except Refused as err:
        return {"set": s.id, "id": None, "form": None, "text": "", "code": new, "bad": str(err), "state": [], **({"fields": []} if s.bits else {"parts": s.split(new)})}


# ---------------------------------------------------------------- search

STOP = set("a an the of and or with for to in on that which what is are it its by from instruction instructions how do i does".split())
SIGNS = {">": lambda a, b: a > b + 0.02, "<": lambda a, b: a < b - 0.02, ">=": lambda a, b: a >= b - 0.02, "<=": lambda a, b: a <= b + 0.02, "=": lambda a, b: abs(a - b) < 0.05}
SAID = {"more": ">", "less": "<", "fewer": "<", "at least": ">=", "at most": "<="}
RULES = [
    (r"\bnot on this (?:mac|computer|machine|chip)\b", lambda m: ("here", False)), (r"\b(?:on|has|runs on) this (?:mac|computer|machine|chip)\b|\bhere\b", lambda m: ("here", True)),
    (r"\b(latency|lat|every|each|throughput|uops?|micro-ops)\s*(>=|<=|>|<|=)\s*([\d.]+)", lambda m: ("time", NAMED[m[1]], m[2], float(m[3]))),
    (r"\b(more|less|fewer|at least|at most) (?:than )?([\d.]+) cycles?\b", lambda m: ("time", "latency", SAID[m[1]], float(m[2]))),
    (r"\bneeds[: ]\s*(?!flags\b)([\w.+-]+)", lambda m: ("needs", m[1])), (r"\bkind:([\w-]+)", lambda m: ("kind", m[1])), (r"\bunit:([\w-]+)", lambda m: ("unit", m[1])), (r"\bissued by:? ?([\w-]+)", lambda m: ("issued_by", m[1])),
    (r"\bnote:([\w-]+)", lambda m: ("note", m[1])), (r"\bchip:([\w.-]+)", lambda m: ("chip", m[1])), (r"\bisa:([\w.-]+)", lambda m: ("isa", m[1])),
    (r"\b(measured|modelled|documented|simulated)\b", lambda m: ("source", m[1])), (r"\bdisagrees?\b", lambda m: ("differs",)),
    (r"\bwidth:?\s*(\d+)\b|\b(\d{2,4})[ -]bits? wide\b", lambda m: ("width", int(m[1] or m[2]))), (r"\bfrom memory\b", lambda m: ("acts", "load")), (r"\bto memory\b", lambda m: ("acts", "store")), (r"\bacts:(\w+)", lambda m: ("acts", m[1])),
]


def parse(query, every):
    """(words, conditions, set or None): "reads flags more than 4 cycles" has no words left."""
    q, asks = f" {query.lower()} ", []
    states = sorted({x.lower() for s in every for u in s.head.get("states", []) for x in (u["id"], u.get("title", ""))} - {""}, key=len, reverse=True)
    if states:
        rx = re.compile(r"\b(reads?|uses?|needs?|writes?|sets?|changes?)[: ](?:the )?(" + "|".join(map(re.escape, states)) + r")(?![\w-])")
        while m := rx.search(q):
            asks.append(("writes" if m[1][0] in "wsc" else "reads", m[2]))
            q = q[:m.start()] + " " + q[m.end():]
    for rx, made in RULES:
        while m := re.search(rx, q):
            asks.append(made(m))
            q = q[:m.start()] + " " + q[m.end():]
    words = [w for w in re.split(r"[\s,]+", q) if w and w not in STOP]
    named = next((a[1] for a in asks if a[0] == "isa"), None)
    if named is None and len(words) + len(asks) > 1:
        known = {a: s.id for s in every for a in {s.id, *s.aliases}}
        named = next((known[w] for w in words if w in known), None)
        words = [w for w in words if known.get(w) != named or named is None]
    return words, [a for a in asks if a[0] != "isa"], named


def needs(row):
    """The needs as words: ["one or other"]."""
    return [x if isinstance(x, str) else " or ".join(x["any"]) for x in row.get("needs", [])]


def passes(s, id, form_id, ask, chip=None, source=None):
    """Whether a form meets one condition."""
    what, *rest = ask
    f = s.facts(form_id)
    if what in ("reads", "writes"):
        alias = {u.get("title", u["id"]).lower(): u["id"].lower() for u in s.head.get("states", [])}
        return rest[0] in f[what] or alias.get(rest[0]) in f[what]
    if what == "here":
        return bool(f["here"]) == rest[0]
    if what == "acts":
        return rest[0] in f["acts"]
    if what == "width":
        return f["width"] == rest[0]
    if what == "differs":
        return bool(f["differs"])
    if what == "needs":
        want = rest[0].replace("-", "")
        want = s.words.get("needs " + want, want)
        return any(p.replace("-", "").startswith(want) for x in f["needs"] for y in (x["any"] if isinstance(x, dict) else [x]) for p in y.split("+"))
    if what == "kind":
        return s.row(id)["kind"].startswith(rest[0].replace("-", " "))
    if what == "source":
        return any(b["source"] == rest[0] for b in f["brief"])
    if what == "time":
        t, sign, n = rest
        b = next((b for b in f["brief"] if t in b and b["source"] == source and (chip is None or b["chip"] == chip)), None)
        return b is not None and SIGNS[sign](b[t], n)
    x = s.whole(id)
    if what in ("unit", "issued_by"):
        return any(rest[0] == u.lower().replace(" ", "-") for u in x.get(what, []))
    if what == "chip":
        c = next((c["id"] for c in s.chips if rest[0] in (c["id"].lower(), c["title"].lower().replace(" ", "-"))), None)
        return c is not None and c not in x.get("absent", []) and c not in s.form(form_id).get("absent", [])
    if what == "note":
        return any(rest[0] == n["verdict"].lower().replace(" ", "-") for n in [*x.get("notes", []), *s.form(form_id).get("notes", [])])
    return True


def score(s, x, words, full, exact):
    """(how well an instruction answers the words, why)."""
    id = x["id"].lower()
    if not words:
        return 1, ""
    if x["id"] in exact:
        return (1000, "") if id == full else (950, f"{full} is written with it")
    if len(words) == 1 and id.startswith(full):
        return 600 - 5 * (len(id) - len(full)), ""
    if len(words) == 1 and len(full) > 2 and full in id:
        return (590 if id[1:].startswith(full) else 300) - 5 * (len(id) - len(full)), ""
    hay, lead = f"{id} {x['say']} {x['kind']} {' '.join(x['also'])}".lower(), x["say"].lower()
    ways = [(s.words.get(w) or w).split("|") for w in words]
    if all(w in hay or any(y in hay for y in ys) for w, ys in zip(words, ways)):
        return max(1, 200 - 0.2 * len(lead) + sum(20 for ys in ways if ys[0] in lead[:30]) - 2 * len(id)), ""
    return 0, ""


def find(query, set_=None, limit=60):
    """found(), and when plain words match nothing together, the closest question that does: the fewest words left out, then the narrowest answer.
    What was left out is in `without`."""
    out = found(query, set_, limit)
    words = parse(out["query"], sets(set_))[0]
    if out["hits"] or "line" in out or not 2 <= len(words) <= 6 or not all(re.fullmatch(r"[a-z-]{2,}", w) for w in words):
        return out
    for k in range(1, len(words)):
        tried = []
        for gone in itertools.combinations(words, k):
            got = found(re.sub(r"(?<![\w-])(" + "|".join(map(re.escape, gone)) + r")(?![\w-])", " ", out["query"], flags=re.I), set_, limit)
            if got["hits"]:
                tried.append((got["total"], [words.index(w) for w in gone], gone, got))
        if tried:
            _, _, gone, got = min(tried, key=lambda t: t[:2])
            return {**got, "query": out["query"], "without": list(gone)}
    return out


def found(query, set_=None, limit=60):
    """{hits: [{set, id, say, kind, n, match, form, why, text, brief}], total, forms, asks, line, said, near}. A whole line or bytes are also taken apart, as line."""
    query, out = (query or "").strip(), {"hits": [], "total": 0, "asks": []}
    out["query"] = query
    if hexes(query) or re.search(r"\w+\s+[^\s].*[,\[]|^\w+ [a-z]{1,3}\d+$|^\w+\s*\(.*\)$", query) and not re.search(r"[<>:]", query):
        try:
            out["line"] = look(query, set_)
        except Refused as err:
            if hexes(query) or re.search(r"[\[,(]", query):
                out["said"] = str(err)
    words, asks, named = parse(query, sets(set_))
    full, chip = " ".join(words), next((a[1] for a in asks if a[0] == "chip"), None)
    out["asks"] = [list(a) for a in asks]
    for s in sets(set_ or named):
        exact = {s.resolve(words[0])} - {None} if len(words) == 1 else set()
        became = s.becomes(words[0]) if len(words) == 1 else {}
        source = next((a[1] for a in asks if a[0] == "source"), None) or (s.trusted() if any(a[0] == "time" for a in asks) else None)
        if source and any(a[0] == "time" for a in asks):
            out.setdefault("times_from", {})[s.id] = source
        for id in s.ids():
            x = s.row(id)
            n, why = (900, f"{full} becomes it") if id in became and id not in exact else score(s, x, words, full, exact)
            if n <= 0 or not words and not asks:
                continue
            forms = [f for f in x["forms"] if all(passes(s, id, f, a, chip, source) for a in asks)] if asks else x["forms"]
            if not forms:
                continue
            first = became.get(id) or forms[0]
            fact = s.facts(first)
            if 0 < n < 300 and fact["here"] is False and any(c.get("here") for c in s.chips):
                n -= 60
            out["hits"].append({"set": s.id, "id": id, "say": x["say"], "kind": x["kind"], "n": len(x["forms"]), "match": len(forms), "form": first, "why": why, "score": n})
    out["hits"].sort(key=lambda h: (-h["score"], h["set"], h["id"]))
    if "times_from" in out:
        out["times_from"] = {k: v for k, v in out["times_from"].items() if any(h["set"] == k for h in out["hits"])}
    out["total"], out["forms"] = len(out["hits"]), sum(h["match"] for h in out["hits"])
    if not out["hits"] and "line" not in out and words:
        try:
            out["line"] = look(query, set_)
        except Refused:
            every = [n for s in sets(set_ or named) for n in s.ids()]
            low = {n.lower(): n for n in every}
            out["near"] = [low[n] for n in difflib.get_close_matches(full, low, 5, 0.6)]
    out["hits"] = out["hits"][:limit]
    for h in out["hits"]:
        del h["score"]
        s = one(h["set"])
        f = s.facts(h["form"])
        h |= {"brief": f["brief"][:1], "here": f["here"]}
    return out


# ---------------------------------------------------------------- answers

def page(set_, name):
    """An instruction with its forms as a table's rows. asked is the name that led here."""
    for s in sets(set_):
        id = s.resolve(name or "")
        if id:
            return {"set": s.id, "asked": name, **s.page(id)}
    raise Refused(f"No instruction is called {name}" + (f" in {one(set_).title}" if set_ else "") + ".")


def form(set_, id):
    """One whole form with the example taken apart. What its instruction says for every form is joined to its own."""
    for s in sets(set_):
        up = s.of(id)
        if up:
            f, x = s.form(id), s.whole(up)
            joined = {k: [*x.get(k, []), *f.get(k, [])] for k in ("state", "times", "rules", "notes")}
            source = [*f.get("code_from", []), *x.get("code", [])]          # the form's own first, since the page may cut the list
            joined |= {"code_from": [c for i, c in enumerate(source) if c not in source[:i]]} if source else {}
            if gone := {*x.get("absent", []), *f.get("absent", [])}:         # leave out what is only about chips that don't have this form
                joined = {k: [e for e in v if not e.get("chips") or set(e["chips"]) - gone] for k, v in joined.items()}
            return {**f, **joined, "set": s.id, "of": up, "line": s.read(s.code(f), id), "brief": s.facts(id)["brief"], "differs": s.facts(id)["differs"]}
    raise Refused(f"No form is called {id}.")


def about():
    """Every set's own fields with what is covered."""
    return {"sets": [{**s.head, "book": s.book.name, "counts": s.counts()} for s in sets()], "broken": broken(), "can": {n: [w for w in ("measure", "differs", "listing") if b.can(w)] for n, b in books().items()}}


def book_for(path=None, name=None):
    """The folder that can say what a source file's lines become."""
    able = {n: b for n, b in books().items() if b.can("listing")}
    if name in able:
        return able[name]
    got = [b for b in able.values() if Path(path).suffix.lower() in b.module.SUFFIXES]
    if len(got) != 1:
        raise Refused(f"{'More than one atlas takes' if got else 'No atlas here can say what becomes of'} {Path(path).name}." + (f" Choose with --isa: {', '.join(b.name for b in got)}." if got else ""))
    return got[0]


def listing(path, wanted, options=None, name=None):
    """What lines of a source file become: wanted is [(line, its share of the time or None)]."""
    path = Path(path)
    if not path.is_file():
        raise Refused(f"There is no file {path.absolute()}.")
    b = book_for(path, name if name in books() else one(name).book.name if name else None)
    return b.module.listing(path, wanted, {**(options or {}), **({"set": name} if name and name not in books() else {})})


def of_record(name="last"):
    """The listing of a saved performance record's costliest lines (perf/FORMAT.md)."""
    code = "import sys, json; sys.path.insert(0, sys.argv[1]); import cli\ntry: print(json.dumps(cli.find(sys.argv[2])['record']))\nexcept cli.Refused as e: sys.exit(str(e))"
    r = subprocess.run([sys.executable, "-c", code, str(ROOT / "perf"), name], capture_output=True, text=True)
    if r.returncode:
        raise Refused((r.stderr.strip().splitlines() or ["That record can't be read."])[-1])
    rec = json.loads(r.stdout)
    file = Path(rec["subject"]["file"])
    top = [x for x in sorted(rec["lines"], key=lambda x: -x["share"])[:5] if Path(x["file"]).name == file.name]
    if not top:
        raise Refused("That record names no lines of its own source file.")
    if not file.is_file():
        raise Refused(f"The record is about {file}, which isn't there any more.")
    got = book_for(file, rec["backend"]).module.listing(file, [(x["line"], x["share"]) for x in top], {"detail": rec["target"].get("detail") or "", "target": rec["target"]["name"]})
    import hashlib
    was, now = rec["subject"].get("digest") or "", hashlib.sha256(file.read_bytes()).hexdigest()
    note = "Built again now, so the instructions are today's. The shares are the record's."
    if len(was) >= 8 and not now.startswith(was):
        note += " Check the file hasn't changed since the record was made."
    return got | {"note": " ".join(x for x in (note, got.get("note")) if x)}


def differs():
    """Where a modelled number for a chip is far from a measured one, from every folder that can say."""
    return [x for b in books().values() if b.can("differs") for x in b.module.differs()]
