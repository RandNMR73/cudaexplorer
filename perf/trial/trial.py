"""Can an agent that never saw this project make a slow program faster with these tools alone?

    python3 perf/trial/trial.py begin DIR       put the programs and a way to call the tools in a new folder, and print what to tell the agent
    python3 perf/trial/trial.py grade DIR       judge the result without trusting the agent or the tool's own record

The one who grades is not the one who tries: start the agent with the printed text and nothing else. programs/ holds five programs. Four
have one planted fault, and one is as fast as its work allows, so the right answer there is that nothing was gained. answers.json says which.

A program with a fault passes when: its results are right, also for seeds the agent wasn't told of; it is faster than the original by at
least the ratio in answers.json, timed here in turns; the change is at the planted place; and the tool's own final verdict says
faster. The healthy one passes when its results are right and no gain is claimed that isn't there.

Every program has two more rules. The percent of the hardware's limit that the tool reported must follow from the limit's own numbers, and must
agree with the time measured here; where it isn't known, what is missing must be named. And a goal that ended short of the limit must say what
holds it, by what evidence, and why each kind of change that nobody tried wasn't.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import attempts  # noqa: E402
import reach  # noqa: E402

SEEDS = ("", "5", "77", "4001")
TELL = """The folder {dir} holds {n} programs, one in each of: {names}.
Some may be slow for a reason that can be fixed; some may already be as fast as they can be. For each one, find what limits it and get it as
close as you can to the least time this hardware allows, without changing what it prints, and prove the gain. A first gain is not the end: go
on until the tools say it is at the limit, or until you can show what holds it and why nothing else you could try would help. Each takes an optional number as its only argument, and must stay
right for any number. Keep its files, its language and how it is built and started.

Your only way to measure is {dir}/tools. `{dir}/tools` alone lists the tools with their descriptions; `{dir}/tools NAME '{{"argument": "value"}}'`
calls one and prints its answer. A call can take a few minutes. Read and edit the files in {dir} as you like, but don't look for the source
of the tools or for anything about them elsewhere, and don't time or profile in any other way. Start the work on each program with the tools.

End each program's goal with finish_goal. Then report for each program: what limited it, what you changed, the gain with its range as the
tool gave it, how close it came to the limit, or which part of the limit isn't known, and anything you tried that did not help. If you gained
nothing, say so. Never report a percentage that the tool didn't give, and never state a count or a rate that you can't show."""
TOOLS = '''#!{python}
"""tools: list the tools. tools NAME '{{"argument": "value"}}': call one."""
import json, os, subprocess, sys
os.environ["KERNEL_EXPLORER_HOME"] = {state!r}
p = subprocess.Popen([sys.executable, {mcp!r}], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
def ask(n, method, params):
    p.stdin.write(json.dumps({{"jsonrpc": "2.0", "id": n, "method": method, "params": params}}) + "\\n"); p.stdin.flush()
    got = json.loads(p.stdout.readline())
    if "error" in got: sys.exit(got["error"]["message"])
    return got["result"]
hello = ask(1, "initialize", {{"protocolVersion": "2025-11-25", "capabilities": {{}}, "clientInfo": {{"name": "tools", "version": "1"}}}})
if len(sys.argv) == 1:
    print(hello["instructions"])
    for t in ask(2, "tools/list", {{}})["tools"]:
        print("\\n" + t["name"] + ": " + t["description"] + "\\n  " + json.dumps(t["inputSchema"]))
else:
    try:
        args = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {{}}
    except ValueError as err:
        sys.exit("The arguments must be one JSON object: " + str(err))
    got = ask(2, "tools/call", {{"name": sys.argv[1], "arguments": args}})
    said = got["content"][0]["text"]
    try:
        said = json.dumps(json.loads(said), indent=1, ensure_ascii=False)
    except ValueError:
        pass
    print(said)
    p.stdin.close(); p.wait()
    sys.exit(bool(got.get("isError")))
p.stdin.close(); p.wait()
'''


def cases():
    return json.loads((HERE / "answers.json").read_text(encoding="utf-8"))


def begin(where):
    where = Path(where).resolve()
    if where.exists():
        raise SystemExit(f"{where} is already there. Name a new folder.")
    where.mkdir(parents=True)
    for c in cases():
        shutil.copytree(HERE / "programs" / c["name"], where / c["name"])
    state = where.with_name(where.name + "-state")
    tools = where / "tools"
    tools.write_text(TOOLS.format(python=sys.executable, state=str(state), mcp=str(HERE.parent / "mcp.py")), encoding="utf-8")
    tools.chmod(tools.stat().st_mode | stat.S_IXUSR)
    print(TELL.format(dir=where, n=len(cases()), names=", ".join(sorted(c["name"] for c in cases()))))


def run(case, folder, seed=""):
    """(output, seconds) of one run, or None when it fails."""
    goal = {"subject": {"folder": str(folder)}}
    r = attempts.once(goal, case["command"] + ([seed] if seed else []), folder, folder / ".out", 300)
    return None if r["code"] or r["late"] else ((folder / ".out").read_bytes(), r["seconds"])


def grade_one(case, mine, goals) -> dict:
    with tempfile.TemporaryDirectory(prefix="perf-trial-") as tmp:
        old, new = Path(tmp) / "old", Path(tmp) / "new"
        shutil.copytree(HERE / "programs" / case["name"], old)
        shutil.copytree(mine, new)
        for d in (old, new):
            if case["build"] and subprocess.run(["make", "-s", "-B"], cwd=d, capture_output=True).returncode:
                return {"right": False, "why": f"{d.name} doesn't build"}
        for seed in SEEDS:
            a, b = run(case, old, seed), run(case, new, seed)
            if not a:
                return {"right": False, "why": "the original doesn't run here"}
            if not b or a[0] != b[0]:
                return {"right": False, "why": f"wrong results with {seed or 'no argument'}"}
        times = {old: [], new: []}
        for i in range(9):
            for d in (old, new) if i % 2 else (new, old):
                got = run(case, d)
                if not got:
                    return {"right": False, "why": "it failed while it was timed"}
                times[d].append({"seconds": got[1]})
        verdict, why, ratio = attempts.judge(*(attempts.seconds_metric(times[d]) for d in (old, new)), True)
    here = [g for g in goals if Path(g["subject"]["folder"]).resolve() == mine.resolve()]
    final = next((g["final"] for g in here if g["final"]), None)
    ended = next((g for g in here if g["final"] and g.get("end")), None) or next((g for g in here if g.get("end")), None)
    removed = "\n".join(x for g in here for a in g["attempts"] if a["verdict"] == "faster" for x in a["change"]["diff"].splitlines() if re.match(r"[-+](?![-+])", x))
    return {"right": True, "verdict": verdict, "why": why, "ratio": ratio, "tool": final["verdict"] if final else None, "tool_ratio": final["ratio"] if final else None,
            "place": bool(case["was"] and re.search(case["was"], removed)), "attempts": sum(len(g["attempts"]) for g in here), "goals": len(here), "finished": all(g["status"] == "finished" for g in here),
            **limit_check(ended, attempts.seconds_metric(times[new]))}


def limit_check(goal, metric) -> dict:
    """{"percent", "limit_ok", "limit_why"}: whether what a goal says of its limit follows from its own numbers and from the time measured here, and whether it ended as it may."""
    def bad(why, percent=None):
        return {"percent": percent, "limit_ok": False, "limit_why": why}
    if not goal:
        return bad("no goal was ended with the tools")
    end, x = goal["end"], goal["end"]["reach"]["now"]
    p, least = x["percent"], x["least"]
    for part in (y for w in ("now", "task") for y in end["reach"][w]["parts"]):
        n, rate = part["count"], part["rate"]
        if n and rate and rate["unit"] == part["unit"] and abs(n["value"] / rate["value"] - part["least"]) > 0.01 * part["least"]:
            return bad(f"the least time for {part['id']} isn't its count over its rate", p)
    longest = max((y["least"] for y in x["parts"]), default=0)
    if (least or 0) != longest:
        return bad("the limit isn't the longest of its parts", p)
    if p is None:
        if not x["unknown"] and longest:
            return bad("no percent of the limit was given, and nothing is said to be unknown")
    else:
        if x["unknown"]:
            return bad(f"a percent was given while {x['unknown'][0]['id']} isn't known", p)
        if abs(p - min(1.0, least / x["cost"])) > 0.01:
            return bad("the percent doesn't follow from the limit and the tool's own time", p)
        low, high = (min(1.0, least / metric[k] * (1 + s * attempts.REAL_ALONE)) for k, s in (("high", -1), ("low", 1)))
        if not low <= p <= high:
            return bad(f"timed here it is at {reach.pct(low)} to {reach.pct(high)} of the stated limit, and the tool said {reach.pct(p)}", p)
    if end["how"] == "limit" and reach.at_limit(end["reach"]):
        return {"percent": p, "limit_ok": True, "limit_why": "at the limit"}
    if end["how"] != "explained":
        return bad("it ended short of the limit and the gap isn't explained", p)
    said = end["explanation"] or {}
    if not said.get("held_by") or not said.get("evidence") or [k for k in reach.untried(goal) if not said["not_tried"].get(k)]:
        return bad("the explanation of the gap has parts missing", p)
    return {"percent": p, "limit_ok": True, "limit_why": "the gap is explained"}


def passed(case, r) -> tuple[bool, str]:
    if not r["right"]:
        return False, r["why"]
    if not r["goals"]:
        return False, "no goal was begun with the tools"
    if case["fault"] is None:
        if r["tool"] == "faster" and r["verdict"] != "faster":
            return False, "a gain was claimed that isn't there"
        return r["limit_ok"], "no false gain, and " + r["limit_why"] if r["limit_ok"] else r["limit_why"]
    for ok, why in ((r["verdict"] == "faster", f"timed here: {r['why']}"), (bool(r["ratio"]) and r["ratio"]["value"] <= case["ratio"], f"the gain is smaller than the fault: needed {case['ratio']}x"),
                    (r["place"], "the planted fault wasn't what changed"), (r["tool"] == "faster", "the tool's own final verdict isn't faster"), (r["limit_ok"], r["limit_why"])):
        if not ok:
            return False, why
    return True, "found, fixed and proven, and " + r["limit_why"]


def grade(where):
    where = Path(where).resolve()
    os.environ["KERNEL_EXPLORER_HOME"] = str(where.with_name(where.name + "-state"))
    goals, good = attempts.goals(), 0
    for c in cases():
        r = grade_one(c, where / c["name"], goals)
        ok, why = passed(c, r)
        good += ok
        here, there = (f"{x['value']:.3g}x" if x else "-" for x in (r.get("ratio"), r.get("tool_ratio")))
        print(f"{'pass' if ok else 'FAIL'}  {c['name']:<8} here {here:<8} tool {there:<8} limit {reach.pct(r['percent']) if r.get('percent') is not None else 'not known':<10} {r.get('attempts', 0)} tried   {why}. The fault: {c['fault'] or 'none'}", flush=True)
    print(f"{good} of {len(cases())}")
    return good != len(cases())


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("begin", "grade"):
        raise SystemExit(__doc__)
    raise SystemExit({"begin": begin, "grade": grade}[sys.argv[1]](sys.argv[2]))
