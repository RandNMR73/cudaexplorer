"""Where memory and time went, as paths of calls: the flame graphs of saved answers, for the command, the agent tools and the page.

    python3 explorer.py flame [ID]                          the largest paths that held memory at the peak
    python3 explorer.py flame [ID] --width bytes --by line  another amount, and by the line that asked
    python3 explorer.py flame B --against A                 what a change did to it

perf/flame.py says what a flame holds. This says what to do about it.
"""
from __future__ import annotations

import ctypes
import difflib
import sys
from pathlib import Path

import cli
import flame as F
from cli import Refused

ORDER = ("peak", "end", "bytes", "count", "time", "busy", "copied")
BY = ("path", "line", "function")
MUCH = 0.5                              # of the Mac's memory: from here on others get little, and macOS begins to compress and swap
SMALL = 64                              # bytes for each object, from here down the overhead of keeping them apart is large


def chosen(f, ident=None) -> dict:
    """The width asked for; without one, the peak, or the first there is."""
    have = {w["id"]: w for w in f["widths"]}
    if ident and ident not in have:
        raise Refused(f"This answer has no {ident}. It has: {', '.join(i + ' (' + w['name'].lower() + ')' for i, w in have.items())}.")
    return have[ident] if ident else next((have[i] for i in ORDER if i in have), f["widths"][0])


def read(k, fold=(), hide=()) -> dict:
    """A saved answer's flame, with some calls charged to their callers and some functions left out (flame.reshaped)."""
    f = cli.flame_of(k)
    try:
        return F.reshaped(f, fold, hide) if fold or hide else f
    except KeyError as err:
        near = difflib.get_close_matches(err.args[0], dict.fromkeys(x[0] for x in f["frames"]), 3, 0.4)
        raise Refused(f"Nothing in this answer matches {err.args[0]}." + (f" Close to it: {', '.join(near)}." if near else "") + " Hide takes a function's whole name; fold takes library, system or part of a library's name.") from None


def answer(k, ident=None, by="path", find="", at=None, most=10, against=None, fold=(), hide=()) -> dict:
    """The largest rows of one width as data. `at`: seconds after the start, for memory held at that moment. `against`: an earlier saved answer."""
    f = read(k, fold, hide)
    if against:
        return changed(k, f, against, ident, most, fold, hide)
    w = chosen(f, ident)
    values, when, total = w["values"], None, w["total"]
    if at is not None:
        if not f["moments"]:
            raise Refused("This answer has no memory over time.")
        m = min(f["moments"], key=lambda m: abs(m["t"] - at))
        values, when, total, w = m["values"], m["t"], m["total"], {**w, "id": "moment", "name": f"Held {m['t']:.3g} s after the start", "unit": "B", "source": "sampled", "said": "The nearest moment that was kept."}
    rows = F.biggest(f, values, by, most, find)
    left = sum(v for _, v, _ in values) - sum(r["amount"] for r in rows)
    return {"id": k["id"], "width": w["id"], "name": w["name"], "unit": w["unit"], "source": w["source"], "total": total, "at": when, "said": " ".join(x for x in (w["said"], cli.record.untried_in(k["record"]["caveats"])) if x), **({"folded": list(fold)} if fold else {}), **({"hidden": {"functions": list(hide), "amount": m["hidden"] if when is not None else w["hidden"]}} if hide else {}), "by": by, "rows": rows,
            "not_shown": None if by == "function" or find else F.rounded(max(0.0, left)), "error_is": "the true amount is within it 19 times in 20",
            "widths": [{"id": x["id"], "name": x["name"], "unit": x["unit"], "total": x["total"]} for x in f["widths"]], "memory": k["record"].get("memory")}


def changed(k, f, before, ident, most=10, fold=(), hide=()) -> dict:
    """One width in two answers for the same work."""
    a, b = before["request"], k["request"]
    if before["id"] == k["id"]:
        raise Refused("These two are the same answer.")
    if any((a.get(n) or None) != (b.get(n) or None) for n in ("command", "file", "function")) or before["record"]["backend"] != k["record"]["backend"]:
        raise Refused("These two aren't the same program on the same hardware, so their paths can't be compared.")
    old = cli.flame_of(before)
    have = {x[0] for x in old["frames"]}                 # a function that only one of the two has is no mistake
    words = " ".join(f"{x[0]} {x[1]}".lower() for x in old["frames"] if x[3] in ("library", "system"))
    old = F.reshaped(old, [x for x in fold if x in ("library", "system") or x.lower() in words], [x for x in hide if x in have]) if fold or hide else old
    w = chosen(f, ident)
    chosen(old, w["id"])
    d = F.difference(old, f, w["id"])
    return {"a": before["id"], "b": k["id"], **{n: d[n] for n in ("id", "name", "unit", "source", "before", "after")}, "rows": F.moved(d, most), "difference": d,
            "notes": ["These are two separate runs. `sure` is false where the change is inside the sampling error."] + (["They ran in different folders, so they may not be the same program."] if a.get("folder") != b.get("folder") else [])}


# --- what to do about memory ---

def memory(k) -> dict | None:
    """The peak, the lines that hold most of it, and whether it is worth work. The command, the tools and the page all show this."""
    m = k["record"].get("memory")
    if not m or "peak" not in m:
        return None
    try:
        f = cli.flame_of(k)
    except Refused:
        return None
    peak, each = m["peak"], {}
    for ident in ("bytes", "count", "end"):
        if any(w["id"] == ident for w in f["widths"]):
            for r in F.biggest(f, F.width(f, ident)["values"], "line", 10 ** 6):
                each.setdefault((r["name"], r["file"], r["line"]), {})[ident] = r["amount"]
    rows = []
    for r in F.biggest(f, F.width(f, "peak")["values"], "line", 10 ** 6):
        if r["kind"] == "own" and r["file"] and len(rows) < 5:
            more = each.get((r["name"], r["file"], r["line"]), {})
            size = more["bytes"] / more["count"] if more.get("count") and more.get("bytes") else None
            rows.append({k_: r[k_] for k_ in ("name", "file", "line", "amount", "error")} | {"share": min(1.0, r["amount"] / max(1, peak["program"])), "size": size, "text": cli.source_line(k, r) or None,
                         "at_exit": more.get("end", 0.0), "allocated": more.get("bytes", 0.0)})
    parts = {p["name"]: p["bytes"] for p in peak["parts"]}
    free = sum(v for n, v in parts.items() if "own: " in n)
    share = peak["program"] / m["physical"]
    problem = share >= MUCH
    advice = []
    for r in rows:
        if r["share"] < 0.1:
            break
        at, small = f"{Path(r['file']).name}:{r['line']}", r["size"] and r["size"] <= SMALL
        said = f"Hold less at {at} ({r['name']})" + (f": it is many small objects, {r['size']:.0f} bytes each on average. One array of plain numbers or records would take less" if small else
                                                     ": build and use it in pieces, free it sooner, or use a smaller type")
        advice.append({"try": said, "file": r["file"], "line": r["line"], "at_most": round(r["amount"]), "error": r["error"]})
    if free > 0.25 * peak["program"]:
        advice.append({"try": "Much of the peak is freed or unused space that the allocator keeps. Allocate less in the moments before the peak, or free large blocks in the order they came", "file": None, "line": None, "at_most": round(free), "error": 0})
    return {"peak": peak["program"], "footprint": peak["footprint"], "at": peak["at"], "error": peak["error"], "physical": m["physical"], "source": "sampled", "problem": problem,
            "why": f"It holds {cli.part(share)} of this Mac's memory at its peak" + (", which leaves little for the rest: macOS then compresses and swaps, and everything slows down." if problem else ", so memory isn't what slows it down."),
            "lines": rows, "advice": advice, "allocated": m["allocated"], "allocations": m["allocations"], "end": m.get("end", {}).get("program"), "notes": m["notes"]}


def steps(k, tried=(), metric=None) -> list[dict]:
    """memory()'s lines in the shape of attempts.steps, for a goal that is about peak memory."""
    m = memory(k)
    if not m:
        return []
    cost, out = metric or {"value": m["peak"], "unit": "B"}, []
    for r in m["lines"]:
        s = min(1.0, r["amount"] / max(1, m["peak"]))
        most = {"saves": s, "cost": cost["value"] * (1 - s), "unit": "B", "times": None}
        out.append({"id": "memory", "name": r["name"], "share": s, "source": "sampled", "evidence": f"{F.amount(r['amount'], 'B')} held at the peak, give or take {F.amount(r['error'], 'B')}", "unit": None, "parts": [], "closer": [], "tried": [
                        {"n": a["n"], "note": a["note"], "verdict": a["verdict"]} for a in tried] if not out else [], "at_most": most,
                    "where": [{"file": r["file"], "line": r["line"], "text": r["text"], "share": s, "source": "sampled"}],
                    "advice": [{"try": a["try"], "why": "All it holds there, if nothing took its place: arithmetic, not a prediction.", "predicted": None, "about": None, "at_most": most} for a in m["advice"] if (a["file"], a["line"]) == (r["file"], r["line"])]})
    return out


# --- a program's own peak, without the profiler ---

def peak_of(pid) -> int | None:
    return counts_of(pid)[0]


def counts_of(pid) -> tuple:
    """(the most memory a child of ours held, the instructions it ran), from the kernel, once it has ended and before its end is collected. /usr/bin/time -l prints the same numbers. Its own children are not in them."""
    if sys.platform != "darwin":
        return None, None
    c, info, use = ctypes.CDLL(None), (ctypes.c_uint64 * 32)(), (ctypes.c_uint64 * 64)()
    if c.waitid(1, pid, info, 0x24) or c.proc_pid_rusage(pid, 4, use):          # P_PID, WEXITED | WNOWAIT; RUSAGE_INFO_V4
        return None, None
    return use[30] or None, use[31] or None                                     # ri_lifetime_max_phys_footprint, ri_instructions


# --- text ---

def lines_text(m, bold=lambda s: s) -> list[str]:
    """Memory in an answer, short."""
    amount = lambda v: F.amount(v, "B")  # noqa: E731
    out = [bold("Memory")] + cli.wrap(f"{amount(m['peak'])} at the peak, {m['at']:.2g} s after the start. {m['why']}", "  ")
    out += cli.columns([[f"{cli.text(Path(r['file']).name)}:{r['line']}", amount(r["amount"]), f"+-{amount(r['error'])}" if r["error"] else "", cli.part(r["share"]), r["text"] or r["name"]] for r in m["lines"][:4] if r["share"] >= 0.01], right=(1, 2, 3))
    return out + cli.wrap(f"It asked for {amount(m['allocated'])} in {m['allocations']:,} allocations over the run.", "  ")


def text(got, bold=lambda s: s) -> str:
    amount = lambda v: F.amount(v, got["unit"])  # noqa: E731
    if "rows" in got and "before" in got:
        out = [bold(f"{got['name']}: {amount(got['before'])} before, {amount(got['after'])} after ({'+' if got['after'] >= got['before'] else '-'}{amount(abs(got['after'] - got['before']))})"), ""]
        for r in got["rows"]:
            d = r["after"] - r["before"]
            out += [f"  {'+' if d > 0 else '-'}{amount(abs(d))}" + ("" if r["sure"] else "  (inside the sampling error)") + f"   from {amount(r['before'])} to {amount(r['after'])}", *path_text(r["path"])]
        return "\n".join(out + [""] + [f"Compared {got['a']} with {got['b']}, two separate runs."])
    out = [bold(f"{got['name']}: {amount(got['total'])} ({got['source']})"), *cli.wrap(got["said"], "  ")]
    if got.get("folded"):
        out += cli.wrap(f"Charged to whoever called it: {', '.join(got['folded'])}.", "  ")
    if got.get("hidden"):
        out += cli.wrap(f"Left out, and not in the total or the shares: {amount(got['hidden']['amount'])} on paths through {', '.join(got['hidden']['functions'])}.", "  ")
    out.append("")
    if got["by"] == "path":
        for r in got["rows"]:
            out += [f"  {cli.part(r['share']):>5}  {amount(r['amount'])}" + (f" +- {amount(r['error'])}" if r["error"] else ""), *path_text(r["path"])]
    else:
        out += cli.columns([[cli.part(r["share"]), amount(r["amount"]), f"+-{amount(r['error'])}" if r["error"] else "", cli.text(F.said({**r, "file": r["file"] or "", "line": r["line"] or 0}))] for r in got["rows"]], right=(0, 1, 2))
    if got["not_shown"]:
        out += ["", f"  {amount(got['not_shown'])} more is in smaller rows."]
    out += ["", "Other widths: " + ", ".join(f"{w['id']} ({w['name'].lower()}, {F.amount(w['total'], w['unit'])})" for w in got["widths"] if w["id"] != got["width"]) + "."]
    return "\n".join(out + [f"From the answer {got['id']}. Another view: {cli.pasteable(cli.PROG, False)} flame {got['id']} --width {got['widths'][0]['id']} --by line; add --json for the data."])


def path_text(path, most=8) -> list[str]:
    """A path from the inside out, without its middle when it is long."""
    p = [cli.text(x) for x in reversed(path)]
    p = p if len(p) <= most else [*p[:most - 2], f"... {len(p) - most + 1} more calls", p[-1]]
    return [f"         {'from ' if i else ''}{x}" for i, x in enumerate(p)]


# --- the command ---

def add(sub):
    p = sub.add_parser("flame", help="where memory and time went, by path of calls, from a saved answer. Runs nothing")
    p.add_argument("id", nargs="?", default="last")
    p.add_argument("--width", metavar="NAME", help="peak (memory held at the peak), end (still held at exit), bytes and count (allocated over the run), time, busy (processor time), or copied (from memory to memory)")
    p.add_argument("--by", choices=BY, default="path", help="path: whole ways down; line: your line that asked; function: all that happened under each")
    p.add_argument("--find", default="", metavar="TEXT", help="only paths with this in a function or file")
    p.add_argument("--fold", action="append", default=[], metavar="NAME", help="charge a library's part to whoever called it: library, system, or part of a library's name; repeatable")
    p.add_argument("--hide", action="append", default=[], metavar="FUNCTION", help="leave out every path through this function, and say how much that was; repeatable")
    p.add_argument("--at", type=float, metavar="SECONDS", help="memory held at this time after the start")
    p.add_argument("--against", metavar="ID", help="an earlier answer: what changed from it to this one")
    p.add_argument("-n", type=int, default=10, help="how many rows (10)")
    p.add_argument("--json", action="store_true")


def main(args, bold) -> int:
    import json
    k = cli.find(args.id)
    got = answer(k, args.width, args.by, args.find, args.at, max(1, args.n), cli.find(args.against) if args.against else None, args.fold, args.hide)
    got.pop("difference", None)
    print(json.dumps(got, indent=1) if args.json else text(got, bold))
    return 0
