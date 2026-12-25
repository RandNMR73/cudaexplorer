"""How a CUDA kernel's data is laid out, from one recorded launch (launch/, gpu/look.py): what part of each 32-byte sector and 128-byte line it fetches it uses, which arrays are
arrays of structs and which of their fields the kernel reads, and what an array for each field would do.

    launch(run) -> dict       `run` as launch/launch_view.py loads it

The addresses are measured, of the few warps that were traced. What a cache would answer is modelled, by the same model as the launch page's.
"""
from __future__ import annotations

import collections
import importlib.util
import math
import re
import sys
import tempfile
from pathlib import Path

import layout_dwarf as dwarf
import layout_shapes as shapes

ROOT = Path(__file__).resolve().parents[1]
LINE, SECTOR = 128, 32
SPACES = {"global": "Device memory", "generic": "Device memory", "shared": "Shared memory", "local": "Local memory", "const": "Constant memory", "constant": "Constant memory"}
VECTORS = "".join(f"struct alignas({min(16, s * (4 if n == 4 else n if n == 2 else 1))}) {t}{n} {{ {c} {', '.join('xyzw'[:n])}; }};\n"
                  for t, c, s in (("float", "float", 4), ("int", "int", 4), ("uint", "unsigned", 4), ("double", "double", 8), ("char", "signed char", 1), ("uchar", "unsigned char", 1), ("short", "short", 2)) for n in (2, 3, 4))


def look():
    sys.path.append(str(ROOT / "launch"))
    import launch_view
    return launch_view.look()


def structs(source):
    """{size: [(name, fields)]} of the structs in a kernel's source. Only their text is compiled, for this Mac, whose sizes for these types are the GPU's too."""
    if not source:
        return {}
    text, found = shapes.bare_text(source), []
    for m in re.finditer(r"\b(?:typedef\s+)?struct\b[^;{}()]*\{", text):
        depth, i = 1, m.end()
        while i < len(text) and depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        end = text.find(";", i)
        if end > 0:
            found.append(text[m.start():end + 1])
    if not found:
        return {}
    names = [n for f in found for n in re.findall(r"\bstruct\s+(?:alignas\s*\(\w+\)\s*|__align__\s*\(\w+\)\s*)?(\w+)\s*\{", f)[:1] + re.findall(r"\}\s*(\w+)\s*;$", f)]
    constants = "\n".join(re.findall(r"^\s*#define\s+\w+\s+[\w.]+\s*$|^\s*(?:static\s+)?(?:constexpr|const)\s+(?:int|unsigned|size_t)\s+\w+\s*=\s*\w+\s*;", text, re.M))
    whole = "#include <stdint.h>\n#include <stddef.h>\n#define __device__\n#define __host__\n#define __align__(n) alignas(n)\n" + VECTORS + constants + "\n" + "\n".join(found) + "\n" + "\n".join(f"{n} keep_{n};" for n in dict.fromkeys(names))
    with tempfile.TemporaryDirectory(prefix="layout-") as tmp:
        f = Path(tmp) / "structs.cpp"
        f.write_text(whole)
        try:
            info = dwarf.read(shapes.build_for_shapes([str(f)], [], tmp)[0])
        except (shapes.Refused, dwarf.Unreadable):
            return {}
        out = {}
        for d in info.every:
            name = info.typedefs.get(d.at) or d.name
            if d.tag in ("structure_type", "class_type") and info.size(d) and name in names:
                out.setdefault(info.size(d), []).append((name, shapes.leaves(info, d)))
        return out


def step_of(at):
    """The distance between neighbouring lanes, when most of them agree."""
    gaps = collections.Counter(b - a for a, b in zip(at, at[1:]) if b != a)
    if not gaps:
        return None
    step, n = gaps.most_common(1)[0]
    return abs(step) if n >= 0.6 * sum(gaps.values()) else None


def arrays(run):
    """The places the kernel touches in device memory, cut where nothing was touched for 64 KB: [{start, end, rows}]."""
    touched = collections.defaultdict(set)
    for w in run["trace"]:
        for s in w["steps"]:
            if len(s) > 2 and s[2][0] in ("global", "generic"):
                for a in s[2][3]:
                    touched[a >> 12].add(s[0])
    out = []
    for page in sorted(touched):
        if not out or page - out[-1]["last"] > 16 and not (touched[page] & out[-1]["rows"]):
            out.append({"first": page, "last": page, "rows": set()})
        out[-1]["last"] = page
        out[-1]["rows"] |= touched[page]
    return out


def launch(run):
    g = look()
    if not run["trace"]:
        raise shapes.Refused(" ".join(run["notes"]) or "No warp was traced in this launch, so its addresses aren't known.")
    notes = g.traced(run)
    places, known = arrays(run), structs(run["source"])
    of = lambda a: next((i for i, p in enumerate(places) if p["first"] <= a >> 12 <= p["last"]), None)  # noqa: E731
    per = [collections.defaultdict(lambda: {"runs": 0, "sectors": 0, "lines": 0, "bytes": 0, "steps": collections.Counter(), "how": "r", "size": 4, "at": set()}) for _ in places]
    spaces = {}
    for w in run["trace"]:
        for s in w["steps"]:
            if len(s) < 3 or not s[2][3]:
                continue
            space, how, size, at = s[2]
            m = spaces.setdefault(SPACES.get(space, space), {"accesses": 0, "asked": 0, "bytes": set(), "sectors": set(), "lines": set()})
            m["accesses"] += 1
            m["asked"] += len(at) * size
            for a in at:
                m["bytes"].update(range(a, a + size))
                m["sectors"].update((a // SECTOR, (a + size - 1) // SECTOR))
                m["lines"].update((a // LINE, (a + size - 1) // LINE))
            if space not in ("global", "generic"):
                continue
            for i, some in _split(at, of):
                o = per[i][s[0]]
                sectors = {(a + d) // SECTOR for a in some for d in range(0, size, 4)}
                o["runs"] += 1
                o["sectors"] += len(sectors)
                o["lines"] += len({x * SECTOR // LINE for x in sectors})
                o["bytes"] += len({a + d for a in some for d in range(size)})
                o["how"], o["size"] = how, size
                o["at"].update(some)
                step = step_of(some)
                if step:
                    o["steps"][step] += 1
    out = []
    for i, rows in enumerate(per):
        if not rows:
            continue
        votes = collections.Counter()
        for o in rows.values():
            for step, n in o["steps"].items():
                votes[step] += n
        wide = [k for k, n in votes.items() if n >= 0.2 * sum(votes.values())]
        size = max(o["size"] for o in rows.values())
        element = common(wide) if wide else None
        base = places[i]["first"] << 12
        aos = bool(element and element > size and element <= 4096 and (element % 4 == 0))
        fields = collections.defaultdict(lambda: {"reads": 0, "writes": 0, "rows": set(), "bytes": 4})
        if aos:
            # an allocation begins at a multiple of 256 bytes. When the element's size divides that, an address says its field by itself. If it doesn't, the lowest address stands for the beginning
            start = base if 4096 % element == 0 else min(min(o["at"]) for o in rows.values()) // 256 * 256
            for r, o in rows.items():
                for k, n in collections.Counter((a - start) % element for a in o["at"]).items():
                    if n >= 0.05 * len(o["at"]):
                        f = fields[k]
                        f["writes" if o["how"] == "w" else "reads"] += o["runs"]
                        f["rows"].add(r)
                        f["bytes"] = max(f["bytes"], o["size"])
            if len(fields) * 4 > 0.75 * element and len(fields) > 4:
                aos = False                                         # it uses nearly all of it: rows of a table, or a tile
        o_ = {"id": len(out), "name": f"array {len(out) + 1}", "touched": (places[i]["last"] - places[i]["first"] + 1) << 12, "element": element if aos else size, "aos": aos,
              "how": "".join(sorted({o["how"] for o in rows.values()})), "sectors": sum(o["sectors"] for o in rows.values()), "lines": sum(o["lines"] for o in rows.values()), "bytes": sum(o["bytes"] for o in rows.values()),
              "rows": [{"row": r, "line": g.line_of(run, r)[0], "text": g.line_of(run, r)[1], "how": o["how"], "bytes": o["size"], "runs": o["runs"], "used": round(min(1, o["bytes"] / (o["sectors"] * SECTOR)), 4), "step": o["steps"].most_common(1)[0][0] if o["steps"] else None}
                       for r, o in sorted(rows.items())], "fields": [], "type": None, "start": base}
        o_["used"] = round(min(1.0, o_["bytes"] / (o_["sectors"] * SECTOR)), 4)
        o_["line_used"] = round(min(1.0, o_["bytes"] / (o_["lines"] * LINE)), 4)
        if aos:
            names = known.get(element, [])
            names = [x for x in names if all(any(f["at"] <= k < f["at"] + f["bytes"] for f in x[1]) for k in fields)]
            o_["start"] = start
            if len(names) == 1:
                o_["type"] = o_["name"] = names[0][0]
                for f in names[0][1]:
                    got = [v for k, v in fields.items() if f["at"] <= k < f["at"] + f["bytes"] or k <= f["at"] < k + v["bytes"]]
                    o_["fields"].append({"name": f["name"], "type": f["type"], "at": f["at"], "bytes": f["bytes"], "reads": sum(v["reads"] for v in got), "writes": sum(v["writes"] for v in got), "rows": sorted({r for v in got for r in v["rows"]})})
            else:
                o_["fields"] = [{"name": f"+{k}", "type": f"{v['bytes']} bytes", "at": k, "bytes": v["bytes"], "reads": v["reads"], "writes": v["writes"], "rows": sorted(v["rows"])} for k, v in sorted(fields.items())]
                o_["type"] = f"{element}-byte elements"
            o_["use"] = round(sum(v["bytes"] for v in fields.values()) / element, 4)
        out.append(o_)
    tried = [t for o in out if o["aos"] and (t := separate(run, g, o))]
    advice = [t for t in tried if t["verdict"] == "better"]
    worst = max(out, key=lambda o: o["sectors"] * (1 - o["used"]), default=None)
    if not worst:
        answer = "The traced warps never touched device memory."
    elif worst["aos"] and worst["used"] < 0.6:
        used = [f["name"] for f in worst["fields"] if f["reads"] + f["writes"]]
        answer = f"The kernel uses {math.floor(worst['used'] * 100 + 0.5)}% of the sectors it fetches of {worst['name']}: elements are {worst['element']} bytes apart and it touches only {', '.join(used[:4])} of each."
    elif worst["used"] < 0.6:
        answer = f"The kernel uses {math.floor(worst['used'] * 100 + 0.5)}% of the sectors it fetches of {worst['name']}, which it touches here and there, not as an array of structs."
    else:
        least = min(o["used"] for o in out)
        answer = "The layout is fine for this kernel: it uses " + ("all of every sector it fetches." if least == 1 else f"{math.floor(least * 100 + 0.5)}% or more of the sectors it fetches of every array.")
    nxt = [{"try": f"Give {t['what'].split(': ')[1]} of {t['name']} an array of its own.", "why": f"Modelled: L1 fetches {t['bytes'][1]:,} bytes for the traced warps instead of {t['bytes'][0]:,}.", "at_most": None, "predicted": None, "source": "modelled", "object": t["name"], "id": "arrays", "careful": ["The host fills this array, so its code has to change too."]} for t in advice]
    return {"kind": "launch", "format": 1, "source": "measured", "gpu": run["gpu"], "file": run["file"], "function": run["function"], "made": run["made"], "answer": answer, "arrays": out,
            "spaces": [{"name": k, "accesses": m["accesses"], "bytes": len(m["bytes"]), "sector_use": round(len(m["bytes"]) / (len(m["sectors"]) * SECTOR), 4), "line_use": round(len(m["bytes"]) / (len(m["lines"]) * LINE), 4)} for k, m in spaces.items()],
            "tried": tried, "advice": advice, "next": nxt,
            "notes": [*notes, "The addresses are measured. What L1 would fetch, before and after, is modelled for these warps alone, starting empty.", "A sector is 32 bytes, the least a load fetches; a line is 128.",
                      *(["Field names are from the source. The GPU recording holds only addresses."] if any(o["type"] and o["aos"] and not o["type"].endswith("elements") for o in out) else []),
                      *([f"{o['name']}: its elements don't fit a whole number of times in 256 bytes, so where the first begins is taken from the lowest address seen, and a field could be off by some bytes." for o in out if o["aos"] and 4096 % o["element"]])]}


def common(steps):
    out = 0
    for s in steps:
        out = math.gcd(out, s)
    return out


def _split(at, of):
    by = {}
    for a in at:
        by.setdefault(of(a), []).append(a)
    return [(i, v) for i, v in by.items() if i is not None]


def separate(run, g, o):
    """Every used field of an array of structs in an array of its own: the same requests, through the same model of L1 and L2, before and after."""
    spec = importlib.util.spec_from_file_location("cache_model_layout", str(g.MODEL))
    model = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(model)
    levels, _ = g.levels(run)
    levels = [m for m in levels if m["id"] in ("l1", "l2", "dram")]
    E, start = o["element"], o["start"]
    end = start + o["touched"] + E
    used = [f for f in o["fields"] if f["reads"] + f["writes"]]

    def moved(a):
        if not start <= a < end:
            return a
        k, i = (a - start) % E, (a - start) // E
        n = next((n for n, f in enumerate(o["fields"]) if f["at"] <= k < f["at"] + f["bytes"]), None)
        return a if n is None else (1 << 50) + (n << 40) + i * o["fields"][n]["bytes"] + k - o["fields"][n]["at"]
    after = {**run, "trace": [{**w, "steps": [s if len(s) < 3 else [*s[:2], [*s[2][:3], [moved(a) for a in s[2][3]]]] for s in w["steps"]]} for w in run["trace"]]}
    got = []
    for r in (run, after):
        asked = [x for x in g.requests(r) if x[4] != "a"]
        if not asked:
            return None
        l1 = next(x for x in model.run(levels, asked, enter="l1", coherent=False)["levels"] if x["id"] == "l1")
        got.append({"misses": l1["misses"], "bytes": l1.get("fetched") or l1.get("bytes_in") or 0, "requests": len(asked)})
    a, b = got
    ratio = b["bytes"] / a["bytes"] if a["bytes"] else 1
    return {"object": o["id"], "name": o["name"], "id": "arrays", "what": f"an array for each field the kernel uses: {', '.join(f['name'] for f in used)}", "source": "modelled", "bytes": [a["bytes"], b["bytes"]], "misses": [a["misses"], b["misses"]],
            "requests": [a["requests"], b["requests"]], "fetched": round(ratio, 4), "verdict": "better" if ratio <= 0.95 else "worse" if ratio >= 1.05 else "no difference"}
