"""Look inside one launch of a CUDA kernel: every warp over time, the lanes that were off, the addresses, and the registers.

  python3 gpu/look.py take KERNEL.cu -o look.json [--function F] [--set NAME=VALUE] [--sm N]   runs it on an L4 in your Modal workspace; asks first, costs 2 to 4 cents
  python3 gpu/look.py warps look.json [--sm N]          each SM over time, and each warp of the SMs looked at closely, with what it waited for
  python3 gpu/look.py lanes look.json                   for each instruction, how many of the 32 lanes were on
  python3 gpu/look.py memory look.json                  for each load, store and atomic: stride between lanes, cache lines touched against needed, lines warps share
  python3 gpu/look.py caches look.json                  modelled: where each load and store is answered, L1, L2 or device memory, and why it missed
  python3 gpu/look.py registers look.json               registers used against the warps that fit an SM
  python3 gpu/look.py units look.json                   for each instruction, the unit it uses, how long it takes it, and whose result it waits for
  python3 gpu/look.py slots look.json [--warps N] [--answered l1|l2|memory]    modelled: every cycle of the four schedulers, used or lost, and to what

All but `take` read the saved file: they run nothing and cost nothing. Add --json for the same as data. docs/PERF_GPU.md says what each number rests on.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def beside(name, folder=HERE):
    """A file under a name of its own: the explorer has other modules called units and cli."""
    if "gpu_" + name not in sys.modules:
        spec = importlib.util.spec_from_file_location("gpu_" + name, folder / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sys.modules["gpu_" + name] = mod
    return sys.modules["gpu_" + name]


def studio_paths():
    """Where `take` finds the backend. The views need none of it, so whoever loads this file keeps their own order of folders."""
    for p in (HERE.parent / "perf", HERE.parent / "perf" / "backends" / "cuda"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))


units = beside("units")

BINS = 96                       # pieces the launch is cut into for the picture of all SMs
LINE, SECTOR = 128, 32          # bytes of a cache line, and of the part of one that is moved
WARPS = 16                      # at most this many warps of the middle block have every instruction traced
PAGE, MOST = 2000, 40_000       # rows of one studio answer, and of one table
FILE, WARP, PARTITIONS = 65536, 32, 4       # 4-byte registers an SM holds, lanes of a warp, and the SM's four parts, each with a quarter of both
MODEL = HERE.parent / "cache" / "model.py"            # the simulator all chips share
KINDS = "'sb_wait','bar','mbar_wait'"


# ---------------------------------------------------------------- one paid run, saved

def take(path, gpu="L4", function=None, inputs=None, sms=()):
    studio_paths()
    import cuda_run
    import cuda_studio
    import cuda_waits as waits
    from concurrent.futures import ThreadPoolExecutor
    with cuda_studio.Studio(gpu) as studio:
        job = cuda_run.Launch(studio, path, function, inputs)
        some = min(WARPS, job.per_block)
        first = {"cta": job.blocks // 2, "warp": 0, "count": some}
        with ThreadPoolExecutor(5) as pool:
            plain = pool.submit(cuda_run.attempt, job.call, "run", bench=True, gpu_type=gpu)          # the launch by itself, with nothing noted in it
            timed = pool.submit(cuda_run.attempt, job.call, "ktime", gpu_type=gpu, summary_only=True)
            traced = pool.submit(cuda_run.attempt, job.call, "sass_trace", gpu_type=gpu, reads="memory", limit=1024, ring_bytes=1 << 19, max_bytes=8_000_000, warps=first)
            worded = pool.submit(cuda_run.attempt, job.call, "sass_textedit", dump_only=True, read_only=True, ctrl={"spans": True}, max_bytes=8_000_000)
            listed = pool.submit(cuda_run.attempt, job.call, "sass_provenance", max_bytes=8_000_000)
        out = {"look": 1, "gpu": gpu, "file": Path(path).name, "function": job.function, "digest": job.digest, "blocks": job.blocks, "warps_a_block": job.per_block,
               "inputs": job.plan["inputs"], "made_up": job.plan["made_up"], "notes": [], "plain": None, "time": None, "trace": None,
               "source": Path(path).read_text(encoding="utf-8", errors="replace")}
        kernel = next((k for k in job.build.get("kernels", []) if k["function"] == job.function), {})
        out["registers"] = {"used": kernel.get("registers"), "live_peak": kernel.get("live_peak"), "shared_bytes": kernel.get("shared_bytes")}
        rows = (listed.result()[0] or {}).get("rows")
        out["rows"] = {r["idx"]: [next((s["shown"] for s in r.get("stack") or [] if s.get("file", "").endswith(".cu") and s.get("shown")), None), r["sass"]]
                       for r in rows if "idx" in r} if isinstance(rows, list) else {}

        got, why = worded.result()
        out["control"] = units.for_listing((got or {}).get("text") or "", out["rows"])
        if not out["control"]:
            out["notes"].append(f"The scheduling in the machine code could not be read, so what an instruction waits for isn't known.{' The studio said: ' + why[:300] if why else ''}")

        def read(tool, **more):          # these only read what is stored, so asking again is free and safe
            for left in (3, 2, 1, 0):
                try:
                    return studio.call(tool, **more)
                except cuda_studio.StudioError as err:
                    if "did not answer" not in str(err) or not left:
                        raise

        def table(run, sql):
            rows = []
            while len(rows) < MOST:
                page = waits.table(read("ktime_query", run_id=run, sql=f"{sql} LIMIT {PAGE} OFFSET {len(rows)}", limit=PAGE)["text"])
                rows += [cuda_run.numbers(r) for r in page]
                if len(page) < PAGE:
                    break
            return rows
        got, why = plain.result()
        if got and got.get("benchmark"):
            b = got["benchmark"]
            clock = b.get("sm_clock_mhz")
            out["plain"] = {"us": b["median_us"], "low": b["min_us"], "high": b["max_us"], "samples": b["iters"],
                            "mhz": [clock["before"], clock["after"]] if isinstance(clock, dict) else [clock, clock]}
        else:
            out["notes"].append(f"The plain launch could not be timed. The studio said: {(why or 'nothing')[:300]}")
        got, why = timed.result()
        if got:
            run = got["run_id"]
            whole = table(run, "SELECT count(*) n, count(t_exit) ended, min(t_entry) a, max(t_exit) b FROM warps")[0]
            if waits.number(whole["b"]) is None:
                out["notes"].append("The SMs' clocks could not be lined up, so there is no picture of warps over time.")
            else:
                each = max(1, -(-(whole["b"] + 1) // BINS))
                edge = lambda c: f"SELECT sm, CAST({c}/{each} AS INTEGER) bin, count(*) n, sum({c}) at FROM warps WHERE t_exit IS NOT NULL GROUP BY sm, bin ORDER BY sm, bin"  # noqa: E731
                per_sm = table(run, "SELECT sm, warps, ctas, t_entry, t_exit, live FROM sms ORDER BY sm")
                last = max(per_sm, key=lambda s: s["t_exit"])["sm"]
                usual = sorted(per_sm, key=lambda s: s["t_exit"])[len(per_sm) // 2]["sm"]
                close = {}
                for sm in dict.fromkeys(sms or (last, usual)):
                    close[int(sm)] = {"warps": table(run, f"SELECT warp, cta, t_entry a, t_exit b FROM warps WHERE sm={int(sm)} ORDER BY a, warp"),
                                      "waits": table(run, "SELECT s.warp, s.point, s.t, s.wait FROM stamps s JOIN points p ON p.id=s.point JOIN warps w ON w.warp=s.warp "
                                                          f"WHERE w.sm={int(sm)} AND s.wait>0 AND s.home=1 AND p.kind IN ({KINDS}) ORDER BY s.warp, s.t")}
                out["time"] = {"each": each, "end": whole["b"], "warps": whole["n"], "sms": per_sm, "starts": table(run, edge("t_entry")), "ends": table(run, edge("t_exit")), "close": close,
                               "points": table(run, f"SELECT id, kind, row, text, classes, producer, producer_row, loop FROM points WHERE kind IN ({KINDS})"),
                               "slowed": got["summary"].get("key_metrics", {}).get("overhead_ratio")}
        else:
            out["notes"].append(f"The warps could not be timed. The studio said: {why[:300]}")
        got, why = traced.result()
        if got:
            base = got["page"]["warp"]
            out["trace"] = []
            for n in range(some):
                page = got["page"] if not n else read("sass_trace_get", run_id=got["run_id"], warp=base + n, limit=1024, max_bytes=8_000_000)
                page = page.get("page", page)
                out["trace"].append({"warp": base + n, "total": page["total"], "lost": page.get("lost") or 0, "steps": steps(page["records"])})
        else:
            out["notes"].append(f"No warp could be traced, so lanes and addresses aren't known. The studio said: {why[:300]}")
    return out


def width(sass):
    """Bytes a lane moves with this memory instruction."""
    op = sass.split()[1 if sass.startswith("@") else 0]
    for part, size in ((".128", 16), (".64", 8), ("16", 2)):
        if part in op:
            return size
    return 1 if re.search(r"\.[US]?8\b", op) else 4


def steps(records):
    """A trace's records, one for each register written, as one step for each instruction run: [row, lanes on, [space, r|w|a, bytes a lane, addresses]?]."""
    out, seen, dests = [], None, set()
    for r in records:
        if r["row"] != seen or str(r.get("dest")) in dests:        # the same row and register again is its next run
            seen, dests = r["row"], set()
            out.append([r["row"], int(r["mask"])])
        dests.add(str(r.get("dest")))
        a = r.get("addr")
        if a and len(out[-1]) == 2:
            how = "a" if re.search(r"\bATOM|\bRED|\bSUATOM", r["sass"]) else "w" if a.get("access") == "write" else "r"
            lanes = {int(k): int(v, 16) if isinstance(v, str) else v for k, v in a["lanes"].items() if v is not None}
            out[-1].append([a["space"], how, width(r["sass"]), [lanes[k] for k in sorted(lanes) if int(r["mask"]) >> k & 1]])
    return out


# ---------------------------------------------------------------- the views: pure, from the saved run

class Missing(ValueError):
    """The saved run doesn't hold what a view needs. The text says why."""


def line_of(run, row):
    return (run["rows"].get(str(int(row))) or run["rows"].get(int(row)) or [None, ""])


def warps(run, sm=None) -> dict:
    t = run["time"]
    if not t:
        raise Missing(" ".join(run["notes"]) or "The warps were not timed.")
    each, bins = t["each"], int(t["end"] // t["each"]) + 1
    sms = []
    for s in t["sms"]:
        alive, now = [0.0] * bins, 0.0
        starts = {int(r["bin"]): r for r in t["starts"] if r["sm"] == s["sm"]}
        ends = {int(r["bin"]): r for r in t["ends"] if r["sm"] == s["sm"]}
        for b in range(bins):
            a, z = starts.get(b), ends.get(b)
            size = min(each, t["end"] - b * each) or 1
            alive[b] = round((now * size + (a["n"] * (b * each + size) - a["at"] if a else 0) - (z["n"] * (b * each + size) - z["at"] if z else 0)) / size, 2)
            now += (a["n"] if a else 0) - (z["n"] if z else 0)
        sms.append({"sm": int(s["sm"]), "warps": int(s["warps"]), "blocks": int(s["ctas"]), "first": s["t_entry"], "last": s["t_exit"], "alive": alive})
    points = {p["id"]: p for p in t["points"]}
    close = []
    for k, v in t["close"].items():
        if sm is not None and int(k) != sm:
            continue
        held = {}
        for w in v["waits"]:
            p = points[w["point"]]
            row = p["producer_row"] if isinstance(p["producer_row"], (int, float)) else p["row"]
            held.setdefault(w["warp"], []).append({"from": w["t"] - w["wait"], "to": w["t"], "at": int(p["row"]), "for": int(row), "text": p["producer"] or p["text"], "line": line_of(run, row)[0], "kind": p["classes"] or p["kind"]})
        rows = [{"warp": int(w["warp"]), "block": w["cta"], "start": w["a"], "end": w["b"], "waits": held.get(w["warp"], [])} for w in v["warps"]]
        most, now = 0, 0
        for _, way in sorted([(w["start"], 1) for w in rows] + [(w["end"], -1) for w in rows]):
            now += way
            most = max(most, now)
        close.append({"sm": int(k), "most_alive": most, "warps": rows})
    if sm is not None and not close:
        raise Missing(f"SM {sm} was not looked at closely. This run has SM {', '.join(map(str, t['close']))}. Take another with --sm {sm}.")
    loops = sum(bool(p.get("loop")) for p in t["points"])
    notes = ["Cycles from the first warp's start. SMs' clocks were lined up to about a microsecond on an L4, so a smaller difference between two SMs means nothing."]
    if t["slowed"] and t["slowed"] > 1.02:
        notes.append(f"Noting the times made a warp take {t['slowed']:.2f} times as long.")
    if loops:
        notes.append(f"{loops} of the waits are in loops: only the last pass is shown, so a warp waited for longer than its waits add up to.")
    if t["warps"] < run["blocks"] * run["warps_a_block"]:
        notes.append(f"Only the first {t['warps']:,.0f} of {run['blocks'] * run['warps_a_block']:,} warps were timed.")
    return {"source": "measured", "unit": "cycles", "end": t["end"], "each": each, "sms": sms, "close": close, "notes": notes}


def traced(run):
    if not run["trace"]:
        raise Missing(" ".join(run["notes"]) or "No warp was traced.")
    short = [w for w in run["trace"] if w["lost"] or w["total"] > len(w["steps"]) and w["total"] > 1024]
    notes = [f"From {len(run['trace'])} warp{'s' * (len(run['trace']) != 1)} of the middle block, of {run['blocks'] * run['warps_a_block']:,} in all. Other blocks may differ."]
    if short:
        notes.append(f"{len(short)} of them ran more than the trace holds, so only their beginning is counted.")
    return notes


def lanes(run) -> dict:
    notes, by = traced(run), {}
    for w in run["trace"]:
        for s in w["steps"]:
            by.setdefault(s[0], []).append(bin(s[1]).count("1"))
    rows = [{"row": r, "line": line_of(run, r)[0], "text": line_of(run, r)[1], "runs": len(n), "on": round(sum(n) / len(n), 2), "least": min(n), "most": max(n)} for r, n in sorted(by.items())]
    runs = sum(r["runs"] for r in rows)
    lines = {}
    for r in rows:
        at = lines.setdefault(r["line"], [0, 0.0])
        at[0] += r["runs"]
        at[1] += r["runs"] * (WARP - r["on"])
    return {"source": "measured", "on": round(sum(r["runs"] * r["on"] for r in rows) / runs / WARP, 4) if runs else None, "instructions": rows,
            "lines": [{"line": k, "runs": n, "off": round(off / n / WARP, 4), "part_of_all_lost": round(off / (sum(v[1] for v in lines.values()) or 1), 4)}
                      for k, (n, off) in sorted(lines.items(), key=lambda kv: -kv[1][1])],
            "notes": [*notes, "Counted for instructions that write a register or touch memory. A branch or a barrier does neither, so it isn't in the list."]}


def pattern(addresses, size):
    gaps = Counter(b - a for a, b in zip(addresses, addresses[1:]))
    if not gaps:
        return "one lane", None
    step, n = gaps.most_common(1)[0]
    if n < 0.8 * sum(gaps.values()):
        return "scattered", None
    return ("the same address" if step == 0 else "side by side" if step == size else f"every {step:,} bytes"), step


def memory(run) -> dict:
    notes, by, touched, places = traced(run), {}, {}, []
    for w in run["trace"]:
        last = {}
        for s in w["steps"]:
            if len(s) < 3 or not s[2][3]:
                continue
            space, how, size, at = s[2]
            o = by.setdefault(s[0], {"space": space, "how": how, "bytes": size, "runs": 0, "lines": 0, "sectors": 0, "need": 0, "patterns": Counter(), "next": Counter()})
            sectors = {(a + d) // SECTOR for a in at for d in range(0, size, 4)}
            o["runs"] += 1
            o["sectors"] += len(sectors)
            o["lines"] += len({x * SECTOR // LINE for x in sectors})
            o["need"] += -(-len({a for a in at}) * size // SECTOR)
            o["patterns"][pattern(at, size)[0]] += 1
            if s[0] in last:
                o["next"][at[0] - last[s[0]]] += 1
            last[s[0]] = at[0]
            if space in ("global", "generic"):
                for x in {x * SECTOR // LINE for x in sectors}:
                    t = touched.setdefault(x, {"r": set(), "w": set()})
                    t["r" if how == "r" else "w"].add(w["warp"])
    rows = []
    for r, o in sorted(by.items()):
        step, n = o["next"].most_common(1)[0] if o["next"] else (None, 0)
        moved = o["space"] != "shared"          # shared memory isn't a cache: no lines or sectors move, so there is nothing to waste
        rows.append({"row": r, "line": line_of(run, r)[0], "text": line_of(run, r)[1], "space": o["space"], "how": {"r": "read", "w": "write", "a": "atomic"}[o["how"]], "bytes": o["bytes"], "runs": o["runs"],
                     "pattern": o["patterns"].most_common(1)[0][0], "lines": round(o["lines"] / o["runs"], 2) if moved else None, "sectors": round(o["sectors"] / o["runs"], 2) if moved else None,
                     "sectors_needed": round(o["need"] / o["runs"], 2) if moved else None,
                     "used": round(min(1.0, o["need"] / o["sectors"]), 4) if moved else None, "next": step if n * 2 > sum(o["next"].values()) else None})
    for x in sorted(touched):          # addresses of one array lie close together. The addresses themselves are left out: they mean nothing to a reader
        if not places or x * LINE - places[-1]["end"] > 1 << 20:
            places.append({"start": x * LINE, "end": 0, "lines": 0, "shared": 0, "fought": 0})
        p, t = places[-1], touched[x]
        p["end"] = (x + 1) * LINE
        p["lines"] += 1
        p["shared"] += len(t["r"] | t["w"]) > 1
        p["fought"] += bool(t["w"]) and len(t["r"] | t["w"]) > 1
    return {"source": "measured", "line_bytes": LINE, "sector_bytes": SECTOR, "instructions": rows,
            "places": [{"name": f"region {i + 1}", "span": p["end"] - p["start"], "lines": p["lines"], "shared": p["shared"], "written_and_shared": p["fought"]} for i, p in enumerate(places)],
            "notes": [*notes, "Needed is the fewest 32-byte sectors that could hold the bytes the lanes asked for. Whether an access hit a cache isn't known: that needs hardware counters, which Modal's cards "
                              "don't give.", "Regions are addresses less than 1 MiB apart, so two arrays that touch are one.",
                      *(["Shared memory isn't a cache, so its loads and stores move no lines or sectors and none are counted for them."] if any(r["space"] == "shared" for r in rows) else [])]}


def levels(run) -> tuple:
    """The card's caches, with L1 as large as this launch leaves it, and a sentence about that."""
    chip = json.loads((HERE.parent / "chips" / f"{run['gpu'].lower()}.json").read_text(encoding="utf-8"))
    aside = (run["registers"]["shared_bytes"] or 0) * max(1, fit(run["registers"]["used"] or 8) // run["warps_a_block"])
    size = 91136 if not aside else 58368 if aside <= 32 << 10 else 21504           # chips/l4.json, First cache, bytes that all stay by shared memory
    out = [dict(m) for m in chip["memory"]]
    next(m for m in out if m["id"] == "l1")["size"] = {"value": size, "unit": "bytes", "kind": "measured", "source": "gpu/caches.cu"}
    return out, f"L1 is taken as {size / 1024:.0f} KB" + (f", what was left when about as much shared memory was set aside ({aside:,} bytes an SM)." if aside else ", what a launch without shared memory has.")


def requests(run):
    """(time, warp, address, bytes, how, row) for the simulator: one request for each stretch of touched sectors in a line. Warps take turns, an instruction each: their real order isn't known."""
    for at in range(max(len(w["steps"]) for w in run["trace"])):
        for n, w in enumerate(run["trace"]):
            s = w["steps"][at] if at < len(w["steps"]) else ()
            if len(s) < 3 or s[2][0] not in ("global", "generic"):
                continue
            _, how, size, lanes_ = s[2]
            first, last = None, None
            for a in sorted(set(lanes_)):
                if first is not None and a // LINE == first // LINE and a // SECTOR <= (last - 1) // SECTOR + 1:
                    last = max(last, a + size)
                else:
                    if first is not None:
                        yield at, n, first, last - first, how, s[0]
                    first, last = a, a + size
            if first is not None:
                yield at, n, first, last - first, how, s[0]


def caches(run) -> dict:
    notes = traced(run)
    if not MODEL.is_file():
        raise Missing("This view needs the cache simulator, cache/model.py, and this copy of the explorer doesn't have it yet.")
    spec = importlib.util.spec_from_file_location("cache_model", str(MODEL))
    model = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(model)
    memory_, about = levels(run)
    asked = list(requests(run))
    if not asked:
        raise Missing("The traced warps never touched global memory, so no cache was asked.")
    got = model.run([m for m in memory_ if m["id"] in ("l1", "l2", "dram", "tlb1", "tlb2")], [r for r in asked if r[4] != "a"], enter="l1", coherent=False) if any(r[4] != "a" for r in asked) else {"levels": [], "left_out": []}
    out = []
    for x in got["levels"]:
        if not x["accesses"]:
            continue
        rows = [{"row": r, "line": line_of(run, r)[0], "text": line_of(run, r)[1], **{k: t[k] for k in ("accesses", "hits", "misses", "passed", "reasons")}} for r, t in sorted(x["sites"].items())]
        out.append({"id": x["id"], "kind": x["kind"], **{k: x[k] for k in ("accesses", "hits", "misses", "passed", "reasons")}, "bytes_in": x.get("bytes_in"), "bytes_out": x.get("bytes_out"),
                    "fetched": x.get("fetched"), "used": x.get("used"), "instructions": rows})
    atomics = sum(r[4] == "a" for r in asked)
    return {"source": "modelled", "requests": len(asked), "atomics": atomics, "levels": out,
            "notes": ["The addresses are measured. Where they are answered is modelled from the L4's measured caches; no hardware counter was read.", about, *notes,
                      "Only these warps run here, on empty caches. In the real launch 48 warps share an L1 and 58 SMs the L2, so there is less room, and lines may be there because another block asked for them.",
                      "Checked against timed loads on an L4: the same while the data fits L1. Just past that the model misses everything and the card about a third, so capacity misses are too many here.",
                      *([f"{atomics:,} requests are atomics. L2 does those, so they aren't in the counts."] if atomics else []), *got["left_out"]]}


def fit(registers):
    """Warps an SM can hold when each uses this many registers, by its register file alone. They are given out in eights."""
    return PARTITIONS * min(12, FILE // PARTITIONS // WARP // max(8, -(-registers // 8) * 8))


def registers(run) -> dict:
    r = run["registers"]
    if not r["used"]:
        raise Missing("The build didn't say how many registers the kernel uses.")
    steps_, n = [], 8
    while n <= 256:
        if not steps_ or fit(n) != steps_[-1]["warps"]:
            steps_.append({"registers": n, "warps": fit(n)})
        else:
            steps_[-1]["registers"] = n
        n += 8
    seen = [c["most_alive"] for c in warps(run)["close"]] if run["time"] else []
    blocks = fit(r["used"]) // run["warps_a_block"]
    notes = ["Modelled from the L4's 256 KB of registers an SM, given out in eights, and its 48 places for warps. Whole blocks must fit."]
    if r["shared_bytes"]:
        notes.append(f"Each block also takes {r['shared_bytes']:,} bytes of shared memory, which can fit fewer.")
    if seen and max(seen) > fit(r["used"]):
        notes.append("More warps were seen alive at once than this model allows, so it is wrong for this kernel.")
    return {"source": "modelled", "used": r["used"], "live_peak": r["live_peak"], "warps_fit": fit(r["used"]), "blocks_fit": blocks, "warps_in_whole_blocks": blocks * run["warps_a_block"],
            "most_alive_seen": max(seen) if seen else None, "table": steps_, "notes": notes}


def alive(run) -> int:
    """Warps to play on an SM when nobody says: the most seen alive at once, else as many whole blocks as its registers leave room for, and never more than were launched."""
    block = run.get("warps_a_block") or 1
    seen = [c["most_alive"] for c in warps(run)["close"]] if run.get("time") else []
    room = max(seen, default=0) or fit((run.get("registers") or {}).get("used") or 1)
    launched = (run.get("blocks") or 0) * block or room
    return min(units.SLOTS * units.PARTITIONS, max(1, min(room, launched) // block) * block)


def slots(run, warps_=None, answered="l1") -> dict:
    return units.slots(run, alive(run) if warps_ is None else warps_, answered)


# ---------------------------------------------------------------- in words

SHADES = " .:-=+*#%@"


def say_warps(v):
    top = max((max(s["alive"]) for s in v["sms"]), default=1) or 1
    print(f"Warps alive on each SM, {v['each']:,.0f} cycles a letter; '@' is {top:.0f}")
    for s in v["sms"]:
        print(f"  SM {s['sm']:>3} {''.join(SHADES[min(9, round(a / top * 9))] for a in s['alive'])} {s['warps']:>6,} warps, last out at {s['last']:,.0f}")
    for c in v["close"]:
        print(f"SM {c['sm']}: at most {c['most_alive']} warps alive at once; its first 24 of {len(c['warps']):,}, '-' alive, 'w' in a wait that was timed")
        shown = c["warps"][:24]
        lo, hi = min(w["start"] for w in shown), max(w["end"] for w in shown)
        size = max(1, (hi - lo) / 80)
        for w in shown:
            text = [" "] * 81
            for a, b, x in [(w["start"], w["end"], "-"), *((h["from"], h["to"], "w") for h in w["waits"])]:
                for i in range(max(0, int((a - lo) / size)), min(80, int((b - lo) / size)) + 1):
                    text[i] = x
            print(f"  {w['warp']:>8} {''.join(text)}")
        total, cost = sum(w["end"] - w["start"] for w in c["warps"]) or 1, Counter()
        for w in c["warps"]:
            for h in w["waits"]:
                cost[h["line"], h["text"]] += h["to"] - h["from"]
        for (line, text), n in cost.most_common(5):
            print(f"    {n / total:>4.0%} of its warps' lives waiting for {'line ' + str(line) + ', ' if line else ''}{text}")


def say_lanes(v):
    print(f"{v['on']:.0%} of the lanes were on, over all instructions")
    for r in v["lines"][:12]:
        print(f"  {'line ' + str(r['line']) if r['line'] else 'no line':<9} {r['runs']:>7,} run, {r['off']:>4.0%} of lanes off, {r['part_of_all_lost']:>4.0%} of all that was lost")
    print("  the instructions with the most lanes off:")
    for r in sorted(v["instructions"], key=lambda r: r["on"])[:12]:
        print(f"  #{r['row']:<5} {r['on']:>5.1f} of 32 on ({r['least']} to {r['most']}), {r['runs']:>6,} times  {r['text']}")


def say_memory(v):
    for r in v["instructions"]:
        print(f"  {'line ' + str(r['line']) if r['line'] else 'no line':<9}{r['how']:<7}{r['bytes']:>2} bytes a lane, {r['space']}, {r['pattern']}; " + ("" if r["used"] is None else f"{r['sectors']:.3g} sectors in {r['lines']:.3g} lines where {r['sectors_needed']:.3g} would do ({r['used']:.0%} used), ")
              + f"{r['runs']:,} times" + (f", then {r['next']:+,} bytes" if r["next"] is not None else "") + f"  #{r['row']} {r['text']}")
    for p in v["places"]:
        print(f"  {p['name']}: {p['lines']:,} lines over {p['span']:,} bytes; {p['shared']:,} touched by more than one of these warps, {p['written_and_shared']:,} of them written")


def say_caches(v):
    for x in v["levels"]:
        asked = x["accesses"] or 1
        why = ", ".join(f"{n:,} {k}" for k, n in x["reasons"].items() if n)
        print(f"  {x['id']:<6}{x['accesses']:>8,} asked, {x['hits'] / asked:>4.0%} answered" + (f"; missed: {why}" if why else "") + (f"; {x['passed']:,} writes passed by" if x["passed"] else "")
              + (f"; {x['used'] / x['fetched']:.0%} of the bytes fetched were used" if x.get("fetched") and x.get("used") is not None else ""))
        if x["kind"] == "cache":
            for r in sorted(x["instructions"], key=lambda r: -r["misses"])[:6]:
                print(f"        {'line ' + str(r['line']) if r['line'] else 'no line':<9}{r['misses']:>7,} of {r['accesses']:,} missed  #{r['row']} {r['text']}")


def say_units(v):
    for r in v["rows"]:
        c = r["control"]
        names = "/".join(r["can"]) or "none"
        text = f"  #{r['row']:<4} {r['sass'][:46]:<46} {names + ('' if r['sure'] or not r['can'] else '?'):<19}{'' if r['busy'] is None else format(r['busy'], 'g') + ' cy':<6}"
        if c:
            text += f" next after {c['stall']}" + (" or another warp" if c["yields"] else "")
            for w in r["waits"]:
                by = ", ".join(f"#{o['row']}" + (" of the turn before" if o["from_the_turn_before"] else "") + (" to read its registers" if o["until"] != "result" else "") for o in w["on"])
                text += f"; waits for {by or 'a barrier nothing here sets'}"
        if r["bank"] and r["bank"]["extra"]:
            text += f"; {r['bank']['most_in_one']} registers from one bank, up to {r['bank']['extra']} cycle more"
        print(text)
    print("  " + ", ".join(f"{n} {k}" for k, n in v["units"].items()))


WHY = {"count": "the compiler's own stall count", "result": "a result that wasn't there yet", "sync": "other warps at a barrier", "empty": "no warp left on that scheduler"}


def say_slots(v):
    s = v["slots"]
    print(f"{v['warps']} warps, {v['cycles']:,} cycles, {s['all']:,} places for an instruction in the four schedulers")
    print(f"  {s['used'] / s['all']:>5.1%} used")
    for k, n in s.items():
        if k not in ("all", "used"):
            print(f"  {n / s['all']:>5.1%} lost: {WHY.get(k) or 'the ' + k[5:] + ' unit was busy'}")
    for w in v["worst"][:8]:
        print(f"    {w['slots']:>7,}  {WHY.get(w['cause']) or w['cause'][5:] + ' busy'}: #{w['row']} {w['sass']}" + (f" (line {w['line']})" if w["line"] else ""))
    print("  busy: " + ", ".join(f"{u} {x['share']:.0%}" for u, x in v["units"].items() if x["busy_cycles"]))
    print("  not in the model: " + "; ".join(v["left_out"]))


def say_registers(v):
    print(f"{v['used']} registers used, {v['live_peak']} needed at once at the busiest place")
    print(f"{v['warps_fit']} warps fit an SM, {v['warps_in_whole_blocks']} in whole blocks" + (f"; {v['most_alive_seen']} were seen alive at once" if v["most_alive_seen"] else ""))
    print("  " + ", ".join(f"up to {t['registers']}: {t['warps']}" for t in v["table"]))


VIEWS = {"warps": (warps, say_warps), "lanes": (lanes, say_lanes), "memory": (memory, say_memory), "caches": (caches, say_caches), "registers": (registers, say_registers), "units": (units.table, say_units), "slots": (slots, say_slots)}


def main(argv=None) -> int:
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("what", choices=["take", *VIEWS])
    a.add_argument("file")
    a.add_argument("-o", dest="out")
    a.add_argument("--function")
    a.add_argument("--set", action="append", default=[], metavar="NAME=VALUE")
    a.add_argument("--sm", type=int, action="append")
    a.add_argument("--warps", type=int)
    a.add_argument("--answered", choices=list(units.ANSWERS), default="l1")
    a.add_argument("--json", action="store_true")
    a = a.parse_args(argv)
    if a.what == "take":
        studio_paths()
        import backends
        ask_person = beside("cli", HERE.parent / "perf").ask_person
        mod = backends.load("cuda")
        state = mod.ready()
        if not state.ok or not a.out:
            print(state.why if not state.ok else "Say where to save it: -o look.json", file=sys.stderr)
            return 2
        if not ask_person({"title": mod.TITLE, "cost": "three runs of the kernel: a plain one, one with every warp's waits timed, and one traced. " + state.cost}):
            print("That costs money, so a person has to agree at a terminal. Nothing was run.", file=sys.stderr)
            return 2
        got = take(a.file, function=a.function, inputs=dict(x.split("=", 1) for x in a.set) or None, sms=a.sm or ())
        Path(a.out).write_text(json.dumps(got), encoding="utf-8")
        print("\n".join([f"Saved to {a.out}.", *got["notes"]]))
        return 0
    try:
        run = json.loads(Path(a.file).read_text(encoding="utf-8"))
        if not isinstance(run, dict) or run.get("look") != 1:
            raise Missing(f"{a.file} was not saved by `take`.")
        make, say = VIEWS[a.what]
        got = make(run, a.sm[0]) if a.what == "warps" and a.sm else make(run, a.warps, a.answered) if a.what == "slots" else make(run)
    except (OSError, ValueError) as err:
        print(err, file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps({"file": run["file"], "function": run["function"], "gpu": run["gpu"], **got}, indent=1))
        return 0
    print(f"{run['function']} in {run['file']}, on an {run['gpu']}")
    say(got)
    for n in got["notes"]:
        print(f"  note: {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
