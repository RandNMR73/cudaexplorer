"""Checks an instruction set against FORMAT.md:  python3 isa/check.py NAME   (a set, a folder, or a .json file; all of them when left out)

It reads every instruction and form, whether they come from a file or are made as they are asked for, and says what is missing or wrong, then what is covered.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path

SOURCES = ("measured", "sampled", "translated", "modelled", "simulated", "recorded", "documented")
EFFECTS, LEVELS, CLOSE = ("stalls", "old", "undefined", "hangs"), ("good", "partly", "bad", "unknown"), ("same", "near", "partly")
TIMES = {"latency": "Latency", "every": "One every", "uops": "Micro-ops"}
ACTS = ("load", "store", "branch", "barrier", "privileged")
ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+:-]*")
NUM = (int, float)
ANY = {"chips": list, "by": str, "ref": str}
# what each thing may hold; a name with ! must be there
SET = {"format!": int, "id!": str, "title!": str, "aliases": list, "about!": str, "chips!": list, "encoding!": dict, "sources!": dict, "units": list, "states": list, "times": dict, "notes": dict, "kinds": list, "try": list, "home": str, "caveats": list}
LISTS = {"state": list, "times": list, "rules": list, "notes": list, "near": list, "absent": list, "by": str, "ref": str}
INSTRUCTION = {"id!": str, "say!": str, "kind!": str, "detail": str, "also": list, "unit": list, "issued_by": list, "forms!": list, "code": list, **LISTS}
FORM = {"id!": str, "text!": str, "code": str, "fields": list, "parts": list, "fixed": dict, "needs": list, "here": bool, "width": int, "acts": list, "code_from": list, **LISTS}
FIELD = {"name!": str, "low": int, "width": int, "bits": list, "fixed": int, "values": dict, "signed": bool, "inverted": bool, "means": str, "say": str, "value": int, "chips": list}
PART = {"name!": str, "code!": str, "order": str, "say": str, "fields": list}
ENTRY = {
    "state": {"name!": str, "how!": str, "implicit": bool, "when": str, "role": str, **ANY},
    "times": {"what!": str, "value": NUM, "high": NUM, "bound": str, "text": str, "unit": str, "input": str, "output": str, "where": str, "when": str, "why": str, "spread": NUM, "source": str, **ANY},
    "rules": {"after!": str, "before!": str, "effect!": str, "need": str, "say": str, **ANY},
    "notes": {"id!": str, "verdict!": str, "level!": str, "say": str, "evidence": str, **ANY},
    "code": {"say!": str, "lines": list, "needs": str, **ANY},
    "near": {"set!": str, "id!": str, "close!": str, "say": str, "text": str, **ANY},
    "also": {"id!": str, "say": str, "code": str},
}


def shape(x, spec, at, out):
    """Wrong or missing keys and types, as sentences in out. False when it is no object at all."""
    if not isinstance(x, dict):
        out.append(f"{at} must be an object")
        return False
    known = {k.rstrip("!"): t for k, t in spec.items()}
    for k, v in x.items():
        if k not in known:
            out.append(f"{at}.{k} isn't in the format")
        elif not isinstance(v, known[k]) or isinstance(v, bool) and known[k] in (int, NUM):
            if not (v is None and k in ("value", "here", "bits")):
                out.append(f"{at}.{k} has the wrong type ({type(v).__name__})")
    out += [f"{at} has no {k[:-1]}" for k in spec if k.endswith("!") and k[:-1] not in x]
    return True


def bits_of(f):
    """The field's bits, highest first."""
    return f["bits"] if "bits" in f else list(range(f["low"] + f["width"] - 1, f["low"] - 1, -1))


def head(d):
    """Problems of a set's own fields."""
    out = []
    if not shape(d, SET, "the set", out) or out:
        return out
    if d["format"] != 1:
        out.append("format must be 1")
    if not re.fullmatch(r"[a-z0-9_][a-z0-9_.-]*", d["id"]):
        out.append(f"id {d['id']!r} must be lower-case letters, digits, _ . or -")
    for i, c in enumerate(d["chips"]):
        shape(c, {"id!": str, "title!": str, "detail": str, "here": bool}, f"chips[{i}]", out)
    if not d["chips"]:
        out.append("chips is empty: name at least one")
    shape(d["encoding"], {"bits": int, "order!": str}, "encoding", out)
    if d["encoding"].get("order") not in ("little", "big"):
        out.append("encoding.order must be little or big")
    bits = d["encoding"].get("bits")
    if bits is not None and (bits < 8 or bits % 8):
        out.append("encoding.bits must be a multiple of 8")
    for k, v in d["sources"].items():
        shape(v, {"title!": str, "url": str, "version": str, "licence": str, "detail": str}, f"sources.{k}", out)
    for key in ("units", "states"):
        for i, u in enumerate(d.get(key, [])):
            shape(u, {"id!": str, "title": str, "about": str}, f"{key}[{i}]", out)
    for k, v in d.get("times", {}).items():
        shape(v, {"title!": str, "unit": str, "about": str}, f"times.{k}", out)
    for k, v in d.get("notes", {}).items():
        shape(v, {"title!": str, "about": str}, f"notes.{k}", out)
    out += [f"try[{i}] must be [query, what it shows]" for i, t in enumerate(d.get("try", [])) if not isinstance(t, list) or len(t) != 2]
    return out


class Checker:
    def __init__(self, set_, others=None):
        """others: {set: the ids it has}, for links between sets."""
        self.d, self.others, self.out = set_, others or {}, []
        self.chips, self.units = {c["id"] for c in set_["chips"]}, {u["id"] for u in set_.get("units", [])}
        self.states, self.ids, self.forms, self.count = {s["id"] for s in set_.get("states", [])}, set(), set(), Counter()

    def say(self, text):
        self.out.append(text)

    def common(self, x, at):
        for c in [*x.get("chips", []), *x.get("absent", [])]:
            if c not in self.chips:
                self.say(f"{at} names the chip {c}, which the set doesn't list")
        if x.get("by") is not None and x["by"] not in self.d["sources"]:
            self.say(f"{at}.by is {x['by']!r}, which isn't in the set's sources")

    def entries(self, kind, rows, at):
        for i, x in enumerate(rows):
            here = f"{at}[{i}]"
            n = len(self.out)
            if not shape(x, ENTRY[kind], here, self.out) or len(self.out) > n:
                continue
            self.common(x, here)
            self.count[kind] += 1
            if kind == "state" and x["how"] not in ("read", "write", "both"):
                self.say(f"{here}.how must be read, write or both")
            if kind == "state" and x.get("implicit") and self.states and x["name"] not in self.states:
                self.say(f"{here} touches {x['name']!r}, which isn't in the set's states")
            if kind == "times":
                self.time(x, here)
            if kind == "rules" and x["effect"] not in EFFECTS:
                self.say(f"{here}.effect must be one of {', '.join(EFFECTS)}")
            if kind == "notes" and x["id"] not in self.d.get("notes", {}):
                self.say(f"{here}.id is {x['id']!r}, which isn't in the set's notes")
            if kind == "notes" and x["level"] not in LEVELS:
                self.say(f"{here}.level must be one of {', '.join(LEVELS)}")
            if kind == "near" and x["close"] not in CLOSE:
                self.say(f"{here}.close must be one of {', '.join(CLOSE)}")
            if kind == "near" and x["set"] in self.others and x["id"] not in self.others[x["set"]]:
                self.say(f"{here} leads to {x['set']}/{x['id']}, which isn't there")

    def time(self, x, at):
        if x["what"] not in TIMES and x["what"] not in self.d.get("times", {}):
            self.say(f"{at}.what is {x['what']!r}: use {', '.join(TIMES)} or describe it in the set's times")
        if x.get("value") is None and not x.get("text"):
            if not x.get("why"):
                self.say(f"{at} has no value and no why")
            return
        if x.get("source") not in SOURCES:
            self.say(f"{at} is a time without a source: say {', '.join(SOURCES)}")
        elif x["source"] in ("documented", "modelled") and not x.get("by"):
            self.say(f"{at} is {x['source']} but doesn't say by what (by)")
        if x.get("bound") not in (None, "most", "least"):
            self.say(f"{at}.bound must be most or least")
        if x.get("value") is not None and (x["value"] < 0 or x.get("high", x["value"]) < x["value"]):
            self.say(f"{at} has a value below 0 or a high below its value")
        self.count[f"times {x.get('source')}"] += 1

    def fields(self, rows, size, at):
        """The fields of one word; {bit: field} of what they hold."""
        taken = {}
        for i, f in enumerate(rows):
            here, n = f"{at}.fields[{i}]", len(self.out)
            if not shape(f, FIELD, here, self.out) or len(self.out) > n:
                continue
            if "bits" not in f and ("low" not in f or "width" not in f):
                self.say(f"{here} needs low and width, or bits")
                continue
            self.common(f, here)
            bits = bits_of(f)
            if not bits or min(bits) < 0 or max(bits) >= size or len(set(bits)) != len(bits):
                self.say(f"{here} ({f['name']}) has bits outside 0 to {size - 1}, or one twice")
                continue
            for b in bits:
                for c in f.get("chips", sorted(self.chips)):
                    if (b, c) in taken:
                        self.say(f"{here} ({f['name']}) and {taken[b, c]} both hold bit {b}")
                        break
                    taken[b, c] = f["name"]
            for v in [f.get("fixed"), f.get("value"), *f.get("values", {})]:
                try:
                    ok = v is None or 0 <= int(v) < 1 << len(bits)
                except ValueError:
                    ok = False
                if not ok:
                    self.say(f"{here} ({f['name']}) can't hold {v} in {len(bits)} bits")
        return taken

    def hexed(self, text, at):
        if not re.fullmatch(r"([0-9a-f]{2})+", text or ""):
            self.say(f"{at} must be whole bytes in lower-case hex")
            return None
        return bytes.fromhex(text)

    def form(self, f, at):
        n, bits = len(self.out), self.d["encoding"].get("bits")
        if not shape(f, FORM, at, self.out) or len(self.out) > n:
            return
        if f["id"] in self.forms or not ID.fullmatch(f["id"]):
            self.say(f"{at}.id {f['id']!r} is used twice, or has characters a link can't hold")
        self.forms.add(f["id"])
        self.common(f, at)
        self.count["forms"] += 1
        code = self.hexed(f["code"], f"{at}.code") if "code" in f else None
        if bits:
            if "parts" in f:
                self.say(f"{at} has parts, but every instruction of this set has {bits} bits: use fields")
            if "fields" not in f and code is None:
                self.say(f"{at} has neither code nor fields")
            if code is not None and len(code) * 8 != bits:
                self.say(f"{at}.code isn't {bits} bits")
                return
            self.fields(f.get("fields", []), bits, at)
            if code is not None and len(self.out) == n:
                word = int.from_bytes(code, self.d["encoding"]["order"])
                for x in f.get("fields", []):
                    if "fixed" in x and pull(word, x) != x["fixed"]:
                        self.say(f"{at}.code has {pull(word, x)} in {x['name']}, which is fixed at {x['fixed']}")
                    if "value" in x and pull(word, x) != x["value"]:
                        self.say(f"{at}.code has {pull(word, x)} in {x['name']}, not {x['value']}")
            if "fixed" in f and shape(f["fixed"], {"mask!": str, "value!": str}, f"{at}.fixed", self.out) and code is not None:
                if int.from_bytes(code, self.d["encoding"]["order"]) & int(f["fixed"]["mask"], 16) != int(f["fixed"]["value"], 16):
                    self.say(f"{at}.code doesn't have the bits of its own fixed")
        else:
            if "fields" in f:
                self.say(f"{at} has fields, but instructions of this set vary in size: put them in parts")
            if code is None:
                self.say(f"{at} has no code")
            joined = ""
            for i, p in enumerate(f.get("parts", [])):
                here, m = f"{at}.parts[{i}]", len(self.out)
                if not shape(p, PART, here, self.out) or len(self.out) > m:
                    continue
                joined += p["code"]
                if p.get("order", "big") not in ("little", "big"):
                    self.say(f"{here}.order must be little or big")
                m = len(self.out)
                self.fields(p.get("fields", []), len(p["code"]) * 4, here)
                word = int.from_bytes(bytes.fromhex(p["code"]), "little" if p.get("order") == "little" else "big") if len(self.out) == m else None
                for x in p.get("fields", []) if word is not None else []:
                    if "value" in x and pull(word, x) != x["value"]:
                        self.say(f"{here} has {pull(word, x)} in {x['name']}, not {x['value']}")
            if f.get("parts") and joined != f.get("code"):
                self.say(f"{at}: the parts' bytes don't join up to its code")
        for x in f.get("needs", []):
            if not isinstance(x, str) and not (isinstance(x, dict) and list(x) == ["any"] and isinstance(x["any"], list)):
                self.say(f"{at}.needs must hold names, or {{any: [names]}}")
        self.say_not(set(f.get("acts", [])) - set(ACTS), f"{at}.acts")
        self.lists(f, at)

    def say_not(self, wrong, at):
        if wrong:
            self.say(f"{at} has {', '.join(sorted(map(str, wrong)))}, which isn't in the format")

    def lists(self, x, at):
        for k in ("state", "times", "rules", "notes", "near"):
            self.entries(k, x.get(k, []), f"{at}.{k}")
        for k in ("code", "code_from"):
            if isinstance(x.get(k), list):
                self.entries("code", x[k], f"{at}.{k}")

    def instruction(self, x):
        at, n = str(x.get("id") if isinstance(x, dict) else "an instruction"), len(self.out)
        if not shape(x, INSTRUCTION, at, self.out) or len(self.out) > n:
            return
        if x["id"] in self.ids or not ID.fullmatch(x["id"]):
            self.say(f"{at}: the id is used twice, or has characters a link can't hold")
        self.ids.add(x["id"])
        self.count["instructions"] += 1
        self.common(x, at)
        if not x["say"].strip():
            self.count["not described"] += 1
        if self.d.get("kinds") and x["kind"] not in self.d["kinds"]:
            self.say(f"{at}.kind is {x['kind']!r}, which isn't in the set's kinds")
        if self.units:
            self.say_not(set(x.get("unit", [])) - self.units, f"{at}.unit")
        self.entries("also", x.get("also", []), f"{at}.also")
        if not x["forms"]:
            self.say(f"{at} has no forms")
        for f in x["forms"]:
            self.form(f, f"{at}/{f.get('id') if isinstance(f, dict) else '?'}")
        self.lists(x, at)


def pull(word, f):
    """A field's value in a word, as it is meant."""
    v = 0
    for b in bits_of(f):
        v = v << 1 | word >> b & 1
    return v ^ ((1 << len(bits_of(f))) - 1) if f.get("inverted") else v


def check(set_, instructions, others=None):
    """(problems, counts) of a set's head and its instructions, each with its whole forms."""
    bad = head(set_)
    if bad:
        return bad, Counter()
    c = Checker(set_, others)
    for x in instructions:
        c.instruction(x)
    return c.out, c.count


def problems(doc):
    """What is wrong with a whole set kept as one document."""
    if not isinstance(doc, dict):
        return ["a set must be an object"]
    if not isinstance(doc.get("instructions"), list):
        return ["the set has no list of instructions"]
    return check({k: v for k, v in doc.items() if k != "instructions"}, doc["instructions"])[0]


def main(argv):
    if argv and argv[0].endswith(".json"):
        doc = json.loads(Path(argv[0]).read_text())
        bad = problems(doc)
        print("\n".join(bad[:40]) or f"{doc['title']}: {len(doc['instructions'])} instructions, nothing wrong")
        return 1 if bad else 0
    if "isa_engine" not in sys.modules:
        spec = importlib.util.spec_from_file_location("isa_engine", Path(__file__).resolve().parent / "engine.py")
        sys.modules["isa_engine"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules["isa_engine"])
    engine = sys.modules["isa_engine"]
    names, worst = argv or [None], 0
    for name in names:
        for s in engine.sets(name):
            others = {o.id: o.ids() for o in engine.sets() if o.id != s.id}
            bad, n = check(s.head, s.everything(), others)
            print(f"{s.title}: " + ", ".join(f"{v:,} {k}" for k, v in n.items() if not k.startswith("times")))
            times = [f"{v:,} {k[6:]}" for k, v in n.items() if k.startswith("times ")]
            print("  times: " + (", ".join(times) or "none"))
            for b in bad[:40]:
                print("  " + b)
            if len(bad) > 40:
                print(f"  and {len(bad) - 40} more")
            worst |= bool(bad)
            if not bad:
                print("  Nothing wrong.")
    for name, err in engine.broken().items():
        print(f"{name} doesn't load: {err}")
        worst = 1
    return worst


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
