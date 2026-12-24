"""Look inside one launch of a CUDA kernel: every warp over time, the lanes that were off, the addresses, and the registers.

  python3 gpu/look.py take KERNEL.cu -o look.json [--function F] [--set NAME=VALUE] [--sm N]   runs it on an L4 in your Modal workspace; asks first, costs 2 to 4 cents
  python3 gpu/look.py warps look.json [--sm N]          each SM over time, and each warp of the SMs looked at closely, with what it waited for
  python3 gpu/look.py lanes look.json                   for each instruction, how many of the 32 lanes were on
  python3 gpu/look.py memory look.json                  for each load, store and atomic: stride between lanes, cache lines touched against needed, lines warps share
  python3 gpu/look.py registers look.json               registers used against the warps that fit an SM

The last four read the saved file: they run nothing and cost nothing. Add --json for the same as data. docs/PERF_GPU.md says what each number rests on.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE.parent / "perf", HERE.parent / "perf" / "backends" / "cuda"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

BINS = 96                       # pieces the launch is cut into for the picture of all SMs
LINE, SECTOR = 128, 32          # bytes of a cache line, and of the part of one that is moved
WARPS = 16                      # at most this many warps of the middle block have every instruction traced
PAGE, MOST = 2000, 40_000       # rows of one studio answer, and of one table
FILE, WARP, PARTITIONS = 65536, 32, 4       # 4-byte registers an SM holds, lanes of a warp, and the SM's four parts, each with a quarter of both
KINDS = "'sb_wait','bar','mbar_wait'"


# ---------------------------------------------------------------- one paid run, saved

def take(path, gpu="L4", function=None, inputs=None, sms=()):
    import cuda_run
    import cuda_studio
    import cuda_waits as waits
    from concurrent.futures import ThreadPoolExecutor
    with cuda_studio.Studio(gpu) as studio:
        job = cuda_run.Launch(studio, path, function, inputs)
        some = min(WARPS, job.per_block)
        first = {"cta": job.blocks // 2, "warp": 0, "count": some}
        with ThreadPoolExecutor(3) as pool:
            timed = pool.submit(cuda_run.attempt, job.call, "ktime", gpu_type=gpu, summary_only=True)
            traced = pool.submit(cuda_run.attempt, job.call, "sass_trace", gpu_type=gpu, reads="memory", limit=1024, ring_bytes=1 << 18, max_bytes=8_000_000, warps=first)
            listed = pool.submit(cuda_run.attempt, job.call, "sass_provenance", max_bytes=8_000_000)
        out = {"look": 1, "gpu": gpu, "file": Path(path).name, "function": job.function, "digest": job.digest, "blocks": job.blocks, "warps_a_block": job.per_block,
               "inputs": job.plan["inputs"], "made_up": job.plan["made_up"], "notes": [], "time": None, "trace": None}
        kernel = next((k for k in job.build.get("kernels", []) if k["function"] == job.function), {})
        out["registers"] = {"used": kernel.get("registers"), "live_peak": kernel.get("live_peak"), "shared_bytes": kernel.get("shared_bytes")}
        rows = (listed.result()[0] or {}).get("rows")
        out["rows"] = {r["idx"]: [next((s["shown"] for s in r.get("stack") or [] if s.get("file", "").endswith(".cu") and s.get("shown")), None), r["sass"]]
                       for r in rows if "idx" in r} if isinstance(rows, list) else {}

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
        rows.append({"row": r, "line": line_of(run, r)[0], "text": line_of(run, r)[1], "space": o["space"], "how": {"r": "read", "w": "write", "a": "atomic"}[o["how"]], "bytes": o["bytes"], "runs": o["runs"],
                     "pattern": o["patterns"].most_common(1)[0][0], "lines": round(o["lines"] / o["runs"], 2), "sectors": round(o["sectors"] / o["runs"], 2), "sectors_needed": round(o["need"] / o["runs"], 2),
                     "used": round(min(1.0, o["need"] / o["sectors"]), 4), "next": step if n * 2 > sum(o["next"].values()) else None})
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
                              "don't give.", "Regions are addresses less than 1 MiB apart, so two arrays that touch are one."]}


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
        print(f"  {'line ' + str(r['line']) if r['line'] else 'no line':<9}{r['how']:<7}{r['bytes']:>2} bytes a lane, {r['space']}, {r['pattern']}; {r['sectors']:.3g} sectors in {r['lines']:.3g} lines where {r['sectors_needed']:.3g} would do "
              f"({r['used']:.0%} used), {r['runs']:,} times" + (f", then {r['next']:+,} bytes" if r["next"] is not None else "") + f"  #{r['row']} {r['text']}")
    for p in v["places"]:
        print(f"  {p['name']}: {p['lines']:,} lines over {p['span']:,} bytes; {p['shared']:,} touched by more than one of these warps, {p['written_and_shared']:,} of them written")


def say_registers(v):
    print(f"{v['used']} registers used, {v['live_peak']} needed at once at the busiest place")
    print(f"{v['warps_fit']} warps fit an SM, {v['warps_in_whole_blocks']} in whole blocks" + (f"; {v['most_alive_seen']} were seen alive at once" if v["most_alive_seen"] else ""))
    print("  " + ", ".join(f"up to {t['registers']}: {t['warps']}" for t in v["table"]))


VIEWS = {"warps": (warps, say_warps), "lanes": (lanes, say_lanes), "memory": (memory, say_memory), "registers": (registers, say_registers)}


def main(argv=None) -> int:
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("what", choices=["take", *VIEWS])
    a.add_argument("file")
    a.add_argument("-o", dest="out")
    a.add_argument("--function")
    a.add_argument("--set", action="append", default=[], metavar="NAME=VALUE")
    a.add_argument("--sm", type=int, action="append")
    a.add_argument("--json", action="store_true")
    a = a.parse_args(argv)
    if a.what == "take":
        import backends
        from cli import ask_person
        mod = backends.load("cuda")
        state = mod.ready()
        if not state.ok or not a.out:
            print(state.why if not state.ok else "Say where to save it: -o look.json", file=sys.stderr)
            return 2
        if not ask_person({"title": mod.TITLE, "cost": "two timed runs of the kernel. " + state.cost}):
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
        got = make(run, a.sm[0]) if a.what == "warps" and a.sm else make(run)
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
