"""What a saved report says of memory: which bytes of a core's L1 hold what, and how much moved between the levels.

- `db.sqlite`, TT-NN's memory report: every tensor's address and size a core, and the circular buffers of each program
- `ops_perf_results*.csv`: the largest kernel of each RISC-V core, and each tensor's shape and place, without an address
- a NoC trace: every transfer

An address is only ever one that a report gives. A size without an address is listed beside the map, never drawn on it.
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

from . import logs
from . import noc as noc_

ROOT = Path(__file__).resolve().parents[3]
# bytes of a 32x32 tile: 4 faces of 256 values, and for block formats an exponent byte for every 16 values
TILE = {"BFLOAT16": 2048, "FLOAT32": 4096, "UINT32": 4096, "INT32": 4096, "UINT16": 2048, "UINT8": 1024, "BFLOAT8_B": 1088, "BFLOAT4_B": 576, "BFLOAT2_B": 320}
VALUE = {"BFLOAT16": 2, "FLOAT32": 4, "UINT32": 4, "INT32": 4, "UINT16": 2, "UINT8": 1}
PLACES = {0: "dram", 1: "l1", 2: "host", 3: "l1_small", 4: "trace", "DRAM": "dram", "L1": "l1", "SYSTEM_MEMORY": "host", "L1_SMALL": "l1_small", "TRACE": "trace"}
REGISTERS = ("srca", "srcb", "dst", "lreg", "gpr")
CODE = (("B", ("TENSIX DM 0", "BRISC")), ("NC", ("TENSIX DM 1", "NCRISC")), ("T0", ("TENSIX COMPUTE 0", "TRISC 0")), ("T1", ("TENSIX COMPUTE 1", "TRISC 1")), ("T2", ("TENSIX COMPUTE 2", "TRISC 2")))


def levels(chip) -> list[dict]:
    """The chip's levels, as documented in chips/ID.json, with how many a tile has."""
    got = json.loads((ROOT / "chips" / f"{'wormhole' if chip.id.startswith('wormhole') else chip.id}.json").read_text(encoding="utf-8"))["memory"]
    tiles = {m["id"]: m["count"]["value"] for m in got}
    for m in got:
        far = "eth_l1" if m["id"] == "eth_l1" else "cpu_l3" if m["id"].startswith("cpu_") else ""
        m["elsewhere"] = bool(far)                                                          # no Tensix program goes through it
        m["each"] = 1 if m["kind"] == "main" else m["count"]["value"] // tiles[far or "l1"]      # in one tile
        m["registers"] = m["id"] in REGISTERS
    return got


# ---------------------------------------------------------------- the operations report

def code(row) -> list[dict]:
    """The largest kernel each RISC-V core ran in this program. The report gives sizes and no addresses."""
    out = []
    for risc, names in CODE:
        size = next((logs.number(row[f"{n} MAX KERNEL SIZE [B]"]) for n in names if row.get(f"{n} MAX KERNEL SIZE [B]")), None)
        if size:
            out.append({"kind": "code", "name": f"Kernel of {risc}", "bytes": int(size), "source": "recorded", "note": "The largest over the program's cores."})
    return out


def tensors(row, banks) -> list[dict]:
    """The program's inputs and outputs: shape, format and place as recorded, bytes worked out from them."""
    out = []
    for way in ("INPUT", "OUTPUT"):
        for i in range(64):
            place = (row.get(f"{way}_{i}_MEMORY") or "").strip()
            if not place:
                continue
            dims = [re.match(r"\s*(\d+)", row.get(f"{way}_{i}_{d}_PAD[LOGICAL]") or row.get(f"{way}_{i}_{d}") or "") for d in "WZYX"]
            kind = (row.get(f"{way}_{i}_DATATYPE") or "").strip().upper()
            level = "l1" if "_L1_" in place else "dram" if "_DRAM_" in place else ""
            t = {"kind": "tensor", "name": f"{way.capitalize()} {i}", "place": level or place, "layout": place.split("_", 2)[-1].lower().replace("_", " "), "format": kind,
                 "shape": [int(d[1]) for d in dims] if all(dims) else None, "bytes": None, "each": None, "source": "modelled", "note": ""}
            if t["shape"]:
                w, z, y, x = t["shape"]
                tiled = (row.get(f"{way}_{i}_LAYOUT") or "").strip() == "TILE" or kind.endswith("_B")    # block formats exist only as tiles
                page = TILE.get(kind) if tiled else VALUE.get(kind) and VALUE[kind] * x
                pages = w * z * -(-y // 32) * -(-x // 32) if tiled else w * z * y
                if page:
                    t["bytes"] = pages * page
                    if level == "l1" and place.endswith("INTERLEAVED") and banks:
                        t["each"] = -(-pages // banks) * page
                        t["note"] = f"At most, on each core: {pages:,} pages of {page:,} bytes dealt in turn to {banks} cores."
            out.append(t)
    return out


# ---------------------------------------------------------------- TT-NN's memory report

def cores_in(text) -> set:
    """The cores of a range set: {[(x=0,y=0) - (x=7,y=7)]}, or {[0-0 - 7-7]}. The performance report writes ; for a comma."""
    out = set()
    for part in re.findall(r"\[([^\]]+)\]", str(text or "")):
        ends = [(int(a or c), int(b or d)) for a, b, c, d in re.findall(r"\(x=(\d+)[,;]\s*y=(\d+)\)|(\d+)-(\d+)", part)]
        if len(ends) == 2:
            (ax, ay), (bx, by) = ends
            out.update((x, y) for x in range(min(ax, bx), max(ax, bx) + 1) for y in range(min(ay, by), max(ay, by) + 1))
    return out


def programs(graph) -> list[dict]:
    """The device programs in an operation's captured graph, each with the circular buffers it allocated on each chip.

    A launch frees the last one's buffers and then allocates its own. Some record none, from the program cache or not, so their buffers are unknown.
    `freed` and `buffers` can number the same chip differently: see Book.buffers."""
    try:
        nodes = json.loads(graph)
    except (TypeError, ValueError, RecursionError):
        return []
    out, scopes = [], []
    for n in nodes if isinstance(nodes, list) else []:
        if not isinstance(n, dict):
            continue
        kind, p = n.get("node_type"), n.get("params") if isinstance(n.get("params"), dict) else {}
        if kind == "function_start":
            scopes.append({"name": str(p.get("name", "")), "made": None, "cached": p.get("program_cache_hit")})
        elif kind == "function_end" and scopes:
            scopes.pop()
        elif kind in ("circular_buffer_deallocate_all", "circular_buffer_allocate") and scopes:
            chip = None if p.get("device_id") is None else int(p["device_id"])
            at = scopes[-1]["made"]
            if at is None:
                at = scopes[-1]["made"] = {"name": scopes[-1]["name"], "freed": set(), "cached": scopes[-1]["cached"], "buffers": defaultdict(list)}
                out.append(at)
            if kind == "circular_buffer_deallocate_all":
                at["freed"].add(chip)
            else:
                at["buffers"][chip].append({"address": int(p.get("address", 0)), "bytes": int(p.get("size", 0)), "cores": cores_in(p.get("core_range_set")),
                                            "shared": str(p.get("globally_allocated", "0")).lower() in ("1", "true")})
    return out


NO_BUFFERS = "This launch recorded no circular buffers. Gaps may hold them."
CACHED = "This launch recorded no circular buffers: a program from the cache doesn't. Gaps may hold them."
FAILED = "The report says this operation failed, and has no circular buffers for it."
NO_PROGRAM = "This operation started no program, so no circular buffers are recorded for it."


def _named(graph, name, chip):
    return [p for p in programs(graph) if (not name or p["name"] == name) and (p["freed"] or set(p["buffers"])) & {chip, None}]


class Book:
    """One db.sqlite, opened read-only."""

    def __init__(self, path):
        self.path = Path(path)
        self.con = sqlite3.connect(f"file:{self.path.as_posix().replace('?', '%3f').replace('#', '%23')}?mode=ro&immutable=1", uri=True)
        self.con.row_factory = sqlite3.Row
        try:
            self.tables = {r[0]: {c[1] for c in self.con.execute(f'PRAGMA table_info("{r[0]}")')} for r in self.con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        except sqlite3.Error as err:
            self.con.close()
            raise logs.BadLog(f"{self.path.name} isn't a TT-NN memory report.") from err
        if not {"operations", "buffers", "devices"} <= set(self.tables):
            self.con.close()
            raise logs.BadLog(f"{self.path.name} isn't a TT-NN memory report: it has no list of buffers.")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.con.close()

    def rows(self, table, where="", *args):
        if table not in self.tables:
            return []
        parts = [where] if where else []
        if "rank" in self.tables[table]:
            parts.append("rank = 0")
        return self.con.execute(f"SELECT * FROM {table}" + (" WHERE " + " AND ".join(parts) if parts else ""), args).fetchall()

    def graph(self, op):
        return next((r["captured_graph"] for r in self.rows("captured_graph", "operation_id = ?", op)), None)

    def operations(self) -> list[dict]:
        full = defaultdict(int)
        for r in self.rows("buffers"):
            if PLACES.get(r["buffer_type"]) == "l1":
                full[r["operation_id"], r["device_id"]] += r["max_size_per_bank"]
        most = defaultdict(int)
        for (op, _), n in full.items():
            most[op] = max(most[op], n)
        return [{"id": r["operation_id"], "op": r["name"], "tensors": most[r["operation_id"]]} for r in self.rows("operations")]

    def find(self, run, log):
        """(operation, the report's number for the chip, its place among the operation's programs of that name, what to say) for a program of a performance report. No operation: None and why."""
        ran = self.rows("operation_executions", "global_call_count = ?", run.id)
        ran = next((got for key in ("physical_device_id", "device_id") if (got := [r for r in ran if r[key] == run.chip])), ran if len(ran) == 1 else [])
        if len({(r["operation_id"], r["device_id"]) for r in ran}) == 1:
            op, chip = ran[0]["operation_id"], ran[0]["device_id"]
            ids = {r["global_call_count"] for r in self.rows("operation_executions", "operation_id = ? AND device_id = ?", op, chip)}
            return op, chip, [r.id for r in log.runs if r.op == run.op and r.chip == run.chip and r.id in ids].index(run.id), ""
        chips = {r["device_id"] for r in self.rows("buffers")} or {r["device_id"] for r in self.rows("devices")}     # a report can list chips the program never used
        chip = run.chip if run.chip in chips or len(chips) != 1 else next(iter(chips))
        same = [r for r in log.runs if r.op == run.op and r.chip == run.chip]
        found = []
        if "captured_graph" in self.tables:
            for r in self.rows("captured_graph", "captured_graph LIKE ?", f"%{run.op}%"):
                found += [(r["operation_id"], i) for i, _ in enumerate(_named(r["captured_graph"], run.op, chip))]
        if len(found) == len(same) > 0:
            op, nth = found[same.index(run)]
            return op, chip, nth, "The two reports share no program number, so this operation was matched by its name and order."
        return None, chip, 0, "The memory report beside this log doesn't say which operation this program came from."

    def chip(self, op):
        """The report's number for the chip that holds the most in L1 during an operation, or else one it ran on, or that anything is on."""
        held = defaultdict(int)
        for r in self.rows("buffers", "operation_id = ?", op):
            held[r["device_id"]] += r["max_size_per_bank"] if PLACES.get(r["buffer_type"]) == "l1" else 0
        if held:
            return min(held, key=lambda c: (-held[c], c))
        known = self.rows("operation_executions", "operation_id = ?", op) or self.rows("buffers") or self.rows("devices")
        return known[0]["device_id"] if known else None

    def physical(self) -> dict:
        """The tray's number for a chip -> the report's own. A program opened on part of a tray has both, and TT-NN files some things under each."""
        return {r["physical_device_id"]: r["device_id"] for r in self.rows("operation_executions")}

    def buffers(self, made, chip):
        """(the circular buffers of one program on a chip, what to say if they can't be told)."""
        kept, own = made["buffers"], self.physical()
        if None in kept or not kept:
            return kept.get(chip) or kept.get(None) or [], ""
        if not made["freed"] or set(kept) <= made["freed"]:     # numbered as the rest of the report
            moved = any(own.get(c, c) != c for c in kept)
            if moved and any(b != kept[chip] for b in kept.values()):
                return [], "The report numbers its chips in two ways and the chips' circular buffers differ, so nothing says which are this chip's."
            return kept.get(chip, []), ""
        got = next((b for c, b in kept.items() if own.get(c) == chip), None)
        return (got, "") if got is not None else ([], f"The circular buffers are filed under chip {', '.join(map(str, sorted(kept)))}, and nothing ties that to this one.")

    def named(self, op, chip) -> dict:
        """(address, place) -> the tensors there, the operation's own first and then the newest one made by then. An address is used again and again."""
        own = defaultdict(list)
        for way in ("input", "output"):
            for r in self.rows(f"{way}_tensors", "operation_id = ?", op):
                own[r["tensor_id"]] += [way] if way not in own[r["tensor_id"]] else []
        by_then = {r["tensor_id"] for way in ("input", "output") for r in self.rows(f"{way}_tensors", "operation_id <= ?", op)}
        last, chips = max(by_then, default=None), {chip} | {c for c, mine in self.physical().items() if mine == chip}
        every = {t["tensor_id"]: t for t in self.rows("tensors")}
        at = {(t["tensor_id"], t["address"]) for t in every.values() if t["address"] is not None and t["device_id"] == chip}
        at |= {(r["tensor_id"], r["address"]) for r in self.rows("device_tensors") if r["address"] is not None and r["device_id"] in chips and r["tensor_id"] in every}
        out = defaultdict(list)
        for i, address in at:
            out[address, PLACES.get(every[i]["buffer_type"])].append((every[i], own.get(i, [])))
        for there in out.values():
            there.sort(key=lambda t: (not t[1], last is not None and t[0]["tensor_id"] > last, -t[0]["tensor_id"]))
        return out

    def layout(self, op, name, chip, nth=0) -> dict:
        """Every core's L1 during one operation: {"start", "end", "size", "cores": {(x, y): [piece]}, "buffers": were circular buffers recorded}."""
        dev = next(iter(self.rows("devices", "device_id = ?", chip)), None)
        if dev is None:
            raise logs.BadLog(f"The memory report doesn't describe chip {chip}.")
        size, start = dev["worker_l1_size"], dev["address_at_first_l1_cb_buffer"]
        grid = {(x, y) for x in range(dev["num_x_compute_cores"] or dev["num_x_cores"]) for y in range(dev["num_y_compute_cores"] or dev["num_y_cores"])}
        named = self.named(op, chip)
        pages = defaultdict(int)
        for r in self.rows("buffer_pages", "operation_id = ? AND device_id = ?", op, chip):
            pages[r["address"], r["core_x"], r["core_y"]] += r["page_size"]
        if not pages:
            for r in self.rows("buffer_chunks", "operation_id = ? AND device_id = ?", op, chip):
                pages[r["address"], r["core_x"], r["core_y"]] += r["chunk_size"]
        cores, notes, seen = {xy: [] for xy in grid}, set(), set()
        for b in self.rows("buffers", "operation_id = ? AND device_id = ?", op, chip):
            place = PLACES.get(b["buffer_type"])
            if place not in ("l1", "l1_small") or (b["address"], place) in seen:
                continue
            seen.add((b["address"], place))
            there = named.get((b["address"], place), [])
            t = there[0][0] if there else None
            mine = sorted((t for t in there if t[1]), key=lambda t: t[0]["tensor_id"])
            here = {(x, y): n for (a, x, y), n in pages.items() if a == b["address"]}
            if not here:
                where = cores_in(t["memory_config"]) if t is not None else set()
                if not where and not (t is not None and "INTERLEAVED" in str(t["memory_config"])):
                    notes.add("The report doesn't say which cores hold some tensors, so they are drawn on every core. enable_detailed_buffer_report records it.")
                here = {xy: b["max_size_per_bank"] for xy in where or grid}
            what = {"name": ("Tensors " if len(mine) > 1 else "Tensor ") + " and ".join(str(x["tensor_id"]) for x, _ in mine or there[:1]), "shape": " x ".join(re.findall(r"\d+", str(t["shape"]))), "format": str(t["dtype"]).rsplit(".", 1)[-1], "role": " and ".join(w for w in ("input", "output") if any(w in ways for _, ways in mine))} if t is not None else {"name": "Tensor", "shape": "", "format": "", "role": ""}
            for xy, n in here.items():
                cores.setdefault(xy, []).append({"kind": "tensor", "start": b["address"], "end": b["address"] + n, "source": "recorded", **what})
        made = _named(self.graph(op), name, chip)
        got = made[nth] if nth < len(made) else None
        buffers, unsure = self.buffers(got, chip) if got else ([], "")
        if not buffers:
            failed = self.rows("errors", "operation_id = ?", op)
            notes.add(unsure or FAILED * bool(failed) or NO_PROGRAM * (not made) or (CACHED if got and got["cached"] is True else NO_BUFFERS))
        for i, b in enumerate(b for b in buffers if not b["shared"]):
            for xy in b["cores"]:
                cores.setdefault(xy, []).append({"kind": "buffer", "start": b["address"], "end": b["address"] + b["bytes"], "source": "recorded", "name": f"Circular buffer {i + 1}", "shape": "", "format": "", "role": ""})
        if any(b["shared"] for b in buffers):
            notes.add("Some circular buffers lie in a tensor's memory. They take no room of their own and aren't drawn.")
        return {"start": start, "end": min(size, start + dev["l1_bank_size"]), "size": size, "cores": cores, "buffers": bool(buffers), "notes": sorted(notes),
                "ran": set().union(*(b["cores"] for b in buffers)) if buffers else set()}


def fill(pieces, start, end, size, buffers) -> list[dict]:
    """The whole of one L1 by address: what is there, and the gaps between."""
    gap = {"kind": "free", "name": "Free", "source": "recorded"} if buffers else {"kind": "unknown", "name": "Free, or circular buffers", "source": "unknown"}
    out, at = [{"kind": "system", "name": "tt-metal's own, with the kernels", "start": 0, "end": start, "source": "recorded"}], start
    for p in sorted(pieces, key=lambda p: (p["start"], p["end"])):
        stop = min(p["start"], end) if at < end else p["start"]
        if stop > at:
            out.append(gap | {"start": at, "end": stop})
            at = stop
        if at >= end and p["start"] > at:
            out.append({"kind": "system", "name": "Set aside at the top", "start": at, "end": p["start"], "source": "recorded"})
        out.append(p | ({"over": True} if p["start"] < at else {}))
        at = max(at, p["end"])
    if at < end:
        out.append(gap | {"start": at, "end": end})
        at = end
    if at < size:
        out.append({"kind": "system", "name": "Set aside at the top", "start": at, "end": size, "source": "recorded"})
    return out


def books(path) -> list[Path]:
    """Memory reports that belong to a performance report, by the places tt-metal and the visualizer put them."""
    path = Path(path)
    return [*logs._near(path, "db.sqlite"), *(p for d in (path.parent.parent, path.parent.parent.parent) for p in (*d.glob("profiler-reports/*/db.sqlite"), *d.glob("memory-reports/*/db.sqlite")))]


# ---------------------------------------------------------------- traffic

def flows(run, events, chip, clock, cycles, row, tensors_) -> dict:
    """level -> [{"name", "bytes", "of_peak", "source", "note", "at"}]. A trace gives bytes; without one, what the tensors need at the least."""
    out = defaultdict(list)
    peak = chip.dram / clock        # bytes a cycle
    if events:
        t = noc_.traffic(events, chip, {})
        read = sum(n for (a, _), n in t.pairs.items() if a[0] == "dram")
        for name, n in (("Read from it", read), ("Written to it", sum(n for (_, b), n in t.pairs.items() if b[0] == "dram"))):
            out["dram"].append({"name": name, "bytes": n, "of_peak": n / cycles / peak if cycles else None, "source": "recorded", "note": "Bytes from the NoC trace, against the documented peak of all channels."})
        one = peak / len(chip.channels)
        out["dram"] += [{"name": f"Group {c}, both ways", "bytes": n, "of_peak": n / cycles / one if cycles else None, "source": "recorded", "note": "One group of three tiles, against its share of the peak.", "part": True} for c, n in sorted(t.channels.items())]
        by = defaultdict(int)
        for key, n in t.links.items():
            if key[0] in ("out", "in") and chip.dram_channel(key[1]) is None and _tensix(chip, key[1]):
                by[key[1], key[0], key[2]] += n
        for (xy, way, net), n in sorted(by.items(), key=lambda s: -s[1]):
            out["l1"].append({"name": f"Core {xy[0]},{xy[1]}, {'read' if way == 'out' else 'written'} by NoC {net}", "bytes": n, "of_peak": n / cycles / chip.link if cycles else None, "source": "recorded",
                              "note": f"Bytes from the NoC trace, against the {chip.link} bytes a cycle of the tile's link.", "against": "its link", "at": list(xy)})
    elif tensors_ and cycles:
        for way, name in (("Input", "Read from it, if each input is read once"), ("Output", "Written to it, if each output is written once")):
            n = sum(t["bytes"] or 0 for t in tensors_ if t["name"].startswith(way) and t["place"] == "dram")
            if n:
                full = n / cycles / peak
                out["dram"].append({"name": name, "bytes": n, "of_peak": full, "source": "modelled", "note": "From the tensors' shapes and the program's time. Rereading would add to it."} if full <= 1 else
                                   {"name": f"The {way.lower()}s' size. It can't all have moved: that is more than memory can do in this time", "bytes": n, "of_peak": None, "source": "modelled", "note": "An embedding, for one, reads only the rows it needs."})
    got = logs.number(row.get("DRAM BW UTIL (%)"))
    if got is not None:
        out["dram"].append({"name": "In use, by tt-npe", "bytes": None, "of_peak": got / 100, "source": "modelled", "note": "Tenstorrent's network model, run when the report was made."})
    for key, value in row.items():
        m = re.fullmatch(r"(L1 .+ Util) Avg \(%\)", key or "")
        got = logs.number(value) if m else None
        if got is not None:
            out["l1"].append({"name": m[1], "bytes": None, "of_peak": got / 100, "source": "recorded", "note": "A hardware counter, averaged over the program's cores."})
    return out


def used(level, flows_) -> float | None:
    """How much of a level is in use: for DRAM all its bytes, elsewhere the busiest user."""
    shares = [f["of_peak"] if f["of_peak"] is not None else f.get("busy") for f in flows_ if not f.get("part") and (level != "dram" or f["bytes"] is not None)] or [f["of_peak"] for f in flows_]
    shares = [s for s in shares if s is not None]
    return (sum(shares) if level == "dram" else max(shares)) if shares else None


def busy(counters) -> dict:
    """What the counters say of the units that fill and empty the registers: a share of the time, not of the bytes."""
    out = defaultdict(list)
    for level, key, name in (("srca", "UNPACK0_BUSY_THREAD0", "Unpacker 0 busy"), ("srcb", "UNPACK1_BUSY_THREAD0", "Unpacker 1 busy"), ("dst", "PACKER_BUSY", "Packer busy")):
        if key in counters and counters[key][1]:
            out[level].append({"name": name, "bytes": None, "of_peak": None, "busy": counters[key][0] / counters[key][1], "source": "recorded", "note": "A share of the program's time. It doesn't give bytes."})
    return out


def _tensix(chip, xy):
    from . import chips
    return chips.tiles(chip).get(tuple(xy)) == "tensix"
