"""Any simulation with a VCD file, in the RTL views: a testbench's run has signals and failed checks, but nobody has said what its waits mean, so it gets no reasons.

`record` turns the file into a recording like those of build.simulate: the signals as they stood just before each rising edge of the clock, which is what the design saw at it.
What the testbench reported stands where a program's instructions do, each in its cycle. `described` is the description that lets the views read it."""
from __future__ import annotations

import array
import hashlib
import json
import os
import re
import shutil
import sys
import time
import types
from bisect import bisect_left
from pathlib import Path

from . import build, design, trace

PREFIX = "waves:"                       # a recording made here has its own id as its design, after this
MOST_SIGNALS, MOST_BITS, MOST_ENTRIES = 6000, 4096, 12_000_000
SAID, WHICH = "_reported", "_report"    # two signals of ours: something was reported in this cycle, and which


def header(f) -> tuple[list, str]:
    """([(code, path, bits)], timescale) from the top of an open file, which is left at the first change."""
    names, at, scale, held = [], [], "", ""
    for line in f:
        w = line.split()
        if not w:
            continue
        if held or w[0] == "$timescale":
            held += line
            if "$end" in w:
                scale, held = " ".join(held.split()[1:-1]).replace(" ", ""), ""
        elif w[0] == "$scope":
            at.append(w[2])
        elif w[0] == "$upscope":
            at.pop()
        elif w[0] == "$var" and w[1] not in ("real", "string", "event") and int(w[2]) <= MOST_BITS:
            tail = [x for x in w[5:-1] if not re.fullmatch(r"\[-?\d+(:-?\d+)?\]", x)]                  # the size, not an element of an array
            names.append((w[3], ".".join([*at, w[4] + "".join(tail)]), int(w[2])))
        elif w[0] == "$enddefinitions":
            break
    return names, scale


def record(vcd, into, clock=None, until=0) -> dict:
    """Read the file and write into/record.bin. `clock` is a list of paths to look for, best first; with none of them, a cycle is a moment in which something changed.
    `until` is the time of the last report: one after the last edge gets a cycle more, not a place in the one before.
    {names: [(path, bits)], cycles, edges: the time of each cycle, clock, whole}"""
    with open(vcd, errors="replace") as f:
        every, scale = header(f)
        paths = {p: c for c, p, _ in every}
        found = next((p for p in clock or () if p in paths), None)
        tick = paths[found] if found else None
        others = [(c, p, b) for c, p, b in every if c != tick]           # the clock can have several names
        names = others[:MOST_SIGNALS]
        ids: dict = {}
        for i, (c, _, _) in enumerate(names, 2):                        # 0 and 1 are ours
            ids.setdefault(c, []).append(i)
        out, entries, edges, waiting, last, now, level, whole = open(into / "record.bin", "wb"), array.array("I"), [], {}, {}, 0, "0", True

        def cycle(at):
            n = len(edges)
            edges.append(at)
            for c, v in waiting.items():
                old = last.get(c)
                if v == old:
                    continue
                last[c] = v
                for word in range(max(1, (max(v, old or 0).bit_length() + 31) // 32)):
                    x = v >> 32 * word & 0xFFFFFFFF
                    if old is None or x != old >> 32 * word & 0xFFFFFFFF:
                        for i in ids[c]:
                            entries.extend((n, i | word << 16, x))
            waiting.clear()
        moment: dict = {}                                               # what changed at `now`: seen by the edge after it, not by one at the same time
        rose = False

        def close():
            nonlocal rose
            if rose or not tick and moment:
                if tick:
                    cycle(now)
                    waiting.update(moment)
                else:
                    waiting.update(moment)
                    cycle(now)
            else:
                waiting.update(moment)
            moment.clear()
            rose = False
        total = 0
        with out:
            for line in f:
                k = line[0]
                if k == "#":
                    close()
                    now = int(line[1:])
                    if len(entries) > 3_000_000:
                        total += len(entries) // 3
                        put(out, entries)
                        entries = array.array("I")
                        if total > MOST_ENTRIES:
                            whole = False
                            break
                    continue
                if k in "bB":
                    v, _, c = line[1:].rstrip().partition(" ")
                elif k in "01xXzZ":
                    v, c = k, line[1:].rstrip()
                else:
                    continue
                if c == tick:
                    rose = rose or level == "0" and v == "1"
                    level = v
                elif c in ids:
                    moment[c] = int(v, 2) if v.isdigit() else int(re.sub("[^01]", "0", v), 2)
            close()
            if tick and whole and (waiting or edges and until > edges[-1]):                              # what the last edge left behind is seen in one more cycle
                cycle(max(now, until) + 1)
            put(out, entries)
    return {"names": [(p, b) for _, p, b in names], "left_out": len(others) - len(names), "cycles": len(edges), "edges": edges, "clock": found, "scale": scale, "whole": whole}


def put(out, entries):
    if sys.byteorder == "big":
        entries.byteswap()
    out.write(entries.tobytes())


def keep(vcd, file, title, reports, answer, clock=None, show=(), strip="") -> dict:
    """Make the recording and the note that goes with it, as explain.run does. `file` is the source to show beside it, usually the testbench.
    `reports` are [{level, time, file, line, text}], with the time in the VCD's own units. Each gets its `cycle`, and the page opens at the first whose level is error. `answer` is called
    after that, for one sentence. `show` are the signals to begin with, and `strip` a scope that no name needs, such as "fifo_tb.". Returns the note."""
    source, runs = Path(file).read_bytes(), build.home() / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    into = runs / f".waves.{os.getpid()}.{time.monotonic_ns()}"
    into.mkdir()
    try:
        got = record(vcd, into, clock, max((r["time"] for r in reports), default=0))
        short = lambda p: p[len(strip):] if strip and p.startswith(strip) else p              # noqa: E731
        sites = [{"name": SAID, "path": "what the testbench reported", "bits": 1}, {"name": WHICH, "path": "which report", "bits": 32},
                 *({"name": short(p), "path": p, "bits": b} for p, b in got["names"])]
        cycles = max(1, got["cycles"])
        by: dict = {}
        for r in reports:                                               # a check at an edge saw what stood just before it, and one between two edges what the next edge will see
            r["cycle"] = min(cycles - 1, bisect_left(got["edges"], r["time"]))
            by.setdefault(r["cycle"], []).append(r)
        rows, marks = [], []
        for n, (cycle, them) in enumerate(sorted(by.items())):
            them.sort(key=lambda r: r["level"] != "error")
            here = Path(them[0]["file"]).resolve() == Path(file).resolve()                  # the page shows one file, so only its lines can be marked
            rows.append({"pc": n, "level": them[0]["level"], "line": them[0]["line"] if here else None, "text": them[0]["text"] + (f" (and {len(them) - 1} more)" if len(them) > 1 else ""), "cycle": cycle})
            marks.append((cycle, n))
        merge(into / "record.bin", marks)
        have = {s["name"] for s in sites}
        digest = hashlib.sha256(source).hexdigest()
        ident = hashlib.sha256(json.dumps([str(file), digest, got["cycles"], rows]).encode() + (into / "record.bin").read_bytes()).hexdigest()[:16]
        note = {"id": ident, "design": PREFIX + ident, "target": PREFIX + ident, "title": title, "file": str(file), "name": Path(file).name, "digest": digest, "function": Path(file).stem, "inputs": {}, "asked": {},
                "generated": False, "threads": None, "rows": rows, "used": {}, "counted": [], "window": [0, min(20_000, cycles)], "wrong": None, "source": source.decode("utf-8", "replace"),
                "answer": None, "says": answer(), "cycles": cycles, "done": True, "seconds": 0, "sites": sites, "bits": {str(i): s["bits"] for i, s in enumerate(sites)},
                "show": [s for s in (short(p) for p in show) if s in have], "clock": got["clock"], "whole": got["whole"], "left_out": got["left_out"]}
        (into / "run.json").write_text(json.dumps(note))
        shutil.rmtree(runs / ident, ignore_errors=True)
        os.replace(into, runs / ident)
    finally:
        shutil.rmtree(into, ignore_errors=True)
    build.trim(runs, build.KEEP_RUNS)
    return note


def merge(file, marks):
    """Put our two signals into the recording, which is in order of cycles."""
    old, new, at = array.array("I"), array.array("I", (0, 0, 0, 0, 1, 0)), 0
    old.frombytes(file.read_bytes())
    if sys.byteorder == "big":
        old.byteswap()
    size = len(old) // 3
    changes = sorted([(c, (c, 0, 1, c, 1, n)) for c, n in marks] + [(c + 1, (c + 1, 0, 0)) for c, _ in marks if c + 1 not in {m for m, _ in marks}])
    for c, what in changes:
        end = trace.place(range(size), c - 1, lambda i: old[3 * i])
        new.extend(old[3 * at:3 * end])
        new.extend(what)
        at = end
    new.extend(old[3 * at:])
    if sys.byteorder == "big":
        new.byteswap()
    file.write_bytes(new.tobytes())


def described(name) -> design.Design:
    """The description of one such recording: a single unit that starts a `report` whenever the testbench said something."""
    file = build.home() / "runs" / Path(name[len(PREFIX):]).name / "run.json"
    if not file.exists():
        raise LookupError("That recording is gone; only the newest are kept. Run the testbench again.")
    note = json.loads(file.read_text())
    quiet = {"when": "1", "cause": "launch", "detail": "nothing was reported", "signals": []}
    module = types.SimpleNamespace(
        __file__=str(file), TITLE=note["title"], ABOUT="A testbench's run. Nothing says what its waits mean, so there are no reasons here: only its signals and what it reported.",
        SOURCE={"files": [], "licence": ""}, INDEX={}, SIGNALS={}, WINDOW={}, TARGETS={name: {"name": note["title"], "flags": []}}, ROW="report", LANGUAGE="verilog",
        ISSUE={"unit": "testbench", "kind": "testbench", "slot": "testbench", "alive": "1", "valid": SAID, "fires": SAID, "pc": WHICH, "tag": WHICH, "show": note["show"],
               "work": [{"when": "1", "cause": "compute", "detail": "a report"}], "waits": [quiet], "idle": [quiet]},
        STAGES=[{"name": "Report", "at": SAID, "tag": WHICH, "pc": WHICH, "end": True}])
    d = design.Design(name, module)
    d.sites = [{"name": s["name"], "path": s["path"], "window": False} for s in note["sites"]]
    d.ids = {s["name"]: i for i, s in enumerate(d.sites)}
    return d


def record_of(note) -> dict:
    """What the RTL page asks a program's record for (perf/FORMAT.md), with no causes: nothing here was explained."""
    return {"answer": note["says"], "target": {"name": note["title"]}, "causes": [], "lines": [], "unexplained": 0, "recording": note["id"]}
