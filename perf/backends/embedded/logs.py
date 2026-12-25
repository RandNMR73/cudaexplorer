"""Reads a .boardlog, the text that embedded/record/pi_record.sh and cycles.h write.

The first line is `boardlog 1`. Then one fact a line: a word and its value. A microcontroller adds
    run flash|ram cold|warm CYCLES,  cache WHERE HITS ACCESSES,  pc ADDRESS SAMPLES,  too_long WHERE
    energy JOULES SECONDS WHAT IT COVERS        from a meter on the board's supply
and a Pi adds `stat` followed by perf's own CSV, once for each group of counters, and `report` followed by lines of
`PERCENT|SYMBOL|FILE:LINE`. A line `made_up yes` marks a file written by hand to test this reader. Unknown lines are ignored,
because a serial port brings a program's other output too.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WORDS = ("kind", "board", "model", "part", "command", "kernel", "clock", "file", "function", "timer", "made_up", "n")


def engine():
    """embedded/emcore.py: the boards, the tools, and the names of the compiler's routines."""
    if "emcore" not in sys.modules:
        spec = importlib.util.spec_from_file_location("emcore", ROOT / "embedded/emcore.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["emcore"] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            del sys.modules["emcore"]
            raise
    return sys.modules["emcore"]


def boards():
    return engine().boards()


@dataclass
class Log:
    path: Path
    facts: dict = field(default_factory=dict)
    runs: dict = field(default_factory=dict)            # ("flash", "warm") -> [cycles]
    cache: dict = field(default_factory=dict)           # "flash" -> (hits, accesses)
    pcs: dict = field(default_factory=dict)             # address -> samples
    groups: list = field(default_factory=list)          # one {event: count} for each run of perf stat
    lost: list = field(default_factory=list)            # events perf couldn't count
    report: list = field(default_factory=list)          # (share, symbol, file, line)
    caches: dict = field(default_factory=dict)
    throttled: list = field(default_factory=list)
    energy: tuple = None                                # (joules, seconds, what it covers), from a meter on the board's supply
    too_long: bool = False
    ended: bool = False


def load(path) -> Log:
    path = Path(path)
    lines = path.read_text(encoding="utf-8", errors="replace").replace("\r", "").splitlines()
    begin = next((i for i, t in enumerate(lines) if t.strip() == "boardlog 1"), None)
    if begin is None:
        raise ValueError(f"{path.name} isn't a recording: it has no line `boardlog 1`.")
    log, part = Log(path), None
    for t in lines[begin + 1:]:
        t = t.strip()
        word, _, rest = t.partition(" ")
        rest = rest.strip()
        if t in ("stat", "report"):
            part = t
            if t == "stat":
                log.groups.append({})
        elif t == "end":
            log.ended = True
            break
        elif part == "stat" and t.count(",") >= 3:
            _count(log, t.split(","))
        elif part == "report" and t.count("|") >= 2:
            _sampled(log, t)
        elif word in WORDS and rest:
            log.facts.setdefault(word, rest)
        elif word == "run" and re.fullmatch(r"(flash|ram) (cold|warm) \d+", rest):
            where, how, cycles = rest.split()
            log.runs.setdefault((where, how), []).append(int(cycles))
        elif word == "cache" and re.fullmatch(r"(flash|ram) \d+ \d+", rest):
            where, hits, asked = rest.split()
            log.cache[where] = (int(hits), int(asked))
        elif word == "cache" and re.fullmatch(r"L\d \w+ \d+K", rest):
            level, kind, size = rest.split()
            log.caches[level + {"Data": "d", "Instruction": "i"}.get(kind, "")] = int(size[:-1]) * 1024
        elif word == "pc" and re.fullmatch(r"0x[0-9a-fA-F]+ \d+", rest):
            at, times = rest.split()
            log.pcs[int(at, 16)] = log.pcs.get(int(at, 16), 0) + int(times)
        elif word == "energy" and (m := re.fullmatch(r"([\d.]+) ([\d.]+) (\S.*)", rest)) and log.energy is None:
            log.energy = (float(m[1]), float(m[2]), m[3])
        elif word == "too_long":
            log.too_long = True
        elif word == "throttled" and re.match(r"0x[0-9a-fA-F]+", rest):
            log.throttled.append(int(rest.split()[0], 16))
    if log.facts.get("board") not in boards():
        raise ValueError(f"{path.name} names no board this tool knows ({log.facts.get('board')}). It knows {', '.join(boards())}.")
    if log.facts.get("kind") not in ("pi", "mcu"):
        raise ValueError(f"{path.name} doesn't say what kind it is: `kind pi` or `kind mcu`.")
    return log


def _count(log, x):
    """A row of `perf stat -x,`: value, unit, event, time it was counted, and the percentage of the run that was."""
    event = x[2].replace(":u", "").strip()
    try:
        value = float(x[0])
        whole = float(x[4]) if len(x) > 4 and x[4] else 100.0
    except ValueError:                      # <not supported> or <not counted>
        log.lost.append(event)
        return
    if whole < 99:                          # an estimate from part of the run
        log.lost.append(event)
        return
    log.groups[-1][event] = value


def _sampled(log, t):
    share, symbol, place = (x.strip() for x in t.split("|", 2))
    m = re.match(r"([\d.]+)%", share)
    if not m:
        return
    where = re.match(r"(.+):(\d+)$", place)
    file, line = (where[1], int(where[2])) if where and where[1] not in ("??", "") and int(where[2]) else (None, None)
    log.report.append((float(m[1]) / 100, re.sub(r"^\[.\]\s*", "", symbol), file, line))
