"""Reads a .linuxlog, the text linux_record.sh writes on a Linux machine. The file is untrusted: nothing in it is run, opened or looked up.

The first line is `linuxlog 1`. Then one fact a line, a word and its value, and four parts: `watched` (what the threads were doing, sampled from /proc),
`counts` (perf stat's own CSV), `functions` and `lines` (perf report). `made_up yes` marks a file written by hand to test this reader. Lines it
doesn't know are passed over. The fields of perf's CSV are in tools/perf/Documentation/perf-stat.txt of the Linux source.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

MOST = 4_000_000                                    # bytes; the script writes some tens of thousands
ROWS = 400                                          # functions, lines and threads kept
WORDS = ("arch", "cores", "kernel", "program", "load", "paranoid", "no_perf", "exit", "wall", "user", "system", "minor_faults", "major_faults", "energy_state", "more_threads", "made_up")


class Damaged(ValueError):
    """It isn't a recording, or not enough of one. The text says what to do."""


@dataclass
class Log:
    name: str
    facts: dict = field(default_factory=dict)
    cpu: dict = field(default_factory=dict)             # cpuinfo's own words -> value
    moments: dict = field(default_factory=dict)         # "running", or the waits of a moment in which nothing ran -> weight
    threads: list = field(default_factory=list)         # {name, seen, running, ran, waited}: weights, and nanoseconds since the thread began
    counts: dict = field(default_factory=dict)          # event -> (value, the part of the run it was counted in)
    metrics: dict = field(default_factory=dict)         # top-down name without its prefix -> (part, counted)
    lost: list = field(default_factory=list)            # events perf couldn't count
    functions: list = field(default_factory=list)       # (share, thread's program, library, function)
    lines: list = field(default_factory=list)           # (share, file, line, function)
    sampled: str = ""                                   # the event the samples were taken with
    energy: list = field(default_factory=list)          # (zone, name, before, after, size) in microjoules
    limit: tuple | None = None                          # a container's: times held back, microseconds held back
    ended: bool = False

    def number(self, name):
        """A fact as a number that makes sense, or None."""
        return number(self.facts.get(name, ""))

    def count(self, *names):
        """The first of these events that was counted, whatever part of the system it was limited to."""
        return next((self.counts[n][0] for n in names if n in self.counts), None)


def number(text):
    try:
        v = float(text)
    except ValueError:
        return None
    return v if math.isfinite(v) and 0 <= v < 1e30 else None


def clean(text, most=200):
    """One name out of the file: printable, short and without folders of the machine it came from."""
    return "".join(c for c in str(text) if c.isprintable()).strip()[:most]


def base(text):
    return re.split(r"[/\\]", clean(text, 400))[-1][:120]


def load(path) -> Log:
    path = Path(path)
    if path.stat().st_size > MOST:
        raise Damaged(f"{path.name} is {path.stat().st_size / 1e6:.0f} MB. linux_record.sh writes far less, so this isn't one of its recordings.")
    rows = path.read_text(encoding="utf-8", errors="replace").replace("\r", "").split("\n")
    if rows[0].strip() != "linuxlog 1":
        raise Damaged(f"{path.name} isn't a Linux recording: it doesn't start with `linuxlog 1`. perf/backends/linux/linux_record.sh writes them. A file from another tool goes to --on trace.")
    log, part = Log(path.name), ""
    for t in rows[1:]:
        t = t.strip()
        word, _, rest = t.partition(" ")
        rest = rest.strip()
        if t in ("watched", "counts", "lines"):
            part = t
        elif word == "functions" and "|" not in t:
            part, log.sampled = word, clean(rest, 40)
        elif t == "end":
            log.ended = True
            break
        elif part == "counts":
            _count(log, t.split(","))
        elif part == "functions":
            f = t.split("|", 3)
            if len(f) == 4 and _percent(f[0]) is not None and len(log.functions) < ROWS:
                log.functions.append((_percent(f[0]), clean(f[1], 40), base(f[2]), _symbol(f[3])))
        elif part == "lines":
            f = t.split("|", 2)
            at = re.match(r"(.+):(\d{1,8})$", f[1].strip()) if len(f) == 3 else None
            if at and int(at[2]) and "?" not in at[1] and _percent(f[0]) is not None and len(log.lines) < ROWS:
                log.lines.append((_percent(f[0]), base(at[1]), int(at[2]), _symbol(f[2])))
        elif part == "watched" and word == "moment":
            w, _, what = rest.partition(" ")
            if number(w) and what:
                log.moments[clean(what, 400)] = log.moments.get(clean(what, 400), 0) + number(w)
        elif part == "watched" and word == "thread":
            f = rest.split(" ", 4)
            if len(f) == 5 and None not in map(number, f[:4]) and number(f[0]) and len(log.threads) < 64:
                seen, running, ran, waited = map(number, f[:4])
                log.threads.append({"name": clean(f[4], 40) or "?", "seen": seen, "running": min(seen, running), "ran": ran, "waited": waited})
        elif word == "cpu":
            k, _, v = rest.partition(" ")
            log.cpu.setdefault(k.replace("_", " "), clean(v, 100))
        elif word == "energy":
            f = rest.split(" ")
            if len(f) == 5 and None not in map(number, f[2:]):
                log.energy.append((clean(f[0], 40), clean(f[1], 40), *map(number, f[2:])))
        elif word == "container_limit":
            f = [number(x) for x in rest.split()]
            if len(f) == 4 and None not in f and f[2] >= f[0] and f[3] >= f[1]:
                log.limit = (f[2] - f[0], f[3] - f[1])
        elif word in WORDS and rest:
            log.facts.setdefault(word, clean(rest))
    return log


def _percent(text):
    v = number(text.strip().rstrip("%"))
    return round(v / 100, 6) if v is not None and v <= 100.5 else None


def _symbol(text):
    return clean(re.sub(r"^\s*\[.\]\s*", "", text), 160) or "?"


def _count(log, f):
    """value, unit, event, time counted, percentage of the run that was, and then a metric's value and its unit and name. A metric may stand on a row of its own."""
    if len(f) < 3:
        return
    whole = number(f[4]) if len(f) > 4 and f[4] else 100.0
    whole = min(1.0, (100.0 if whole is None else whole) / 100)
    event, value = clean(f[2], 60), number(f[0])
    if event:
        if value is None:
            log.lost.append(event)
        else:
            unit = {"msec": 1.0, "ns": 1e-6, "sec": 1e3, "s": 1e3}.get(f[1]) if event.split(":")[0] in ("task-clock", "duration_time") else None
            if unit is None and event.split(":")[0] == "duration_time":
                unit = 1e-6
            log.counts.setdefault(re.sub(r":[ukhGH]+$", "", event), (value * (unit or 1), whole))         # those two in milliseconds
    if len(f) >= 7:
        # the unit and the name, such as `%  tma_backend_bound`
        m = re.match(r"%\s+(?:tma_|topdown_)?([a-z0-9_]+)$", f[-1].strip().lower())
        v = number(f[-2])
        if m and v is not None and v <= 101:
            log.metrics.setdefault(m[1], (v / 100, whole))
