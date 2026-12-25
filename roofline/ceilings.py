"""The most each chip can do: arithmetic by type, and bytes a second at each level. FORMAT.md has the shape.

Nothing here is a second set of numbers. A ceiling is a fact of chips/ID.json, the same that the chip pages show and that the limits of `why`, `next` and
`goals` rest on, or a few of them multiplied, and it says which. Only this Mac's bandwidths by mix and its rates by type are measured by this folder's own
measure_mac.py, because no other file has them; where that hasn't run, the chip's own facts stand in.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CHIPS, MEASURED = ROOT / "chips", HERE / "measured"
BITS = {"f64": 64, "f32": 32, "tf32": 32, "f16": 16, "bf16": 16, "fp8": 8, "i64": 64, "i32": 32, "i16": 16, "i8": 8, "mx6": 6, "mx4": 4, "bfp8": 8}
NAMES = {"f64": "64-bit float", "f32": "32-bit float", "tf32": "TF32", "f16": "16-bit float", "bf16": "bfloat16", "fp8": "8-bit float", "i64": "64-bit whole numbers", "i32": "32-bit whole numbers",
         "i16": "16-bit whole numbers", "i8": "8-bit whole numbers", "mx6": "MXFP6", "mx4": "MXFP4", "block": "the operation's own type"}
HOW = {"add": "additions or multiplications", "fma": "fused multiply-adds", "dot": "dot products", "matrix": "matrix instructions", "div": "divisions", "sqrt": "square roots", "special": "square roots, sines and the like"}
SCALE = {"TFLOP/s": 1e12, "TOP/s": 1e12, "GB/s": 1e9, "TB/s": 1e12, "MHz": 1e6, "GHz": 1e9}
BEST = {"published": 0, "measured": 1}


class Refused(Exception):
    """Something the person or agent can act on. The text says how."""


def said(c) -> str:
    """An arithmetic ceiling in words."""
    if c.get("form") == "unit":
        return f"{NAMES[c['type']]}, the matrix unit through Apple's library"
    return f"{NAMES.get(c['type'], c['type'])}, {c['form'] + ' ' if c['form'] in ('scalar', 'vector') else ''}{HOW[c['how']]}"


def level_said(chip, level):
    return next((x["name"] for x in chip["levels"] if x["id"] == level), {"l1": "the first cache", "l2": "L2", "l3": "the last cache", "mem": "memory", "shared": "shared memory"}.get(level, level))


def here() -> str:
    """This computer's chip, by its id."""
    if sys.platform != "darwin":
        return ""
    name = subprocess.run(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
    return name.lower().replace(" ", "_")


def _facts(ident):
    file = CHIPS / f"{ident}.json"
    if not re.fullmatch(r"[\w-]+", ident) or not file.is_file():
        raise Refused(f"There is no chip {ident}. These have ceilings: {', '.join(x['id'] for x in every())}.")
    return json.loads(file.read_text())


def _fact(chip, unit, name, kind=None):
    """The fact of that unit and name; a measured one before a published one unless `kind` says."""
    got = [f for f in chip["facts"] if f["unit"] == unit and re.fullmatch(name, f["name"]) and isinstance(f["value"], (int, float)) and (kind is None or f["kind"] == kind)]
    order = {"measured": 0, "documented": 1, "modelled": 2}
    return min(got, key=lambda f: order.get(f["kind"], 3)) if got else None


def _plain(f):
    """A fact's value without its prefix: TFLOP/s to operations a second."""
    return f["value"] * SCALE.get(f.get("unit_of"), 1)


def _ceiling(kind, value, source, from_, **more):
    out = {"kind": kind, "value": value, "source": source, "from": from_, **more}
    if kind == "arithmetic":
        out["id"] = ".".join((out["cores"], out["type"], out["form"], out["how"])) + ("" if source != "published" else ".published")
        out["name"] = said(out)
    else:
        out["id"] = ".".join((out["cores"], out["level"], out["mix"])) + ("" if source != "published" else ".published")
    return out


def _source(f):
    return {"documented": "published", "measured": "measured"}.get(f["kind"], "modelled")


# ---------------------------------------------------------------- Apple's chips

AGREE = 1.03                        # runs further apart than this give the roof a range
LANES = {"f64": 2, "f32": 4, "f16": 8, "i32": 4, "i16": 8, "i8": 16, "i64": 2}


def _mac(chip):
    file, out, unknown = MEASURED / f"{chip['id']}.json", [], []
    kept = json.loads(file.read_text()) if file.is_file() else {"answers": {}}
    p, e = kept.get("p_cores") or 0, kept.get("e_cores") or 0
    count = {u["id"]: u.get("count") for u in chip["units"]}
    p, e = p or count.get("p_core") or 0, e or count.get("e_core") or 0
    clock = {k: _fact(chip, f"{k.lower()}_core", "Clock while measuring") for k in "PE"}
    ghz = {k: max([v["value"] if v else 0] + [r["ghz"] for a in kept["answers"].values() if a.get("cores") == k and a.get("threads") == 1 for r in a.get("runs", [])]) for k, v in clock.items()}
    scopes = [{"id": "P1", "name": "one performance core", "ghz": ghz["P"], "cores": 1}]
    if e:
        scopes.append({"id": "E1", "name": "one efficiency core", "ghz": ghz["E"], "cores": 1})
    scopes.append({"id": f"P{p}", "name": f"all {p} performance cores", "ghz": ghz["P"], "cores": p})
    if e:
        scopes += [{"id": f"E{e}", "name": f"all {e} efficiency cores", "ghz": ghz["E"], "cores": e}, {"id": f"all{p + e}", "name": f"all {p + e} cores", "ghz": None, "cores": p + e}]
    for ident, a in kept["answers"].items():
        scope = ident.split(".")[0]
        if not a.get("runs"):
            unknown.append({"id": ident, "why": a.get("refused", "Not measured yet.")})
            continue
        one = a["threads"] == 1
        core_bound = one and a.get("level") != "mem" and a.get("form") != "unit"          # it follows the core's clock, so it is kept per cycle
        by, scale = ("cycle", ghz[a["cores"]] * 1e9) if core_bound else ("second", 1)
        runs = sorted(a["runs"], key=lambda r: r[by])
        best, n = runs[-1], len(runs)
        value = best[by] * scale
        when = f"measured on this chip, {n} run{'s' if n > 1 else ''}, the best on {best['when'][:10]}: python3 roofline/measure_mac.py --again {ident}"
        note = f"{best['cycle']:.3g} a cycle at {ghz[a['cores']]:.2f} GHz" if core_bound else f"at {best['ghz']:.2f} GHz"
        more = {"cycle": best["cycle"]} if core_bound else {}
        more["runs"] = n
        if value > AGREE * runs[0][by] * scale:
            more["range"] = [runs[0][by] * scale, value]
            note += f"; its {n} runs gave {runs[0][by] * scale / 1e9:,.4g} to {value / 1e9:,.4g} G a second"
        else:
            note += f"; {n} runs agree within {100 * (value / (runs[0][by] * scale) - 1):.1f}%" if n > 1 else "; one run"
        if best.get("nj"):
            more["joules"] = best["nj"] * 1e-9
        if a["kind"] == "arithmetic":
            out.append(_ceiling("arithmetic", value, "measured", when, cores=scope, type=a["type"], form=a["form"], how=a["how"], each=a["each"], note=note, **more))
        else:
            out.append(_ceiling("bytes", value, "measured", when, cores=scope, level=a["level"], mix=a["mix"], note=note, **more))
    have = {c["id"] for c in out}
    # what the chip's own file knows stands in
    for k in "PE" if e else "P":
        for how, name, twice in (("add", "Add, started a cycle", 1), ("fma", "Multiply and add, started a cycle", 2)):
            f = _fact(chip, f"{k.lower()}_fp", name)
            for type_ in ("f64", "f32"):
                for form, lanes in (("scalar", 1), ("vector", LANES[type_])):
                    if f and f"{k}1.{type_}.{form}.{how}" not in have:
                        cyc = f["value"] * lanes * twice
                        out.append(_ceiling("arithmetic", cyc * ghz[k] * 1e9, "modelled", f"{f['value']} instructions a cycle, measured (chips/{chip['id']}.json), x {lanes} numbers x {twice}", cores=f"{k}1", type=type_, form=form, how=how,
                                            each=lanes * twice, cycle=cyc, note=f"{cyc:.3g} a cycle at {ghz[k]:.2f} GHz"))
        for level, unit, mem in (("l1", f"{k.lower()}_l1d", "one core"), ("l2", f"{k.lower()}_l2", "one core"), ("mem", "memory", "one performance core" if k == "P" else "one efficiency core")):
            for mix, word in (("read", "Read"), ("write", "Written")):
                f = _fact(chip, unit, f"{word} by {mem}")
                if f and f"{k}1.{level}.{mix}" not in have:
                    out.append(_ceiling("bytes", f["value"] * ghz[k] * 1e9, "measured", f"{f['source']} (chips/{chip['id']}.json)", cores=f"{k}1", level=level, mix=mix, cycle=f["value"], note=f"{f['value']:.3g} a cycle at {ghz[k]:.2f} GHz"))
    file = ROOT / "cache/chips" / f"{chip['id']}.json"
    levels = {x["id"]: x for x in json.loads(file.read_text())["memory"]} if file.is_file() else {}
    whole = (levels.get("mem") or {}).get("bandwidth") or {}
    if whole.get("kind") == "measured" and f"P{p}.mem.read" not in have:
        out.append(_ceiling("bytes", whole["value"] * 1e9, "measured", f"{whole['source']} (cache/chips/{chip['id']}.json)", cores=f"P{p}", level="mem", mix="read", note=whole.get("note", "").split(". ")[0]))
    have = {c["id"] for c in out}
    # several cores where nothing was measured: that many times one core's own. Memory is shared, so it gets no such number
    for scope, k, n in (("P%d" % p, "P", p), ("E%d" % e, "E", e)):
        for c in [c for c in out if c["cores"] == f"{k}1" and n and c.get("cycle") and (c["kind"] == "arithmetic" or c["level"] == "l1")]:
            ident = c["id"].replace(f"{k}1.", f"{scope}.", 1)
            if ident not in have:
                out.append({**{x: v for x, v in c.items() if x not in ("joules", "runs", "range")}, **({"range": [v * n for v in c["range"]]} if "range" in c else {}), "id": ident, "cores": scope, "value": c["value"] * n, "source": "modelled", "from": f"{n} times one core's: {c['id']}", "note": "The clock may fall when all of them work"})
    if e:
        by = {c["id"]: c for c in out}
        for c in [c for c in out if c["cores"] == f"P{p}"]:
            other, ident = by.get(c["id"].replace(f"P{p}.", f"E{e}.", 1)), c["id"].replace(f"P{p}.", f"all{p + e}.", 1)
            if other and ident not in have and (c["kind"] == "arithmetic" or c["level"] == "l1"):
                out.append({**{x: v for x, v in c.items() if x not in ("cycle", "joules", "runs", "range")}, "id": ident, "cores": f"all{p + e}", "value": c["value"] + other["value"], "source": "modelled", "from": f"{c['id']} and {other['id']} together", "note": ""})
    apple = re.search(r"Apple states (\d+)", whole.get("note", ""))
    if apple:
        out.append(_ceiling("bytes", int(apple[1]) * 1e9, "published", f"Apple, as cache/chips/{chip['id']}.json quotes it", cores=f"all{p + e}" if e else f"P{p}", level="mem", mix="read", note="for the whole chip, the graphics cores with it"))
    unknown.append({"id": "slc", "why": "The system cache in front of memory: neither its size nor its bandwidth is known, so what it answers counts as memory here."})
    return {"scopes": scopes, "levels": [{"id": "l1", "name": "L1"}, {"id": "l2", "name": "L2"}, {"id": "mem", "name": "memory"}], "ceilings": out, "unknown": unknown, "per_clock": True}


# ---------------------------------------------------------------- GPUs and the rest

AMD_TYPES = {"FP64": "f64", "FP32": "f32", "TF32": "tf32", "FP16": "f16", "BF16": "bf16", "FP8": "fp8", "OCP-FP8": "fp8", "INT8": "i8", "MXFP6": "mx6", "MXFP4": "mx4"}


def _amd(chip):
    out, unknown = [], []
    cus = _fact(chip, "chip", "Compute units")
    clock = _fact(chip, "chip", "Peak engine clock|Boost clock")
    page = f"chips/{chip['id']}.json"
    for f in chip["facts"]:
        m = re.fullmatch(r"Peak ([\w-]+) (vector |matrix )?rate", f["name"])
        if m and m[1] in AMD_TYPES and f["unit"] == "chip" and f["value"]:
            form = (m[2] or "matrix ").strip()
            out.append(_ceiling("arithmetic", _plain(f), _source(f), f"AMD: {f['source']} ({page})", cores="chip", type=AMD_TYPES[m[1]], form=form, how="fma" if form == "vector" else "matrix", note="the maker's peak"))
    have = {(c["type"], c["form"]) for c in out}
    for f in chip["facts"]:
        m = re.fullmatch(r"(Vector|Matrix|Packed) ([\w-]+) operations per cycle per CU", f["name"])
        if m and m[2] in AMD_TYPES and cus and clock and f["value"]:
            form = "matrix" if m[1] == "Matrix" or m[2] == "TF32" else "vector"            # only the matrix instructions take TF32
            type_ = AMD_TYPES[m[2]]
            if (type_, form) in have or m[1] == "Packed":
                continue
            have.add((type_, form))
            out.append(_ceiling("arithmetic", f["value"] * cus["value"] * _plain(clock), "modelled", f"{f['value']} a cycle in a compute unit x {cus['value']} of them x {_plain(clock) / 1e9:.2f} GHz, all published ({page})",
                                cores="chip", type=type_, form=form, how="fma" if form == "vector" else "matrix", note=""))
    vector = next((c for c in out if c["type"] == "f32" and c["form"] == "vector"), None)
    if vector:
        out.append(_ceiling("arithmetic", vector["value"] / 2, "modelled", f"half of {vector['id']}: an instruction that isn't fused does one operation, not two", cores="chip", type="f32", form="vector", how="add", note=""))
    lds = _fact(chip, "lds", "LDS bandwidth( per CU)?")
    units, what = (cus["value"], "compute units") if lds and lds["name"].endswith("per CU") else ((cus["value"] / 2, "pairs of compute units") if cus else (None, ""))
    if lds and units and clock:
        out.append(_ceiling("bytes", lds["value"] * units * _plain(clock), "modelled", f"{lds['value']} bytes a cycle x {units:g} {what} x {_plain(clock) / 1e9:.2f} GHz, all published ({page})", cores="chip", level="shared", mix="read", note=""))
    for level, unit, name in (("l2", "l2", "L2 read bandwidth, all XCDs"), ("l3", "l3", "Infinity Cache peak bandwidth"), ("mem", "hbm", "Peak memory bandwidth"), ("mem", "mem", "Peak memory bandwidth")):
        f = _fact(chip, unit, name)
        if f:
            out.append(_ceiling("bytes", _plain(f), _source(f), f"AMD: {f['source']} ({page})", cores="chip", level=level, mix="read", note="the maker's peak"))
    have = {c["level"] for c in out if c["kind"] == "bytes"}
    for level, name in (("l1", "The first vector cache"), ("l2", "L2"), ("l3", "Infinity Cache")):
        if level not in have:
            unknown.append({"id": level, "why": f"{name}: no bandwidth in {page}."})
    levels = [{"id": "shared", "name": "LDS"}, {"id": "l2", "name": "L2"}, {"id": "l3", "name": "Infinity Cache"}, {"id": "mem", "name": "memory"}]
    return {"scopes": [{"id": "chip", "name": "the whole chip", "ghz": _plain(clock) / 1e9 if clock else None, "cores": cus and cus["value"]}], "levels": [x for x in levels if x["id"] in have], "ceilings": out,
            "unknown": unknown + [{"id": "measured", "why": "Nothing here was measured: there is no AMD card on this computer. Real code reaches less than a maker's peak."}]}


def _nvidia(chip):
    out, page = [], f"chips/{chip['id']}.json"
    fma, peak = _fact(chip, "chip", "Multiply-adds, 32-bit float", "measured"), _fact(chip, "chip", "Peak 32-bit float rate", "documented")
    for f in (fma, peak):
        if f:
            out.append(_ceiling("arithmetic", _plain(f), _source(f), f"{f['source']} ({page})", cores="chip", type="f32", form="vector", how="fma", note="" if f is fma else "the maker's peak, at the highest clock"))
    if fma:
        out.append(_ceiling("arithmetic", _plain(fma) / 2, "modelled", f"half of the measured fused rate: an instruction that isn't fused does one operation, not two", cores="chip", type="f32", form="vector", how="add", note=""))
    for level, unit, name in (("shared", "l1", "Read bandwidth from shared memory, all SMs"), ("l1", "l1", "Read bandwidth from the L1 cache, all SMs"), ("l2", "l2", "Read bandwidth from the L2 cache"),
                              ("mem", "memory", "Read bandwidth from device memory"), ("mem", "memory", "Peak bandwidth")):
        f = _fact(chip, unit, name)
        if f:
            out.append(_ceiling("bytes", _plain(f), _source(f), f"{f['source']} ({page})", cores="chip", level=level, mix="read", note=""))
    clock = _fact(chip, "chip", "Highest clock, as the driver says") or _fact(chip, "chip", "Boost clock")
    return {"scopes": [{"id": "chip", "name": "the whole card", "ghz": _plain(clock) / 1e9 if clock else None, "cores": None}], "levels": [{"id": "shared", "name": "shared memory"}, {"id": "l1", "name": "L1"}, {"id": "l2", "name": "L2"}, {"id": "mem", "name": "device memory"}],
            "ceilings": out, "unknown": [{"id": "types", "why": "64-bit, 16-bit, bfloat16, 8-bit and tensor core rates of this card: not measured here, so they have no line."}]}


def _tenstorrent(chip):
    out, page = [], f"chips/{chip['id']}.json"
    clock = _fact(chip, "tensix", "Clock")
    count = next(u["count"] for u in chip["units"] if u["id"] == "tensix")
    for name, unit, how, what in (("MVMUL at .*", "matrix", "matrix", "block"), ("Element-wise multiply at .*", "matrix", "add", "block"), ("SFPMAD at .*", "vector", "fma", "f32")):
        f = _fact(chip, unit, name)
        if f:
            for phases in (1, 2, 4) if unit == "matrix" and how == "matrix" else (1,):
                one = _plain(f) / phases
                out.append({**_ceiling("arithmetic", one * count, "modelled", f"{f['name']}, {f['value']} {f['unit_of']} in a Tensix ({_source(f)}, {page}), x {count} of them" + (f", in {phases} phases" if phases > 1 else ""), cores="chip", type=what,
                                       form="matrix" if unit == "matrix" else "vector", how=how, note="every Tensix of the chip; a card may have some switched off"), "id": f"chip.{what}.{'matrix' if unit == 'matrix' else 'vector'}.{how}" + (f".{phases}" if phases > 1 else ""),
                            "name": {"matrix": "matrix engine, matrix multiply", "add": "matrix engine, element by element", "fma": "vector unit, multiply-adds"}[how] + (f", {phases} fidelity phases" if phases > 1 else "")})
    f = _fact(chip, "unpacker", "L1 read by both unpackers together")
    if f and clock:
        out.append(_ceiling("bytes", f["value"] * count * _plain(clock), "modelled", f"{f['value']} bytes a cycle by both unpackers x {count} Tensix x {_plain(clock) / 1e9:.2f} GHz, all published ({page})", cores="chip", level="l1", mix="read", note=""))
    f = _fact(chip, "dram", "All channels(, p150)?")
    if f:
        out.append(_ceiling("bytes", _plain(f), _source(f), f"{f['source']} ({page})", cores="chip", level="mem", mix="read", note="the maker's peak"))
    return {"scopes": [{"id": "chip", "name": "the whole chip", "ghz": _plain(clock) / 1e9, "cores": count}], "levels": [{"id": "l1", "name": "L1 of the Tensix"}, {"id": "mem", "name": "DRAM"}], "ceilings": out,
            "unknown": [{"id": "measured", "why": "Nothing here was measured: there is no Tenstorrent card on this computer."}]}


def _other(chip):
    """A processor whose file has bytes a cycle for some levels and nothing else."""
    out = []
    for x in chip.get("memory") or []:
        b = x.get("bandwidth")
        if isinstance(b, dict) and isinstance(b.get("value"), (int, float)) and x.get("holds") != "instructions":
            out.append({"id": x["id"], "name": x.get("name", x["id"]), "value": b["value"], "unit": b.get("unit"), "source": _source(b), "from": b.get("source")})
    return out


def _family(chip):
    if chip["id"].startswith("apple_"):
        return _mac
    if chip["id"].startswith("gfx"):
        return _amd
    if chip.get("maker") == "NVIDIA" and chip["kind"] == "gpu" and _fact(chip, "chip", "Multiply-adds, 32-bit float"):
        return _nvidia
    if chip["id"] in ("wormhole", "blackhole"):
        return _tenstorrent
    return None


def every() -> list:
    out = []
    for f in sorted(CHIPS.glob("*.json")):
        if f.name.startswith("die-"):
            continue
        d = json.loads(f.read_text())
        if "facts" in d and _family(d):
            out.append({"id": d["id"], "name": d["name"], "kind": d["kind"]})
    return out


def load(ident) -> dict:
    """One chip: {"id", "name", "kind", "scopes", "levels", "ceilings", "unknown"}."""
    chip = _facts(ident)
    family = _family(chip)
    if not family:
        some = _other(chip)
        raise Refused(f"No ceilings for {chip['name']}: chips/{ident}.json doesn't say how much arithmetic it can do in a second"
                      + (f", only the bandwidth of {', '.join(x['name'] for x in some)}" if some else "") + f". These have them: {', '.join(x['id'] for x in every())}.")
    got = family(chip)
    got["ceilings"].sort(key=lambda c: (c["kind"], c["cores"], -c["value"]))
    return {"id": chip["id"], "name": chip["name"], "kind": chip["kind"], "page": f"/atlas/#{chip['id']}", **got}


def pick(chip, cores, kind="arithmetic", **want) -> list:
    """The ceilings of those cores that match, highest first. What was measured goes before what the maker says when both are there."""
    got = [c for c in chip["ceilings"] if c["kind"] == kind and c["cores"] == cores and all(c.get(k) == v for k, v in want.items())]
    best = {}
    for c in got:
        key = (c.get("type"), c.get("form"), c.get("how"), c.get("level"), c.get("mix"), c["id"] if c["type"] == "block" else "") if kind == "arithmetic" else (c["level"], c["mix"])
        if key not in best or best[key]["source"] == "published" and c["source"] != "published":
            best[key] = c
    return sorted(best.values(), key=lambda c: -c["value"])


def bandwidth(chip, cores, level, read=None, written=None):
    """The ceiling of a level for a mix of reads and writes: the measured mixes on each side of it, joined by a straight line in time a byte."""
    got = {c["mix"]: c for c in pick(chip, cores, "bytes", level=level)}
    if not got:
        return None
    share = {"read": 1.0, "triad": 2 / 3, "copy": 0.5, "scale": 0.5, "write": 0.0}
    pairs = {}
    for mix, c in got.items():
        if share[mix] not in pairs or c["value"] > pairs[share[mix]]["value"]:
            pairs[share[mix]] = c
    if read is None or not read + written:
        return max(got.values(), key=lambda c: c["value"])
    x = read / (read + written)
    below, above = max((s for s in pairs if s <= x), default=min(pairs)), min((s for s in pairs if s >= x), default=max(pairs))
    a, b = pairs[below], pairs[above]
    if a is b:
        return a
    t = (x - below) / (above - below)
    mixed = lambda k: 1 / ((1 - t) / a[k] + t / b[k])  # noqa: E731
    low = lambda c: (c.get("range") or [c["value"]])[0]  # noqa: E731
    far = above - below > 0.5                               # only pure reads and pure writes are known: together they may do better than either
    return {**(a if t < 0.5 else b), **({"source": "modelled"} if far else {}), "value": mixed("value"), **({"range": [1 / ((1 - t) / low(a) + t / low(b)), mixed("value")]} if "range" in a or "range" in b else {}), **({"cycle": mixed("cycle")} if "cycle" in a and "cycle" in b else {}), "between": [a["id"], b["id"]]}
