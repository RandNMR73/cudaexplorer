"""Runs a program on a card with tt-metal's profilers on, here or on another computer over SSH, and brings the logs back.

Nothing is installed and nothing outside one temporary folder is written. The program is an ordinary TT-NN script or a built tt-metal
binary; it is copied, run once a pass, and never changed. A whole command (`why --run`) isn't even copied: it is started once, where it is.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from statistics import median

DEVICES = "/dev/tenstorrent"
LIMIT = 300                 # seconds one run may take
# FPU, PACK, UNPACK and INSTRN counters, which fit one run (tech_reports/PerfCounters). A reading is 24 bytes and the buffer holds
# 48 a supported program, so 75 readings a program need the support count raised for more than about 25 programs
PASSES = {
    "time": {"TT_METAL_DEVICE_PROFILER": "1", "TT_METAL_PROFILER_CPP_POST_PROCESS": "1", "TTNN_OP_PROFILER": "1"},
    "waits": {"TT_METAL_DEVICE_PROFILER": "1", "TT_METAL_PROFILER_CPP_POST_PROCESS": "1", "TTNN_OP_PROFILER": "1", "TT_METAL_PROFILER_SUM": "1",
              "TT_METAL_PROFILE_PERF_COUNTERS": "39", "TT_METAL_PROFILER_PROGRAM_SUPPORT_COUNT": "8000"},
    "noc": {"TT_METAL_DEVICE_PROFILER": "1", "TTNN_OP_PROFILER": "1",
            "TT_METAL_DEVICE_PROFILER_NOC_EVENTS": "1", "TT_METAL_DEVICE_PROFILER_NOC_EVENTS_RPT_PATH": "{out}/.logs"},
    "sync": {"TT_METAL_STREAMING_PROFILER": "1", "TT_METAL_STREAMING_PROFILER_SYNC_EVENTS": "1", "TT_METAL_STREAMING_PROFILER_ZONE_CSV": "{out}/.logs/profile_log_device.csv"},
}
# The Inspector sits below every language and writes down each kernel's file and each TT-NN operation's name
INSPECT = {"TT_METAL_INSPECTOR": "1", "TT_METAL_INSPECTOR_LOG_RUNTIME_ENTRIES": "1", "TT_METAL_INSPECTOR_CAPTURE_TENSOR_SPECS": "0", "TT_METAL_LOGS_PATH": "{out}"}
PASSES["waits"] |= INSPECT
PROBE = """import json,sys
out={"python":sys.version.split()[0]}
try:
    import importlib.metadata as m
    out["ttnn"]=m.version("ttnn")
except Exception: pass
import importlib.util as u
out["has_ttnn"]=bool(u.find_spec("ttnn"))
print("PERF"+json.dumps(out))"""
# Runs a script as it is, and around it: names the programs in the logs (tt-metal gives them their operation's name only when the
# profiler is read through ttnn before the device closes) and notes which line called each ttnn operation. The script is not changed
AROUND = """import json,os,runpy,sys
sys.argv=sys.argv[1:]
sys.path[0]=os.path.dirname(os.path.abspath(sys.argv[0]))
import ttnn
calls,deep=[],[0]
def note(kind):
    real=kind.__call__
    def call(self,*a,**k):
        if not deep[0]:
            f=sys._getframe(1)
            while f.f_back and f.f_globals.get("__name__","").split(".")[0] in ("ttnn","ttl"): f=f.f_back      # tt-lang calls ttnn for the program
            calls.append([str(getattr(self,"python_fully_qualified_name","")),f.f_code.co_filename,f.f_lineno])
        deep[0]+=1
        try: return real(self,*a,**k)
        finally: deep[0]-=1
    kind.__call__=call
for name in ("FastOperation","Operation"):
    kind=getattr(getattr(ttnn,"decorators",None),name,None)
    if kind: note(kind)
def close(real):
    def shut(device,*a,**k):
        if os.environ.get("TT_METAL_DEVICE_PROFILER"):
            try: ttnn.ReadDeviceProfiler(device)
            except Exception as e: print("ReadDeviceProfiler:",e,file=sys.stderr)
        return real(device,*a,**k)
    return shut
new=close(ttnn.close_device)
ttnn.close_device=new
if hasattr(ttnn,"device") and hasattr(ttnn.device,"close_device"): ttnn.device.close_device=new
try: runpy.run_path(sys.argv[0],run_name="__main__")
finally:
    with open(os.path.join(os.environ["TT_METAL_PROFILER_DIR"],".logs","calls.json"),"w") as f: json.dump(calls,f)"""


class NoCard(RuntimeError):
    """There is nothing here to run on."""


class Failed(RuntimeError):
    """The program or the machine said no, with what it said."""


class Place:
    """A computer with a card. This one, unless `host` names another; `stand_in` marks one that only pretends, for testing the tool."""

    def __init__(self, host=None, python="python3", stand_in=False, setup="", keep=None):
        if host is not None and not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@:-]*", host):
            raise ValueError(f"{host!r} isn't an SSH host name.")
        self.host, self.python, self.stand_in, self.setup, self.keep = host, python, stand_in, setup, keep
        self.folder, self.runs, self.about = None, 0, None

    def call(self, command, stdin=None, timeout=60):
        args = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", self.host, command] if self.host else ["/bin/sh", "-c", command]
        try:
            return subprocess.run(args, input=stdin, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise Failed(f"No answer in {timeout} s: {command[:120]}") from None

    def must(self, command, stdin=None, timeout=60):
        r = self.call(command, stdin, timeout)
        if r.returncode:
            said = (r.stderr or r.stdout).decode(errors="replace").strip().splitlines()
            raise Failed(f"{self.name} refused ({r.returncode}): {' '.join(said[-4:])[-500:] or command[:120]}")
        return r.stdout

    @property
    def name(self):
        return self.host or "this computer"

    def check(self) -> dict:
        """What is there. It reads only."""
        if self.about is None:
            got = self.must(f"ls {DEVICES} 2>/dev/null | wc -l; uname -sm; df -Pk \"${{TMPDIR:-/tmp}}\" | tail -1 | awk '{{print $4}}'; {self.setup or ':'} >/dev/null 2>&1; "
                            f"{shlex.quote(self.python)} -c {shlex.quote(PROBE)} 2>/dev/null || true").decode(errors="replace").split("\n")
            m = next((x[4:] for x in got if x.startswith("PERF")), "{}")
            self.about = {"host": self.name, "cards": int(got[0].strip() or 0), "system": got[1].strip(), "free_mb": int(got[2].strip() or 0) // 1024, **json.loads(m), "stand_in": self.stand_in}
        return self.about

    def problems(self, program=None) -> list[str]:
        a, out = self.check(), []
        if not a["cards"] and not self.stand_in:
            out.append(f"There is no Tenstorrent card in {self.name}: {DEVICES} is empty or not there.")
        if not a.get("has_ttnn") and (program is None or Path(program).suffix == ".py"):
            out.append(f"{self.python} on {self.name} can't import ttnn. Name the Python that can with --python, or what activates it with --setup.")
        if a["free_mb"] < 500:
            out.append(f"{self.name} has only {a['free_mb']} MB free where temporary files go.")
        return out

    def put(self, files):
        """Copies files into one new temporary folder there, which close() deletes."""
        if self.folder is None:
            self.folder = self.must("mktemp -d \"${TMPDIR:-/tmp}/perf-tt.XXXXXX\"").decode().strip()
            if not re.fullmatch(r"/[^\s;&|$`'\"\\]*/perf-tt\.\w+", self.folder):
                raise Failed(f"{self.name} gave an odd temporary folder: {self.folder[:80]!r}")
        box = io.BytesIO()
        with tarfile.open(fileobj=box, mode="w:gz") as tar:
            for f in files:
                tar.add(f, arcname=Path(f).name)
        self.must(f"tar -xzf - -C {shlex.quote(self.folder)}", box.getvalue(), 120)

    def run(self, program, which, to: Path) -> float:
        """One pass. Returns the seconds it took; the logs are in `to`."""
        self.runs += 1
        out = f"{self.folder}/run{self.runs}"
        env = {k: v.replace("{out}", out) for k, v in PASSES[which].items()} | {"TT_METAL_PROFILER_DIR": out}
        name = shlex.quote(f"{self.folder}/{Path(program).name}")
        line = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
        what = f"{shlex.quote(self.python)} -c {shlex.quote(AROUND)} {name}" if Path(program).suffix == ".py" else name
        t0 = time.perf_counter()
        r = self.call(f"mkdir -p {shlex.quote(out)}/.logs && cd {shlex.quote(self.folder)} && {{ {self.setup or ':'}; }} >/dev/null && env {line} {what}", timeout=LIMIT)
        took = time.perf_counter() - t0
        if r.returncode:
            said = (r.stderr + r.stdout).decode(errors="replace").strip()[-1500:]
            why = " This tt-metal was built without Tracy, which its profilers need." if "Tracy-enabled build" in said else ""
            raise Failed(f"{Path(program).name} failed on {self.name} ({r.returncode}, {which} pass).{why} It said: {said}")
        # Only what the parsers read comes back
        got = self.must(f"cd {shlex.quote(out)}/.logs && {{ cp ../generated/inspector/*.yaml . 2>/dev/null; ls; }} | grep -E '^((kernels|programs_log|mesh_workloads_log)[.]yaml|profile_log_device.*[.]csv|cpp_device_perf_report[.]csv|calls[.]json|noc_trace_dev.*[.]json)$' | tar -czf - -T - && rm -rf {shlex.quote(out)}", timeout=120)
        to.mkdir(parents=True, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(got), mode="r:gz") as tar:
            for m in tar.getmembers():
                if m.isfile() and "/" not in m.name and re.fullmatch(r"[\w.-]+", m.name):
                    (to / m.name).write_bytes(tar.extractfile(m).read())
        if not (to / "profile_log_device.csv").exists():
            raise Failed(f"{Path(program).name} ran on {self.name} and tt-metal wrote no device log. The program must close its device, and tt-metal must be built with its profiler.")
        (to / "run.json").write_text(json.dumps({"program": Path(program).name, "pass": which, "seconds": round(took, 2), "date": time.strftime("%Y-%m-%d %H:%M:%S"),
                                                 "sha256": hashlib.sha256(Path(program).read_bytes()).hexdigest(), **self.check()}, indent=1) + "\n", encoding="utf-8")
        return took

    def close(self):
        if self.folder:
            folder, self.folder = self.folder, None
            self.call(f"rm -rf {shlex.quote(folder)}")


_place = None


def use(place):
    """Run on this computer from now on (remote.py sets one); None for the one the tool is on."""
    global _place
    _place = place


def cards() -> int:
    d = Path(DEVICES)
    return len(list(d.iterdir())) if d.is_dir() else 0


def place(command=()) -> Place:
    if _place:
        return _place
    if not cards() and command:
        raise NoCard(f"There is no Tenstorrent card in this computer ({DEVICES} is not there), so {command[0]} was not started. The same command works on a computer "
                     "with a card whose tt-metal was built with its profiler (Tracy). A folder of logs from there can be explained here.")
    if not cards():
        raise NoCard(f"There is no Tenstorrent card in this computer ({DEVICES} is not there), and a simulator can't say how fast a program is. "
                     "On a computer with one: python3 perf/backends/tt/remote.py run HOST PROGRAM.py. A saved profile_log_device.csv or ops_perf_results.csv can be explained here.")
    use(Place(python=sys.executable))
    return _place


def with_imports(program) -> list[Path]:
    """A script and the files beside it that it imports."""
    program, todo = Path(program), [Path(program)]
    found = []
    while todo:
        f = todo.pop()
        if f in found:
            continue
        found.append(f)
        if f.suffix == ".py":
            names = re.findall(r"^\s*(?:from|import)\s+(\w+)", f.read_text(encoding="utf-8", errors="replace"), re.M)
            todo += [p for n in names if (p := f.with_name(f"{n}.py")).exists()]
    return found


def why(request) -> dict:
    """Runs the program and explains it. A second and third pass run only when the first can't say what compute waited for."""
    from . import explain, logs
    if request.command:
        return why_command(request)
    program = Path(request.path)
    if program.suffix in (".cpp", ".cc", ".c", ".S", ".s"):
        raise NoCard(f"{program.name} is source code. Give the built tt-metal program, a TT-NN script (.py), or a saved report (.csv). "
                     "Bare-metal kernels run in the simulator with tt/run_sim.sh, which checks what they compute and can't time them.")
    p = place()
    if bad := p.problems(program):
        raise NoCard(" ".join(bad))
    digest = hashlib.sha256(program.read_bytes()).hexdigest()
    subject = {"file": str(program), "function": request.function or "", "digest": digest[:16]}
    keep = Path(p.keep) / f"{program.stem}-{digest[:8]}" if p.keep else None
    to = keep or Path(tempfile.mkdtemp(prefix="perf-tt-"))
    try:
        p.put(with_imports(program))
        notes = [f"tt-metal's profilers were on while it ran ({p.about.get('ttnn') or 'version not known'})."]

        def told(log):
            rec = explain.record(log, request.function, live=not p.stand_in, subject=subject, inputs=dict(request.inputs), notes=notes, stand_in=p.stand_in)
            rec["target"]["detail"] += f", on {'a STAND-IN for a card' if p.stand_in else 'the card'}"
            return rec
        p.run(program, "waits", to / "waits")
        log = logs.load(to / "waits")
        logs.ttlang_lines(log, with_imports(program) if program.suffix == ".py" else [])
        rec = told(log)
        for extra, needs in (("noc", True), ("sync", log.arch.startswith("blackhole"))):
            if needs and _unsettled(rec, extra):
                try:
                    p.run(program, extra, to / extra)
                    notes += logs.join(log, logs.load(to / extra), extra)
                except (Failed, logs.BadLog) as err:        # the first pass still answers
                    notes.append(f"The {extra} pass gave nothing: {str(err)[:300]}")
                rec = told(log)
        return rec
    finally:
        p.close()
        if not keep:
            shutil.rmtree(to, ignore_errors=True)


def why_command(request) -> dict:
    """Starts a whole program once, as it is and where it is, with tt-metal's profilers on, and explains what it ran on the chip. The language
    doesn't matter: the logs come from tt-metal, which everything that runs on a card goes through."""
    from . import explain, logs
    command = [str(c) for c in request.command]
    p = place(command)
    if p.host:
        raise NoCard(f"A command runs on the computer it is given on. Run it on {p.host} itself.")
    if not p.check()["cards"] and not p.stand_in:
        raise NoCard(f"There is no Tenstorrent card in this computer ({DEVICES} is empty), so {command[0]} was not started.")
    out = Path(tempfile.mkdtemp(prefix="perf-tt-"))
    try:
        (out / ".logs").mkdir()
        env = {k: v.replace("{out}", str(out)) for k, v in PASSES["waits"].items()}
        env |= {"TT_METAL_PROFILER_DIR": str(out), "TT_METAL_DEVICE_PROFILER_NOC_EVENTS_RPT_PATH": str(out / ".logs")}
        t0 = time.perf_counter()
        try:
            code = subprocess.run(command, env=os.environ | env).returncode
        except OSError as err:
            raise Failed(f"{command[0]} could not be started: {err.strerror or err}.") from None
        took = time.perf_counter() - t0
        if code:
            how = f"was ended by {signal.Signals(-code).name}" if code < 0 and -code in set(signal.Signals) else f"ended with exit code {code}"
            raise Failed(f"{command[0]} {how}, so nothing is explained. What it printed is above. If that speaks of a Tracy-enabled build, "
                         "its tt-metal was built without the profiler.")
        if not (out / ".logs" / "profile_log_device.csv").exists():
            raise Failed(f"{command[0]} ran to its end and tt-metal wrote no device log. Either it ran nothing on the chip, or it didn't close its device, "
                         "or its tt-metal was built without the profiler (Tracy), or it chose its own TT_METAL_PROFILER_DIR.")
        log = logs.load(out / ".logs")
        path = Path(request.path) if request.path else None
        beside = [q for q in ([path] if path else []) + [Path(c) for c in command[1:]] if q.suffix == ".py" and q.is_file()]
        logs.ttlang_lines(log, {f for q in beside for f in with_imports(q)})
        chip = max(sum(r.free - r.start for r in log.runs if r.chip == c) for c in {r.chip for r in log.runs}) / log.clock
        notes = [f"The command was started once, unchanged, with tt-metal's profilers on. It took {took:.3g} s from start to end, and the chip worked for {_part(chip / took)} of that: "
                 "the rest (loading, compiling, the host's own work) is not explained here."]
        if os.environ.get("TT_METAL_DEVICE_PROFILER_NOC_EVENTS") == "1":
            notes.append("The NoC trace was on in this same run, which makes every time here longer than without it.")
        digest = hashlib.sha256(path.read_bytes() if path and path.is_file() else "\0".join(command).encode()).hexdigest()
        rec = explain.record(log, request.function, live=not p.stand_in, inputs=dict(request.inputs), notes=notes, stand_in=p.stand_in,
                             subject={"file": str(path or command[0]), "function": request.function or "", "digest": digest[:16]})
        rec["target"]["detail"] += f", on {'a STAND-IN for a card' if p.stand_in else 'the card'}"
        if not rec["lines"]:
            rec["caveats"].append("No source line is shown, because none was recorded; the operations and kernel files are under stages. For the Python line of each TT-NN operation, give the "
                                  "script instead of a command. For lines in a kernel, mark its parts with DeviceZoneScopedN(\"name\"); in tt-lang set TTLANG_AUTO_PROFILE=1.")
        return rec
    finally:
        shutil.rmtree(out, ignore_errors=True)


def _part(x):
    return "less than 1%" if x < 0.01 else f"{min(x, 1):.0%}"


def _unsettled(rec, extra) -> bool:
    """Whether the next pass can still change the answer."""
    share = {c["id"]: c["share"] for c in rec["causes"]}
    if extra == "noc":
        return max(share.get("dependency", 0), rec["unexplained"]) > 0.1
    return max(share.get("scalar", 0), share.get("sync", 0), rec["unexplained"]) > 0.1


def prove(slow, fixed, case, pairs=5) -> dict:
    """Runs both in turns (A B B A ...) with the least profiling and compares device time."""
    from . import explain, logs
    p = place()
    to = Path(tempfile.mkdtemp(prefix="perf-tt-"))
    try:
        p.put({*with_imports(slow), *with_imports(fixed)})
        cost = {slow: [], fixed: []}
        function = {slow: case.get("function"), fixed: case.get("fixed_function", case.get("function"))}      # the fix can be another operation
        for i in range(pairs):
            for f in (slow, fixed) if i % 2 == 0 else (fixed, slow):
                d = to / f"{i}-{Path(f).stem}"
                p.run(f, "time", d)
                cost[f].append(explain.cost(logs.load(d), function[f]))
        ratios = sorted(b / a for a, b in zip(cost[slow], cost[fixed]))
        return {"ratio": median(ratios), "low": ratios[0], "high": ratios[-1], "stand_in": p.stand_in}
    finally:
        p.close()
        shutil.rmtree(to, ignore_errors=True)
