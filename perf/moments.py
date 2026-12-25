"""Labels, slow moments and locks of a saved answer, for the command, the agent tools, `next` and the page.

    python3 explorer.py labels [ID]                     every label: how often, how long, what it waited for, how many were slow
    python3 explorer.py labels [ID] --label request     one label: its slow calls, why they were slow, and the slowest one by one
    python3 explorer.py locks [ID]                      every lock: who held it, who waited, chains of waiting, and opposite orders

perf/whole/moments.py and perf/whole/locks.py work these out while a program runs; perf/FORMAT.md says what the record holds. docs/PERF_LABELS.md says how to label a program.
"""
from __future__ import annotations

from pathlib import Path

import cli
import parts
import record
from cli import Refused

ENOUGH = {0.5: 1, 0.9: 20, 0.99: 100}       # fewer calls than this, and a quantile is one or two calls and says nothing about the rest
MUCH = 0.01                                 # of the run: less waiting for a lock than this isn't worth a suggestion
HOW = "docs/PERF_LABELS.md says how: one line in C, C++, Python, Rust or Swift. NVTX ranges, Apple's signposts, PyTorch's record_function and Tracy's zones are read as they are."


def spread(t) -> dict | None:
    """A tally as seconds: the middle, 90th, 99th and the worst. None for those that so few calls can't tell. Each is within 6.25% of the true one."""
    if not t or not t["count"]:
        return None
    out = {"count": t["count"], "total": t["total"] / 1e9, "mean": t["total"] / t["count"] / 1e9, "longest": t["max"] / 1e9}
    for q, name in ((0.5, "median"), (0.9, "p90"), (0.99, "p99")):
        lo, hi = parts.quantile(t, q)
        out[name] = min(t["max"], (lo + hi) / 2) / 1e9 if t["count"] >= ENOUGH[q] else None
    return out


def place(x) -> str:
    return f"{cli.text(Path(x['file']).name)}:{x['line']}" if x and x.get("file") and x.get("line") else ""


def others(group) -> bool:
    """Slow because other programs had the cores: no change to the program helps."""
    return group["reason"] == record.NO_CORE


def reason(g) -> str:
    """Why a group of calls was slow, in words."""
    said = g["reason"] + (f" at {place(g)}" if place(g) else "")
    if g.get("by"):
        b = g["by"]
        said += f". {b['lock']} was held by {b['thread'] or 'another thread'}" + (f", which took it at {place(b)}" if place(b) else "")
    return said + (f" ({g['detail']})" if g.get("detail") else "")


def one(l, most=3) -> dict:
    """A label in few words."""
    s = l["slow"]
    out = {"name": l["name"], "kind": l["kind"], "from": l["from"], "file": l["file"], "line": l["line"], "count": l["count"], "source": l["source"]}
    if l["kind"] == "value":
        return out | {"value": l.get("value")}
    out["seconds"] = spread(l["time"])
    if l["kind"] == "event":
        return out | {"seconds_are": "the gaps between two"}
    out["waits"] = [{k: w[k] for k in ("item", "cause", "seconds", "file", "line")} for w in l["waits"][:most]]
    out["slow"] = s and {"over": s["over"], "count": s["count"], "few": s["few"], "reasons": [{"count": g["count"], "said": reason(g)} for g in s["groups"][:most]]}
    return out


def answer(k, name=None, find="", most=12) -> dict:
    """The labels of a saved answer, or one of them in full."""
    rows = k["record"].get("labels") or []
    if not rows:
        return {"id": k["id"], "labels": [], "said": "This program has no labels that were seen. " + HOW}
    if name is None:
        got = [l for l in rows if find.lower() in l["name"].lower()]
        return {"id": k["id"], "labels": [one(l) for l in got[:most]], "more": max(0, len(got) - most), "said": "Ask for one label by its name to see its slow calls and why they were slow."}
    l = next((l for l in rows if l["name"] == name), None)
    if not l:
        raise Refused(f"This answer has no label {name}. It has: {', '.join(x['name'] for x in rows[:20])}{' and more' if len(rows) > 20 else ''}.")
    out, s = one(l, 8), l["slow"]
    if s:
        out["slow"] = {k_: s[k_] for k_ in ("over", "count", "looked_at", "few", "extra", "both")} | {
            "reasons": [{**{k_: g[k_] for k_ in ("count", "cause", "seconds", "part", "file", "line", "by", "source")}, "said": reason(g), "fixable": not others(g), "numbers": [c["number"] for c in g.get("calls", []) if c["number"] is not None][:12]} for g in s["groups"][:8]],
            "examples": s["examples"][:3], "ordinary": s.get("ordinary")}
        out["how"] = ("Slow means longer than `over`. In `reasons`, `seconds` is how much longer that part was than in ordinary calls, on average, and one call can have two reasons. "
                      + ("There are too few to say why: these are the facts, and no reason is claimed." if s["few"] else "`fixable` is false when other programs had the cores."))
    return {"id": k["id"], "label": out}


def lock(r, most=3) -> dict:
    """A lock in few words."""
    return {"name": r["name"], "kind": r["kind"], "waited": spread(r["waited"]), "held": spread(r["held"]), "busy": r["busy"], "taken_at": r["taken_at"][:most],
            "held_by": [{**h, "while": h["while"][:2], "threads": len(h["threads"])} for h in r["held_by"][:most]], "waiters": r["waiters"][:most], "handed_over": r["handed_over"], "holder_unseen": r["holder_unseen"],
            "source": r["source"], **({"woken_by": r["woken_by"][:most]} if r["woken_by"] else {})}


def locks(k, name=None, most=8) -> dict:
    got = k["record"].get("locks")
    if not got:
        return {"id": k["id"], "locks": [], "chains": [], "orders": [], "said": "No lock of the program's own was seen in this answer."}
    rows = got["rows"]
    if name is not None:
        rows = [r for r in rows if r["name"] == name]
        if not rows:
            raise Refused(f"This answer has no lock {name}. It has: {', '.join(x['name'] for x in got['rows'][:12])}.")
        return {"id": k["id"], "locks": [{**lock(r, 8), "over_time": r["over_time"]} for r in rows]}
    waited = [r for r in rows if r["waited"]]
    return {"id": k["id"], "locks": [lock(r) for r in (waited or rows)[:most]], "never_waited_for": len(rows) - len(waited) if waited else max(0, len(rows) - most), "chains": got["chains"][:3], "orders": got["orders"][:5], "system": got["system"],
            "said": "`held_by` is who had the lock while others waited, and `while` what it did then. `handed_over` is time in which the lock had been let go and the next thread wasn't running yet; `holder_unseen` is waiting "
                    "for which no holder is known. `orders` are locks taken in opposite orders: a possible deadlock, whether or not it happened."}


# --- what to do about it ---

def found(k) -> list[dict]:
    """What the labels and the locks say should be looked at, for `next`: [{kind, name, said, try, file, line, seconds, of, source}]. `seconds` is the most it can save, over all threads and
    not off the whole run: arithmetic, and no prediction."""
    rec, out = k["record"], []
    wall = max([s["end"] for s in rec["spans"]] or [0.0]) or (rec["metric"]["value"] if rec["metric"]["unit"] in ("s", "seconds") else 0.0)
    for o in (rec.get("locks") or {}).get("orders", []):
        first = o["steps"][0]
        out.append({"kind": "order", "name": " and ".join(o["locks"]), "said": "Taken in opposite orders: " + "; ".join(f"{s['holds']} and then {s['asks']} at {place(s) or 'a place without a line'}" for s in o["steps"]) + ". " + o["said"],
                    "try": "Take them in the same order everywhere, or both at once (std::scoped_lock, one lock for both).", "file": first["file"], "line": first["line"], "seconds": None, "of": None, "source": o["source"]})
    for l in rec.get("labels") or []:
        s = l["slow"]
        if not s or s["few"]:
            continue
        for g in s["groups"][:3]:
            all_ = g["count"] * g["seconds"] * s["count"] / max(1, s["looked_at"])
            if others(g) or g["count"] < 2 or all_ < 0.05 * s["extra"]:
                continue
            sp = spread(l["time"])
            at = g["by"] if g.get("by") and place(g["by"]) else g
            out.append({"kind": "slow", "name": l["name"], "said": f"{s['count']:,} of {l['count']:,} took over {cli.seconds(s['over'])}, where the usual is {cli.seconds(sp['median'])}. In {g['count']:,} of them: {reason(g)}.",
                        "try": remedy(g), "file": at["file"], "line": at["line"], "seconds": all_, "of": f"the time in {l['name']}", "source": g["source"]})
    for r in (rec.get("locks") or {}).get("rows", []):
        t = r["waited"]["total"] / 1e9 if r["waited"] else 0.0
        if r["kind"] in ("condition", "semaphore") or t < MUCH * wall or not wall:
            continue
        h = r["held_by"][0] if r["held_by"] else None
        did = h["while"][0] if h and h["while"] else None
        said = f"Threads waited {cli.seconds(t)} for it, {r['waited']['count']:,} times."
        if h:
            said += f" Mostly it was held from {place(h) or 'a place without a line'}" + (f", while that thread was busy with {did['name']}" + (f" at {place(did)}" if place(did) else "") if did else "") + "."
        out.append({"kind": "lock", "name": r["name"], "said": said, "try": release(r, did), "file": h and h["file"], "line": h and h["line"], "seconds": t, "of": "the time threads waited", "source": r["source"]})
    return sorted(out, key=lambda x: (x["kind"] != "order", -(x["seconds"] or 0)))[:6]


def remedy(g) -> str:
    if g.get("by"):
        return "Hold that lock for less time, or do this part without it."
    if g["cause"] == "storage":
        return "Move that work out of the call: to another thread, or once for many calls."
    if g["reason"] == "page faults":
        return "Take the memory before the call and use it again, so that the call doesn't touch new pages."
    if g["reason"].startswith("more work"):
        return "See what makes these calls do more: larger input, or work saved up from earlier ones. Spread it, or do it outside the call."
    if "slower core" in g["reason"]:
        return "Give the thread a higher quality of service (QOS_CLASS_USER_INTERACTIVE), so that macOS keeps it on a fast core."
    return "See what the slow calls wait for there, and whether it can be done before, after or beside them."


def release(r, did) -> str:
    if r["kind"] == "interpreter":
        return "Only one thread at a time runs Python code. Use processes, or do the long work in a library that lets go of the lock."
    if did and did["cause"] in ("storage", "network", "waiting", "system"):
        return "Do that outside the lock: take it only to copy or swap what is shared."
    if r["kind"] == "read-write lock":
        return "Make the writer's part shorter, or let readers use a copy while it writes."
    return "Do less while holding it, or split what it guards, so that threads don't all need the same one."


# --- text ---

def _t(s) -> str:
    return "-" if s is None else cli.seconds(s)


def text(got, bold=lambda s: s) -> str:
    if "label" in got:
        return one_text(got, bold)
    if not got["labels"]:
        return "\n".join(cli.wrap(got["said"]))
    rows = [["", "times", "in all", "usual", "90th", "99th", "worst", "slow", ""]]
    for l in got["labels"]:
        s = l.get("seconds") or {}
        slow = l.get("slow")
        about = f"values from {cli.num(l['value']['least'])} to {cli.num(l['value']['most'])}, {cli.num(l['value']['mean'])} on average" if l.get("value") else "gaps between two" if l["kind"] == "event" else place(l)
        rows.append([cli.text(l["name"]), f"{l['count']:,}", _t(s.get("total") if l["kind"] == "region" else None), _t(s.get("median")), _t(s.get("p90")), _t(s.get("p99")), _t(s.get("longest")), f"{slow['count']:,}" if slow else "-", cli.text(about)])
    out = [bold("Labels")] + cli.columns(rows, right=tuple(range(1, 8)))
    for l in got["labels"]:
        for r in (l.get("slow") or {}).get("reasons", [])[:2]:
            out += cli.wrap(f"{l['name']}: {r['count']:,} slow, {r['said']}", "  ", "    ")
        if (l.get("slow") or {}).get("few"):
            out += cli.wrap(f"{l['name']}: too few to say why the slow ones were slow.", "  ", "    ")
    out += [f"  and {got['more']} more: add -n."] if got["more"] else []
    return "\n".join(out + ["", f"From the answer {got['id']}. One label in full: {cli.PROG} labels {got['id']} --label NAME"])


def one_text(got, bold) -> str:
    l = got["label"]
    s, slow = l.get("seconds") or {}, l.get("slow")
    out = [bold(f"{l['name']}: {l['count']:,} times" + (f", {_t(s['total'])} in all" if s and l["kind"] == "region" else "")) + (f"  {place(l)}" if place(l) else "")]
    if s:
        out += cli.wrap(f"Usual {_t(s['median'])}, 90th {_t(s['p90'])}, 99th {_t(s['p99'])}, worst {_t(s['longest'])} ({l['source']})." + ("" if s["p99"] is not None else " A dash: too few calls to tell."), "  ")
    if l.get("waits"):
        out += ["", bold("What it waited for")] + cli.columns([[cli.seconds(w["seconds"]), cli.text(w["item"]), place(w)] for w in l["waits"]], right=(0,))
    if slow:
        out += ["", bold(f"Slow: {slow['count']:,} took over {_t(slow['over'])}")]
        if slow["few"]:
            out += cli.wrap("Too few to say why. These are the facts, without a reason.", "  ")
        for g in slow["reasons"]:
            out += cli.wrap(f"{g['count']:,}: {g['said']}. It took {_t(g['seconds'])} more than usual ({g['source']})." + (f" Numbers {', '.join(map(str, sorted(g['numbers'])))}." if g["numbers"] else "") + ("" if g["fixable"] else " No change to the program saves this."), "  - ")
        if slow["both"]:
            out += cli.wrap(f"{slow['both']:,} of them had more than one reason, so these add up to more than the slow calls.", "  ")
        for e in slow["examples"]:
            out += cli.wrap(f"The {'slowest' if e is slow['examples'][0] else 'next'}" + (f", number {e['number']:,}" if e["number"] is not None else "") + f": {_t(e['end'] - e['start'])}, {_t(e['start'])} after the start"
                            + (f", on {e['unit']}" if e["unit"] else "") + ". " + ", ".join(f"{p['name']} {_t(p['seconds'])}" for p in e["parts"][:4]) + ".", "  ", "    ")
    return "\n".join(out + ["", f"From the answer {got['id']}. Add --json for the data."])


def locks_text(got, bold=lambda s: s) -> str:
    if not got["locks"] and not got.get("orders"):
        return "\n".join(cli.wrap(got.get("said") or "No lock was seen."))
    rows = [["", "waits", "waited", "longest", "held", "longest", "busy", ""]]
    for r in got["locks"]:
        w, h = r["waited"] or {}, r["held"] or {}
        rows.append([cli.text(r["name"]), f"{w.get('count', 0):,}", _t(w.get("total")), _t(w.get("longest")), _t(h.get("total")), _t(h.get("longest")), cli.part(r["busy"]) if r["busy"] is not None else "-", r["kind"]])
    out = [bold("Locks")] + cli.columns(rows, right=tuple(range(1, 7)))
    for r in got["locks"]:
        for h in r["held_by"][:2]:
            did = ", ".join(f"{w['name']}{' at ' + place(w) if place(w) else ''} {_t(w['seconds'])}" for w in h["while"])
            out += cli.wrap(f"{r['name']}: others waited {_t(h['seconds'])} while it was held from {place(h) or 'a place without a line'} by {h['threads']} thread{'' if h['threads'] == 1 else 's'}" + (f" ({did})" if did else "") + ".", "  ", "    ")
        if r["holder_unseen"] > 0.05 * (r["waited"] or {"total": 0})["total"] and r["holder_unseen"] > 0 and r["kind"] not in ("condition", "semaphore"):
            out += cli.wrap(f"{r['name']}: for {_t(r['holder_unseen'])} of the waiting it isn't known who held it.", "  ", "    ")
    out += [f"  {got['never_waited_for']} more never made a thread wait."] if got.get("never_waited_for") else []
    if got.get("chains"):
        out += ["", bold("Chains of waiting")]
        for c in got["chains"]:
            said = [f"{s['thread'] or 'a thread'} waits for {s['lock']} at {place(s) or 'a place without a line'}" if s["lock"] else f"{s['thread'] or 'a thread'}, which does: {s.get('does') or 'its own work'}" + (f" at {place(s)}" if place(s) else "") for s in c["steps"]]
            out += cli.wrap(f"{c['count']:,} times, {_t(c['seconds'])}: " + "; held by ".join(said) + ".", "  - ")
    if got.get("orders"):
        out += ["", bold("Taken in opposite orders: a possible deadlock")]
        for o in got["orders"]:
            for s in o["steps"]:
                out += cli.wrap(f"{s['thread'] or 'A thread'} held {s['holds']} (from {place(s['held_since']) or 'a place without a line'}) and asked for {s['asks']} at {place(s) or 'a place without a line'}.", "  - ")
            out += cli.wrap(o["said"], "    ")
    return "\n".join(out + ["", f"From the answer {got['id']}. Add --json for the data."])


def short_text(k, bold=lambda s: s) -> list[str]:
    """Labels and locks in the middle of an answer: only what says something."""
    rec, out = k["record"], []
    if rec.get("labels"):
        out += ["", *text({**answer(k, most=6), "id": k["id"] or "last"}, bold).splitlines()]
    got = rec.get("locks")
    if got and (got["orders"] or any(r["waited"] for r in got["rows"])):
        out += ["", *locks_text({**locks(k, most=4), "id": k["id"] or "last"}, bold).splitlines()[:-2], "", f"  More: {cli.PROG} locks {k['id'] or 'last'}"]
    return out


def found_text(rows, bold=lambda s: s) -> list[str]:
    if not rows:
        return []
    out = [bold("Slow moments and locks"), "  These overlap with the list above, and aren't added to it."]
    for r in rows:
        most = f" At most {_t(r['seconds'])} of {r['of']} (arithmetic, not a prediction)." if r["seconds"] else ""
        out += cli.wrap(f"{r['name']}: {r['said']} Try: {r['try']}{most}", "  - ")
    return out


# --- the command ---

def add(sub):
    p = sub.add_parser("labels", help="your labels: how long each took, and why some were slow, from a saved answer. Runs nothing")
    p.add_argument("id", nargs="?", default="last")
    p.add_argument("--label", metavar="NAME", help="one label in full, with its slow calls")
    p.add_argument("--find", default="", metavar="TEXT", help="only labels with this in the name")
    p.add_argument("-n", type=int, default=12, help="how many (12)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("locks", help="who held each lock, who waited, and locks taken in opposite orders, from a saved answer. Runs nothing")
    p.add_argument("id", nargs="?", default="last")
    p.add_argument("--lock", metavar="NAME", help="one lock in full")
    p.add_argument("-n", type=int, default=8, help="how many (8)")
    p.add_argument("--json", action="store_true")


def main(args, bold) -> int:
    import json
    k = cli.find(args.id)
    got = answer(k, args.label, args.find, max(1, args.n)) if args.verb == "labels" else locks(k, args.lock, max(1, args.n))
    print(json.dumps(got, indent=1) if args.json else (text if args.verb == "labels" else locks_text)(got, bold))
    return 0
