"""Chip forensics: which die is this, how many units does the full design hold, and which are switched off here.

dies.json is the catalogue: every number with its source. A reading (forensic_read.py) says what one computer answered. judge() puts the two
together. Every conclusion carries its kind: read (the hardware or its driver said so), measured (by timing), documented (a source says so) or
inferred (worked out here).
"""
from __future__ import annotations

import functools
import json
import re
import shlex
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
IDS = {"soc", "brand", "arch", "impl", "revision", "gfx", "family", "model", "uarch", "tt", "pci_device", "cpufamily"}      # name a model, never a unit
MAKERS = ("Apple", "NVIDIA", "AMD", "Intel", "Tenstorrent", "Other")
KINDS = ("read", "measured", "documented", "inferred")
# Anything shaped like the number of one person's chip: UUIDs, long hexadecimal, serials in capitals and digits.
SECRET = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-|GPU-[0-9a-f]|(?<![0-9a-zA-Z])(0x)?[0-9a-fA-F]{12,}(?![0-9a-zA-Z])|(?<![A-Za-z0-9])(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{10,}(?![A-Za-z0-9])|\d{10,}")
WORDS = re.compile(r"serial|uuid|ecid|udid|unique.?id|die.?id", re.I)


ME = "python3 " + shlex.quote(str(Path(__file__).resolve().parents[1] / "explorer.py"))
MAKE = f"This makes one for a Mac: {ME} forensics --save reading.json. On a computer with an NVIDIA card, forensics/nvidia_probe.py does."


class Refused(ValueError):
    pass


@functools.lru_cache(maxsize=1)
def catalogue():
    return json.loads((HERE / "dies.json").read_text(encoding="utf-8"))


def die(ident):
    got = next((d for d in catalogue()["dies"] if ident.lower().replace(" ", "") in (d["id"], d["name"].lower().replace(" ", ""))), None)
    if not got:
        raise Refused(f"There is no die called {ident} here. `forensics dies` lists them.")
    return got


def source(key):
    """A source as {kind, text, link}. Keys are dies.json's: a name in its list, name#page=N, a link, or 'inferred: how'."""
    if key.startswith("inferred"):
        return {"kind": "inferred", "text": key.partition(":")[2].strip(), "link": None}
    if key.startswith("http"):
        return {"kind": "documented", "text": key.split("/")[2], "link": key}
    name, _, page = key.partition("#")
    title, link = catalogue()["sources"][name]
    return {"kind": "read" if name.startswith("io-") else "documented", "text": title + (f", p. {page.partition('=')[2]}" if page else ""),
            "link": (link + (f"#{page}" if page else "")) if link.startswith("http") else None}


# ---------------------------------------------------------------- readings

def words(text, most=600):
    """Text from a reading, or None when it could hold a number that names one unit."""
    if not isinstance(text, str) or SECRET.search(text) or WORDS.search(text):
        return None
    return "".join(c for c in text if c.isprintable())[:most]


def whole(x, most=10 ** 7):
    return x if isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= most else None


def clean(reading):
    """The reading again, built from the fields known here and nothing else. So a serial number that got into a file can't get out of it."""
    if not isinstance(reading, dict) or reading.get("format") != "chip-reading/1" or not isinstance(reading.get("chips"), list):
        raise Refused(f"This isn't a reading. {MAKE}")
    levels, out = catalogue()["levels"], []
    for c in reading["chips"][:64]:
        if not isinstance(c, dict):
            continue
        ids = {k: v for k, v in (c.get("ids") or {}).items() if k in IDS and (words(v, 60) if isinstance(v, str) else whole(v, 2 ** 32)) is not None}
        units = []
        for u in (c.get("units") or [])[:40]:
            if not isinstance(u, dict) or u.get("level") not in levels:
                continue
            groups = u.get("groups")
            if groups is not None:
                groups = [None if g is None else [int(bool(x)) for x in g[:256]] for g in groups[:256] if g is None or isinstance(g, list)] if isinstance(groups, list) else None
            units.append({"level": u["level"], "on": whole(u.get("on")), "design": whole(u.get("design")), "groups": groups,
                          "kind": u["kind"] if u.get("kind") in KINDS else "read", "how": words(u.get("how")) or ""})
        out.append({"maker": c.get("maker") if c.get("maker") in MAKERS else "Other", "kind": words(c.get("kind"), 20) or "", "name": words(c.get("name"), 80),
                    "ids": ids, "units": units, "notes": [x for x in map(words, (c.get("notes") or [])[:20]) if x], "partial": bool(c.get("partial")),
                    "parts": whole(c.get("parts"), 64) or 1})
    return {"format": "chip-reading/1", "tested": bool(reading.get("tested")), "example": bool(reading.get("example")), "chips": out}


# ---------------------------------------------------------------- the verdict

def same(a, b):
    """'NVIDIA GeForce RTX 4090' and 'GeForce RTX 4090' are one name; 'RTX 4090' and 'RTX 4090 D' are not."""
    def bare(x):
        x = re.sub(r"\s*\(.*\)$|, firmware.*$", "", x)                    # what the catalogue adds to a name
        x = re.sub(r"^(nvidia|amd|apple|tesla)\s+", "", x.lower().strip())
        x = re.sub(r"\s*(generation|workstation edition|server edition|max-q workstation edition|\d+-core processor)$", "", x)
        return re.sub(r"[\s-]+", " ", x)
    return bare(a) == bare(b)


def find(chip):
    """The die, and what gave it away."""
    ids, dies = chip["ids"], catalogue()["dies"]
    for d in dies:
        m = d["match"]
        if "soc" in m and ids.get("soc") in m["soc"]:
            return d, "read", f"The system calls the chip {ids['soc']}, which is {d['name']}."
        if "arch" in m and (ids.get("arch"), ids.get("impl")) == (m["arch"], m["impl"]):
            return d, "read", f"The driver gives architecture {m['arch']:#x}, implementation {m['impl']}, which is {d['name']} in NVIDIA's headers."
        if ids.get("pci_device") in m.get("pci", ()):
            return d, "read", f"Its PCI number is {ids['pci_device']}, which the PCI ID list gives as {d['name']}."
        if "gfx" in m and ids.get("gfx") in m["gfx"]:
            return d, "read", f"The driver gives instruction set number {ids['gfx']}, which among the dies here only {d['name']} has."
        if "tt" in m and ids.get("tt") == m["tt"]:
            return d, "read", f"The report calls it {ids['tt']}, which is {d['name']}."
        if "uarch" in m and ids.get("uarch") == m["uarch"]:
            return d, "inferred", f"Family {ids.get('family')}, model {ids.get('model')} and the size of the L3 fit {d['name']}."
    for d in dies:
        for p in d["products"] if chip["name"] else []:
            if d["maker"] == chip["maker"] and same(p["name"], chip["name"]):
                return d, "documented", f"It calls itself {chip['name']}, and that is cut from {d['name']}. The chip's own number wasn't available."
        if d["maker"] == "Apple" and chip["name"] == d["name"]:
            return d, "documented", f"It calls itself {chip['name']}."
    return None, None, None


def judge(chip, timing=None):
    """What one chip is: {die, levels, off, products, sure, evidence, disagreements}."""
    levels, d = catalogue()["levels"], None
    d, kind, why = find(chip)
    out = {"name": chip["name"], "maker": chip["maker"], "die": d and d["id"], "die_name": d and d["name"], "per": d and d["per"], "partial": chip["partial"], "levels": [], "off": [],
           "products": [], "evidence": [], "disagreements": [], "notes": list(chip["notes"]) + (d["notes"] if d else []), "disputes": d["disputes"] if d else []}
    if d:
        out["evidence"].append({"kind": kind, "text": why})
    want = d["match"].get("cpufamily") if d else None
    if want and chip["ids"].get("cpufamily"):
        if chip["ids"]["cpufamily"] == want:
            out["evidence"].append({"kind": "read", "text": f"The CPU family, {want:#x}, is the one Apple's header has for {d['family']}."})
        else:
            out["disagreements"].append(f"The CPU family is {chip['ids']['cpufamily']:#x}, but {d['name']} has {want:#x}.")
    design = d["design"] if d else {}
    if d and chip["maker"] == "NVIDIA":
        chip = {**chip, "units": [{**u, "groups": fitted(u["groups"], d["layout"], u["level"])} for u in chip["units"]]}
    # Linux shows each half of an MI250X as a GPU; a processor may carry several CCDs. The catalogue counts one package, or one CCD.
    scale = Fraction(chip["parts"])
    if d and d["per"] == "package":
        for u in chip["units"]:
            full = design.get(u["level"], [0])[0]
            if u["level"] == "cu" and u["design"] and full and full % u["design"] == 0:
                scale = Fraction(u["design"], full)
    if scale != 1:
        out["notes"].append(f"This is {scale.numerator} of the {scale.denominator} dies in the package." if scale < 1 else f"The counts are for {scale} dies together.")
    out["scale"] = [scale.numerator, scale.denominator]
    read_design = agreed = False
    seen = {u["level"]: u for u in chip["units"]}
    for lv in [x for x in levels if x in design or x in seen]:
        u, (book, src) = seen.get(lv), design.get(lv, (None, None))
        book = None if book is None else book * scale
        own = u and u["design"]
        full = own if own is not None else (int(book) if book is not None and book.denominator == 1 else None)
        on = u["on"] if u else None
        row = {"level": lv, "one": levels[lv][0], "many": levels[lv][1], "about": levels[lv][2], "on": on, "full": full, "off": full - on if None not in (full, on) else None,
               "on_kind": u["kind"] if u and on is not None else None, "on_how": u["how"] if u else None,
               "full_kind": "read" if own is not None else (source(src)["kind"] if full is not None else None), "full_source": source(src) if src else None}
        if own is not None and book is not None:
            read_design = True
            if own == book:
                agreed = True
            else:
                out["disagreements"].append(f"The hardware's driver says the design has {own} {levels[lv][1]}; the catalogue says {int(book)}, from {source(src)['text']}.")
        if row["off"] is not None and row["off"] < 0:
            out["disagreements"].append(f"{on} {levels[lv][1]} are on, more than the {full} the design is said to have. One of the two is wrong.")
        out["levels"].append(row)
        if u and u["groups"]:
            out["off"].append({"level": lv, "one": levels[lv][0], **places(u["groups"], full)})
    if d:
        for p in d["products"]:
            at = {k: (seen[k]["on"], v[0] * scale) for k, v in p["on"].items() if k in seen and seen[k]["on"] is not None}
            miss = [f"{levels[k][1]}: {int(want)} in the product, {got} here" for k, (got, want) in at.items() if got != want]
            core = [k for k in at if k in ("sm", "cu", "gpu_core", "core", "tensix")]
            out["products"].append({"name": p["name"], "fits": bool(core) and not miss and not chip["partial"], "named": bool(chip["name"]) and same(p["name"], chip["name"]),
                                    "compared": list(at), "not_compared": [k for k in p["on"] if k not in at], "misses": miss})
        named = min((p for p in out["products"] if p["named"]), key=lambda p: bool(p["misses"]), default=None)
        if named and named["misses"] and not chip["partial"]:
            out["disagreements"].append(f"It calls itself {chip['name']}, but the counts differ: {'; '.join(named['misses'])}.")
    out["products"].sort(key=lambda p: (not p["named"], not p["fits"], -len(p["compared"])))
    for u in chip["units"]:
        if u["how"]:
            out["evidence"].append({"kind": u["kind"], "text": u["how"]})
    if timing:
        out["evidence"] += timed(timing, seen, out["disagreements"])
        out["timing"] = timing
    out["scope"] = SCOPE
    out["sure"], out["why"] = sure(out, kind, read_design, agreed, d, chip)
    return out


def fitted(groups, layout, level):
    """TPC masks cut to the die's own GPCs. The driver counts slots by the largest die of the family, so a smaller one gets places that don't exist."""
    if not groups or layout["levels"].index(level) != 1:
        return groups
    many, room = layout["each"][:2]
    groups = [g and g[:max([room] + [i + 1 for i, x in enumerate(g) if x])] for g in groups]
    return groups + [None] * (many - len(groups))


def places(groups, full):
    """Which slots are off, by position, where the hardware gives a mask. A group that is None has no slot on, or can't be seen."""
    off = [[i, j] for i, g in enumerate(groups) for j, x in enumerate(g or []) if not x]
    missing = [i for i, g in enumerate(groups) if g is None]
    return {"groups": groups, "slots": off, "missing": missing, "slots_seen": sum(len(g or []) for g in groups), "full": full}


SCOPE = "for the die and what is switched on; a spare the driver never mentions would not show"


def sure(out, kind, read_design, agreed, d, chip):
    if not d:
        return "unknown", "This chip isn't in the catalogue, so only the counts it gives are shown."
    if chip["partial"]:
        return "low", "Only a part of the chip can be seen from here, so units that are missing may just belong to someone else."
    if out["disagreements"]:
        return "low", "Two pieces of evidence disagree. They are listed."
    if kind == "read" and read_design and agreed:
        return "high", "The chip's own number names the die, its driver says how many units the design has, and the catalogue, from another source, says the same."
    if kind == "read":
        return "medium", "The chip's own number names the die. How many units the design has comes from the catalogue, not from the hardware."
    return "low", "The die is worked out from the name or from sizes. The chip's own number wasn't available."


def timed(t, seen, disagree):
    """Timing as evidence, compared with what the software said."""
    out = []
    c = t.get("clusters")
    if c and c.get("groups"):
        text = f"Passing a cache line between cores splits them into {len(c['groups'])} groups: {'; '.join(', '.join(map(str, g)) for g in c['groups'])}. Inside a group a round trip takes {c['inside']:.0f} ns, across {c['across']:.0f} ns."
        out.append({"kind": "measured", "text": text})
        cores = sum(seen[k]["on"] or 0 for k in ("p_core", "e_core") if k in seen)
        if cores and cores != sum(map(len, c["groups"])):
            disagree.append(f"Timing reached {sum(map(len, c['groups']))} cores and the system reports {cores}.")
    elif c:
        out.append({"kind": "measured", "text": c["why"]})
    for who, lv in (("fast", "pl2_mb"), ("slow", "el2_mb")):
        s = (t.get("sizes") or {}).get(who)
        if not s:
            continue
        name = "performance" if who == "fast" else "efficiency"
        size = lambda b: f"{b / 2 ** 20:g} MB" if b >= 2 ** 20 else f"{b / 1024:g} KB"          # noqa: E731
        rises = "; ".join(f"from {x['from_ns']:g} ns at {size(x['bytes'])} to {x['to_ns']:g} ns at {size(x['until'])}" for x in s["steps"])
        text = f"On the {name} cores a load gets slower {rises}." if rises else f"On the {name} cores no clear step was found."
        told = seen[lv]["on"] * 2 ** 20 if lv in seen and seen[lv]["on"] else None
        if told and rises:                                              # a cache this big ends inside one of the rises, or the software and the timing disagree
            hit = any(x["bytes"] <= told * 1.25 and told <= x["until"] for x in s["steps"])      # 1.25: the sizes tried are up to that far apart
            text += f" The {told // 2 ** 20} MB of L2 the system reports ends at or inside a rise, give or take one of the sizes tried, which fits." if hit else f" No rise is where the {told // 2 ** 20} MB of L2 the system reports would end, so timing doesn't confirm it."
        out.append({"kind": "measured", "text": text})
    return out


def verdict(reading, timing=None):
    reading = clean(reading)
    return {"format": "chip-verdict/1", "example": reading["example"], "tested": reading["tested"], "chips": [judge(c, timing if i == 0 else None) for i, c in enumerate(reading["chips"])]}


# ---------------------------------------------------------------- the same facts in the shared format (chips/<id>.json)

def export(d):
    levels, units, facts = catalogue()["levels"], [], []
    order = d["layout"]["levels"]
    for lv, (n, src) in d["design"].items():
        i = order.index(lv) if lv in order else 0
        parent = next((x for x in reversed(order[:i]) if x in d["design"]), None)
        s = source(src)
        units.append({"id": lv, "name": levels[lv][0], "parent": parent, "count": n if not lv.endswith(("_mb", "_bits")) else 1, "about": levels[lv][2] + "."})
        facts.append({"unit": lv, "name": f"In the full design, one {d['per']}", "value": n, "unit_of": levels[lv][1], "kind": "documented" if s["kind"] != "inferred" else "modelled",
                      "source": s["link"] or s["text"], **({"note": f"Inferred: {s['text']}"} if s["kind"] == "inferred" else {})})
    for p in d["products"]:
        for lv, (n, src) in p["on"].items():
            s = source(src)
            facts.append({"unit": lv if lv in d["design"] else None, "name": f"On in {p['name']}", "value": n, "unit_of": levels[lv][1], "kind": "documented" if s["kind"] != "inferred" else "modelled",
                          "source": s["link"] or s["text"], **({"note": f"Inferred: {s['text']}"} if s["kind"] == "inferred" else {})})
    for x in d["disputes"]:
        for v, src in x["values"]:
            s = source(src)
            facts.append({"unit": None, "name": f"Sources disagree: {x['what']}", "value": v, "unit_of": "", "kind": "documented" if s["kind"] != "inferred" else "modelled", "source": s["link"] or s["text"], "note": x["note"]})
    return {"id": f"die-{d['id']}", "name": f"{d['name']} (the die)", "maker": d["maker"], "kind": {"soc": "cpu"}.get(d["kind"], d["kind"]), "page": f"/forensics/#die={d['id']}", "units": units, "facts": facts, "curves": []}
