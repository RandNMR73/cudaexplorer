"""Reads what tt-metal and TT-NN write when they profile. Formats are those of tt-metal v0.84.0, with older logs read by column name.

- `profile_log_device.csv`: the device profiler's zones, zone totals and performance counters, per core and RISC-V core
- `ops_perf_results*.csv`: one row an operation (TT-NN, through Tracy)
- `noc_trace_dev*_ID*.json`: NoC transactions, one file a program
- `db.sqlite`: the TT-NN report, for the Python line that called each operation

Nothing here decides what was slow; explain.py does.
"""
from __future__ import annotations

import csv
import json
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

RISCS = ("BRISC", "NCRISC", "TRISC_0", "TRISC_1", "TRISC_2", "ERISC")
COUNTER = "9090"            # the marker id tt-metal gives a performance counter reading (profiler_common.h)
WAITS = {"CB-COMPUTE-WAIT-FRONT": "front", "CB-COMPUTE-RESERVE-BACK": "back",       # totals, with TT_METAL_PROFILER_SUM=1
         "SYNC-CB-WAIT": "front", "SYNC-CB-RESERVE": "back", "SYNC-SEM-WAIT": "sem"}    # zones, with the streaming profiler
FAR = 10_000_000            # cores of one program start within microseconds, so a start this many cycles away is another clock


class BadLog(ValueError):
    """The file isn't what its name says, or holds nothing to explain."""


@dataclass
class Zone:
    risc: str
    name: str
    start: int
    end: int
    file: str = ""
    line: int = 0


@dataclass
class Core:
    fw: dict = field(default_factory=dict)          # RISC -> (start, end)
    kernel: dict = field(default_factory=dict)      # RISC -> (start, end), the first start and the last end
    zones: list = field(default_factory=list)       # the program's own zones
    waits: dict = field(default_factory=lambda: defaultdict(int))       # (RISC, front | back | sem) -> cycles
    counters: dict = field(default_factory=dict)    # name -> (value, cycles counted over)

    @property
    def start(self):
        return min(s for s, _ in (self.fw or self.kernel).values())

    @property
    def end(self):
        return max(e for _, e in (self.fw or self.kernel).values())

    def shift(self, by):
        self.fw = {k: (s + by, e + by) for k, (s, e) in self.fw.items()}
        self.kernel = {k: (s + by, e + by) for k, (s, e) in self.kernel.items()}
        for z in self.zones:
            z.start += by
            z.end += by


@dataclass
class Run:
    """One program on one chip."""
    chip: int
    id: int
    trace: tuple
    cores: dict = field(default_factory=dict)       # (x, y) -> Core
    op: str = ""
    row: dict = field(default_factory=dict)         # its row of the operations report
    noc: list = field(default_factory=list)         # its NoC events
    traced: object = None                           # the Run those events come from, when that was another pass
    calls: list = field(default_factory=list)       # [(file, line)], the Python that called it

    @property
    def start(self):
        return min(c.start for c in self.cores.values())

    @property
    def end(self):
        """When the program was done. BRISC reads the counters inside its firmware zone after the kernels, which no ordinary run does."""
        if any(c.counters for c in self.cores.values()):
            return max(e for c in self.cores.values() for _, e in c.kernel.values())
        return self.free

    @property
    def free(self):
        """When the cores could take the next program."""
        return max(c.end for c in self.cores.values())

    @property
    def kind(self):
        """What makes two programs the same work: the operation and its inputs when they are known, and the cores."""
        r = self.row
        inputs = tuple(sorted((k, v) for k, v in r.items() if k.startswith("INPUT_") and v)) + (r.get("ATTRIBUTES", ""),)
        return self.op if not self.op.startswith("program ") else "", inputs, frozenset(self.cores)


@dataclass
class Log:
    path: Path
    arch: str
    clock: float                                    # Hz
    grid: int | None                                # compute cores the chip offers
    runs: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    has: set = field(default_factory=set)           # front, back, sem, counters, noc, ops, calls


def number(text, default=None):
    try:
        return float(str(text).replace(",", ""))
    except ValueError:
        return default


def device_log(path) -> Log:
    """The device profiler's log. Unmatched starts and ends are left out and counted in `notes`."""
    path = Path(path)
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        head = f.readline()
        got = dict(re.findall(r"([A-Za-z][A-Za-z_ \[\]]*?)\s*:\s*([\w.]+)", head))
        if "ARCH" not in got or "CHIP_FREQ[MHz]" not in got:
            raise BadLog(f"{path.name} doesn't start with ARCH and CHIP_FREQ, so it isn't a tt-metal device log.")
        clock = number(got["CHIP_FREQ[MHz]"], 0) * 1e6
        if clock <= 0:
            raise BadLog(f"{path.name} gives no clock frequency.")
        rows = csv.reader(f, skipinitialspace=True)
        names = [n.strip().lower() for n in next(rows, [])]
        at = {n: i for i, n in enumerate(names)}

        def col(*options):
            for o in options:
                if o in at:
                    return at[o]
            raise BadLog(f"{path.name} has no column called {options[0]}.")
        chip, x, y, risc, marker, time = (col(n) for n in ("pcie slot", "core_x", "core_y", "risc processor type", "timer_id", "time[cycles since reset]"))
        data, run_id, zone, kind = col("data", "stat value"), col("run host id", "run id"), col("zone name"), col("type", "zone phase")
        line, file, meta = at.get("source line"), at.get("source file"), at.get("meta data")
        tid, tcount = at.get("trace id"), at.get("trace id counter", at.get("trace id count"))
        need = max(chip, x, y, risc, marker, time, data, run_id, zone, kind) + 1
        runs, opened, odd = {}, defaultdict(list), 0
        log = Log(path, got["ARCH"], clock, int(number(got.get("Max Compute Cores"), 0)) or None)
        for r in rows:
            if len(r) < need:
                odd += bool(r)
                continue
            try:
                xy, t = (int(r[x]), int(r[y])), int(r[time])
                slot, rid = int(r[chip]), int(r[run_id])
            except ValueError:
                odd += 1
                continue
            trace = tuple(r[i].strip() for i in (tid, tcount) if i is not None and i < len(r) and r[i].strip() not in ("", "-1"))
            key = slot, rid, trace
            unit, name, what = r[risc].strip(), r[zone].strip(), r[kind].strip().upper()
            unit = "ERISC" if unit.startswith("ERISC") else unit if unit in RISCS else unit.replace("TRISC", "TRISC_") if unit[-1:].isdigit() and "_" not in unit else unit
            run = runs.get(key)
            if run is None:
                run = runs[key] = Run(slot, rid, trace)
            core = run.cores.get(xy)
            if core is None:
                core = run.cores[xy] = Core()
            if what in ("ZONE_START", "BEGIN"):
                opened[key, xy, unit, name].append(t)
            elif what in ("ZONE_END", "END"):
                stack = opened.get((key, xy, unit, name))
                if not stack:
                    odd += 1
                    continue
                s = stack.pop()
                if t < s:
                    odd += 1
                elif name.endswith("-FW") or name.endswith("-KERNEL"):
                    book = core.fw if name.endswith("-FW") else core.kernel
                    a, b = book.get(unit, (s, t))
                    book[unit] = min(a, s), max(b, t)
                elif name in WAITS:
                    core.waits[unit, WAITS[name]] += t - s
                    core.zones.append(Zone(unit, name, s, t))
                    log.has.add(WAITS[name])
                elif not name.startswith("PROFILER-"):
                    core.zones.append(Zone(unit, name, s, t, r[file].strip() if file is not None and file < len(r) else "",
                                           int(number(r[line], 0)) if line is not None and line < len(r) else 0))
            elif what == "ZONE_TOTAL":
                if name in WAITS:
                    core.waits[unit, WAITS[name]] += int(number(r[data], 0))
                    log.has.add(WAITS[name])
            elif r[marker].strip() == COUNTER and meta is not None and meta < len(r):
                try:
                    d = json.loads(",".join(r[meta:]).strip().replace(";", ","))
                    core.counters[d["counter type"]] = int(d["value"]), int(d["ref cnt"])
                    log.has.add("counters")
                except (ValueError, KeyError, TypeError):
                    odd += 1
    odd += sum(map(len, opened.values()))
    for run in runs.values():
        run.cores = {xy: c for xy, c in run.cores.items() if any(r != "ERISC" for r in c.kernel)}
    log.runs = sorted((r for r in runs.values() if r.cores), key=lambda r: (r.chip, r.start))
    if not log.runs:
        raise BadLog(f"{path.name} has no kernel zones. Run the program with TT_METAL_DEVICE_PROFILER=1 and close the device at the end.")
    if odd:
        log.notes.append(f"{odd} rows of the device log had no partner or could not be read, and were left out. A RISC-V core keeps 125 zones a program and drops the rest.")
    _one_clock(log)
    return log


def _one_clock(log):
    """Some cores of a chip can count cycles from another reset. Shift them when the distance is the same in every program."""
    for chip in {r.chip for r in log.runs}:
        runs = [r for r in log.runs if r.chip == chip]
        away = defaultdict(list)
        for run in runs:
            starts = sorted((c.start, xy) for xy, c in run.cores.items())
            groups = [[starts[0]]]
            for a, b in zip(starts, starts[1:]):
                if b[0] - a[0] > FAR:
                    groups.append([])
                groups[-1].append(b)
            main = median(s for s, _ in max(groups, key=len))
            for g in groups:
                d = median(s for s, _ in g) - main
                for _, xy in g:
                    away[xy].append(d)
        moved = {xy: d for xy, d in away.items() if any(d)}
        if not moved:
            continue
        # A core that is the odd one out in one run and not in another isn't on another clock: the groups are the same every time or it's noise
        steady = all(max(d) - min(d) < 5000 for d in moved.values())
        for run in runs:
            starts = {xy: c.start for xy, c in run.cores.items() if xy not in moved}
            for xy, d in moved.items():
                if xy in run.cores:
                    c = run.cores[xy]
                    c.shift(-int(median(d)) if steady or not starts else int(median(starts.values())) - c.start)
        log.runs.sort(key=lambda r: (r.chip, r.start))
        log.notes.append(f"{len(moved)} cores of chip {chip} count cycles from a different start, "
                         + (f"always the same distance away over {len(runs)} programs, so they were moved onto the others' clock. "
                            if steady and len(runs) > 1 else "so they were lined up by when they started. ")
                         + "A real late start on those cores can't be seen.")


def ops_report(path) -> list[dict]:
    """The rows of an operations report that ran on a device."""
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r.setdefault("OP CODE", r.get("OP NAME") or "")         # tt-metal's own C++ report says OP NAME
    if not rows or not any(r["OP CODE"] for r in rows):
        raise BadLog(f"{Path(path).name} has no OP CODE column, so it isn't an operations report.")
    return [r for r in rows if r.get("OP TYPE") != "signpost"]


def noc_trace(path) -> list[dict]:
    """The NoC transactions of one file. Zones and anything without a type are left out."""
    with open(path, encoding="utf-8") as f:
        got = json.load(f)
    if not isinstance(got, list):
        raise BadLog(f"{Path(path).name} isn't a list of NoC events.")
    out = []
    for e in got:
        if not isinstance(e, dict) or not e.get("type") or "timestamp" not in e or "sx" not in e:
            continue
        noc = str(e.get("noc", "")).upper()
        multi = all(k in e for k in ("mcast_start_x", "mcast_start_y", "mcast_end_x", "mcast_end_y"))
        out.append({"proc": str(e.get("proc", "")), "noc": 1 if noc.endswith("1") else 0, "src": (e["sx"], e["sy"]),
                    "dst": (e["dx"], e["dy"]) if "dx" in e and "dy" in e and not multi else None,
                    "area": (e["mcast_start_x"], e["mcast_start_y"], e["mcast_end_x"], e["mcast_end_y"]) if multi else None,
                    "bytes": int(e.get("num_bytes") or 0), "type": str(e["type"]).upper(), "t": int(e["timestamp"]),
                    "fabric": "fabric_send" in e, "op": e.get("op_name", "")})
    return out


def call_sites(db) -> dict:
    """run id -> [(file, line)], from a TT-NN report that records which operation each program came from."""
    out = {}
    con = sqlite3.connect(f"file:{Path(db).as_posix().replace('?', '%3f').replace('#', '%23')}?mode=ro&immutable=1", uri=True)
    try:
        rows = con.execute("SELECT e.global_call_count, s.stack_trace FROM operation_executions e JOIN stack_traces s ON s.operation_id = e.operation_id")
        for run, trace in rows:
            frames = re.findall(r'File "([^"]+)", line (\d+)', trace or "")
            if run is not None and frames:
                own = [f for f in frames if "/site-packages/" not in f[0] and "/ttnn/ttnn/" not in f[0]]
                out[int(run)] = [(f, int(n)) for f, n in (own or frames)[:1]]
    except sqlite3.Error:
        return {}           # an older report without the table
    finally:
        con.close()
    return out


def _near(path, pattern):
    """Files that belong to the same capture: beside it, in `.logs`, or in the report folder's own subfolders."""
    here = path.parent
    places = [here, here / ".logs", here / "npe_viz", here / "noc_traces"]
    if here.name == ".logs":
        places.append(here.parent)
    return sorted({p for d in places if d.is_dir() for p in d.glob(pattern)})


def _run_id(text):
    n = number(text)
    return None if n is None else int(n)


def load(path) -> Log:
    """Everything a capture holds, from any one of its files or its folder."""
    path = Path(path)
    if path.is_dir():
        found = [p for d in (path, path / ".logs") if d.is_dir() for p in d.glob("profile_log_device*.csv")]
        if not found:
            raise BadLog(f"{path} has no profile_log_device.csv.")
        path = found[0]
    ops = None
    if path.name.startswith("ops_perf_results") or "device_perf_report" in path.name:
        ops = path
        found = _near(path, "profile_log_device*.csv")
        if not found:
            raise BadLog(f"{path.name} has no profile_log_device.csv beside it. The device log is what says when each core worked.")
        log = device_log(found[0])
    else:
        log = device_log(path)
        found = _near(path, "ops_perf_results*.csv") or _near(path, "cpp_device_perf_report*.csv")
        ops = found[-1] if found else None
    if ops:
        rows = defaultdict(list)
        for r in ops_report(ops):
            rows[_run_id(r.get("DEVICE ID")), _run_id(r.get("GLOBAL CALL COUNT"))].append(r)
        for run in log.runs:
            mine = rows.get((run.chip, run.id)) or []
            # A replayed trace gives the same id a row a replay; the replay is told by METAL TRACE REPLAY SESSION ID
            row = next((r for r in mine if len(run.trace) == 2 and _run_id(r.get("METAL TRACE REPLAY SESSION ID")) == _run_id(run.trace[1])), mine[0] if len(mine) == 1 else None)
            if row:
                run.row, run.op = row, row["OP CODE"].strip()
                log.has.add("ops")
    traces = {}
    for f in _near(log.path, "noc_trace_dev*.json"):
        m = re.match(r"noc_trace_dev(\d+)_(?:(.*)_)?ID(\d+)(?:_traceID(\d+))?\.json", f.name)
        if m:
            traces.setdefault((int(m[1]), int(m[3])), (f, m[2] or ""))
    for run in log.runs:
        if (run.chip, run.id) in traces:
            f, name = traces[run.chip, run.id]
            run.noc = noc_trace(f)
            run.op = run.op or name
            log.has.add("noc") if run.noc else None
    db = [p for p in _near(log.path, "db.sqlite")] + [p for d in (log.path.parent.parent, log.path.parent.parent.parent) for p in
                                                      (*d.glob("profiler-reports/*/db.sqlite"), *d.glob("memory-reports/*/db.sqlite"))]
    if len(db) == 1:        # with several there is no telling which one this capture belongs to
        calls = call_sites(db[0])
        for run in log.runs:
            run.calls = calls.get(run.id, [])
            log.has.add("calls") if run.calls else None
    if "calls" not in log.has and (noted := log.path.with_name("calls.json")).exists():
        log.notes += _calls_in_order(log, json.loads(noted.read_text(encoding="utf-8")))
    for run in log.runs:
        run.op = run.op or f"program {run.id}"
    return log


# ttnn operations that run nothing on the chip, or something else than their name says
SILENT = {"from_torch", "to_torch", "to_device", "from_device", "deallocate", "allocate_tensor_on_device", "to_dtype", "as_tensor", "load_tensor", "dump_tensor"}


def _calls_in_order(log, calls) -> list[str]:
    """Gives each program the line that called it, when there are as many calls as programs. Otherwise nothing is guessed."""
    calls = [(f, int(n)) for name, f, n in calls if name.rsplit(".", 1)[-1] not in SILENT]
    for chip in {r.chip for r in log.runs}:
        runs = [r for r in log.runs if r.chip == chip]
        if len(runs) != len(calls):
            return [f"Lines aren't shown: the script made {len(calls)} calls and chip {chip} ran {len(runs)} programs, so they can't be matched."]
        for run, call in zip(runs, calls):
            run.calls = [call]
    log.has.add("calls")
    return []


def join(log, other, extra) -> list[str]:
    """Adds what another pass of the same program saw: its NoC events, or the waits of the data-movement cores. Returns what to say about it."""
    theirs = {(r.chip, r.id): r for r in other.runs}
    pairs = [(r, theirs.get((r.chip, r.id))) for r in log.runs]
    if not all(o and set(o.cores) == set(r.cores) for r, o in pairs):       # ids can differ between passes; the order can't
        pairs = list(zip(log.runs, other.runs)) if len(log.runs) == len(other.runs) else []
        if not all(set(r.cores) == set(o.cores) for r, o in pairs):
            pairs = []
    if not pairs:
        return [f"The {extra} pass ran different programs from the first one, so it was not used."]
    for r, o in pairs:
        if extra == "noc":
            r.noc, r.traced = o.noc, o
            log.has.add("noc") if o.noc else None
            continue
        for xy, c in r.cores.items():
            for (risc, kind), cycles in o.cores[xy].waits.items():
                if risc in ("BRISC", "NCRISC") and risc in c.kernel and risc in o.cores[xy].kernel:
                    (s, e), (a, b) = c.kernel[risc], o.cores[xy].kernel[risc]
                    c.waits[risc, kind] = int(cycles * (e - s) / max(1, b - a))
                    log.has.add("sem") if kind == "sem" else None
    return [] if extra == "noc" else ["The waits of the data-movement cores come from a second run, scaled to the first one's length."]
