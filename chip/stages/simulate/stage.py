"""Simulate: builds the design with its testbench, runs it, and keeps every signal for the RTL views. A design with a program and a design.py runs through those instead."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

from chipsuite import Refused, asks, verilator, verilog
from chipsuite.stages import program

TITLE = "Simulate"
ORDER = 30
TOOL = "Verilator and a C++ compiler"
SHOWS = "Whether the testbench passes, each check that failed at its line and cycle, and every signal of the run."
PROVES = "In this one run, with these inputs, no check of the testbench failed."
PROVES_NOT = "It says nothing about inputs the testbench didn't try, or about clock speed. The cycles are simulated, not measured."
RUNS_CODE = True                                                        # the page and the agent tools say so before a run
OPTIONS = {"seconds": {"label": "Seconds at most", "default": 60, "about": "the longest the run may take, not counting the build"}}
HERE = Path(__file__).resolve().parent
RECORDING = 80_000_000                                                  # bytes of VCD. The run goes on without it after that
REPORT = re.compile(r"\[[^\]]*\] %(?P<level>Error|Fatal|Warning|Info): (?P<file>.+?):(?P<line>\d+): (?P<text>.*)")


def tools():
    return [verilator.tool(), program("c++", "Apple's command line tools: xcode-select --install")]


def run(job):
    d = job.design
    d.check()
    if d.program:
        return on_views(job)
    if not d.bench_files:
        raise Refused("This design has no testbench. Add a file that ends in _tb.sv, or name one in chip.json: \"testbench\": \"fifo_tb.sv\".")
    if not d.bench_top:
        raise Refused("Say in chip.json which module of the testbench is its top.")
    seconds = job.options["seconds"]
    if not 1 <= seconds <= 3600:
        raise Refused("A run can take 1 to 3600 seconds.", asks("seconds"))
    args, lost = verilator.given(d, bench=True)
    sim, broken = built(job, args)
    if broken:
        return broken
    code, said = simulated(job, sim, seconds)
    messages, printed = read(said)
    checks = sum(m["checks"] for f in [*d.bench_files, *d.files] for m in d.modules[f])
    errors = [m for m in messages if m["level"] == "error"]
    try:
        ended = json.loads((job.out / "ended.json").read_text())
    except (OSError, ValueError):
        why = f"was still running after {seconds} s and was stopped. Look for a loop in it, or in the design, that takes no time" if code is None else f"stopped by itself with code {code}"
        return {"status": "fail", "answer": f"The testbench {why}.", "messages": messages, "printed": printed}
    end = {"finish": "", "idle": "Nothing was left to happen, and it never reached $finish.", "time": f"It hadn't reached $finish after {seconds} s and was stopped."}[ended["why"]]

    def answer():
        """Once the reports have their cycles."""
        if errors:
            m, more = errors[0], f" ({len(errors)} failures in all)" if len(errors) > 1 else ""
            return f"Failed{' in cycle ' + format(m['cycle'], ',') if 'cycle' in m else ''}, at {Path(m['file']).name}:{m['line']}: {m['text']}{more}"
        if end:
            return f"Not finished. {end}"
        if checks:
            return "Passed: it finished, and none of its checks failed."
        return "It finished, but it checks nothing: there is no assert, $error or $fatal in it. So this says only that it runs."
    job.say("Reading the signals…")
    note = record(job, messages, answer)
    caveats = [f"{', '.join(lost)} from chip.json didn't reach the design: {d.bench_top} has no parameter of that name to pass on."] if lost else []
    if not note["whole"] or not ended["whole"]:
        caveats.append("The recording was cut to keep it small. The run went on, but its later signals aren't there.")
    if note["left_out"]:
        caveats.append(f"{note['left_out']:,} signal{' is' if note['left_out'] == 1 else 's are'} left out of the recording.")
    if not note["clock"]:
        caveats.append("No clock was found, so the recording has one step for each moment in which something changed.")
    if len(errors) >= 50:
        caveats.append("It was stopped at 50 failures.")
    return {"status": "fail" if errors or end else "pass" if checks else "unknown", "answer": answer(), "messages": messages, "printed": printed, "caveats": caveats,
            "numbers": [{"name": "Cycles recorded" if note["clock"] else "Steps recorded", "value": note["cycles"], "source": "simulated"},
                        {"name": "Checks written", "value": checks, "source": "counted", "basis": "each assert, and each $error or $fatal outside one, in the source"},
                        {"name": "Failures", "value": len(errors), "source": "simulated"}],
            "views": [{"title": "Open the run in the RTL view", "href": f"/rtl/#r={note['id']}"}], "data": {"recording": note["id"], "clock": note["clock"]}}


def built(job, args) -> tuple:
    """(the simulator, None), or (None, a result that says what doesn't build). One is kept for each version of the files, beside those of the RTL views."""
    build, d = verilator.rtl("build"), job.design
    h = hashlib.sha256("\0".join([d.digest(), build.version(), *map(str, args), *((HERE / f).read_text() for f in ("run.h", "run.cpp"))]).encode())
    here = build.home() / "built" / f"suite-{d.key}-{h.hexdigest()[:16]}"
    with build.held(here.parent / f".{here.name}.lock"):
        if (here / "sim").exists():
            os.utime(here)
            return here / "sim", None
        job.say("Building the testbench. This happens once for each version of the files, and takes some seconds…")
        shutil.copy(HERE / "run.h", job.out / "run.h")
        code, said = job.call([job.tool("verilator"), "--cc", "--exe", "--build", "-j", build.JOBS, "--timing", "--assert", "--trace-vcd", "--no-trace-params", "-Wno-fatal", "-Wno-lint",
                               "-Wno-style", "--prefix", "Vtop", "-Mdir", job.out / "obj", "-CFLAGS", "-include ../run.h", "-o", job.out / "sim", *args, HERE / "run.cpp"], 1800)
        (job.out / "run.h").unlink()
        if code is None:
            raise Refused("The build took over 30 minutes and was stopped.")
        if code or not (job.out / "sim").exists():
            found = [m for m in verilator.messages(said) if m["level"] == "error" and m["file"]]
            return None, {"status": "fail", "answer": "It doesn't build, so nothing ran" + (f": {found[0]['text']}" if found else "."), "messages": found, "printed": "" if found else said[-4000:]}
        shutil.rmtree(job.out / "obj")
        here.mkdir(parents=True, exist_ok=True)
        os.replace(job.out / "sim", here / "sim")
    build.trim(build.home() / "built", build.KEEP_BUILT)
    return here / "sim", None


def simulated(job, sim, seconds) -> tuple:
    """Run it in a folder of its own that has links to the design's files: it can read them by name, and a file it makes there is thrown away."""
    job.say("Running the testbench…")
    room = job.out / "room"
    room.mkdir()
    for f in job.design.path.iterdir():
        if f.name[0] != ".":
            (room / f.name).symlink_to(f)
    try:
        return job.call([sim, job.out / "signals.vcd", job.out / "ended.json", seconds, RECORDING], seconds + 30, cwd=room)
    finally:
        shutil.rmtree(room, ignore_errors=True)


def read(said) -> tuple:
    """(messages, each with its time, and what else was printed) from what the simulator wrote."""
    out, printed, now = [], [], 0
    for line in said.splitlines():
        if m := re.match(r"\x1f@(\d+)$", line):
            now = int(m[1])
        elif m := re.match(r"\x1f!(\d+) (.*):(\d+)$", line):
            last = out[-1] if out else {}
            if (last.get("time"), Path(last.get("file", "")).name, last.get("line")) == (int(m[1]), Path(m[2]).name, int(m[3])):
                last["file"] = m[2]                                     # the message has only the file's name, and this has its path
            else:
                out.append({"level": "error", "file": m[2], "line": int(m[3]), "text": "$stop", "time": int(m[1])})
        elif m := REPORT.match(line):
            text = re.sub(r"^Assertion failed in [\w.$\[\]]+(: )?", "", m["text"]) or "the assertion failed"
            out.append({"level": {"Fatal": "error"}.get(m["level"], m["level"].lower()), "file": m["file"], "line": int(m["line"]), "text": text, "time": now})
        elif not re.match(r"- .*: Verilog \$finish$", line):
            printed.append(line)
    return out, "\n".join(printed)


def record(job, messages, answer) -> dict:
    """The run in the RTL views. It begins with the ports of the design, seen from inside it."""
    d, bench = job.design, job.design.bench_top + "."
    source = d.path / next((f for f in d.bench_files if any(m["name"] == d.bench_top for m in d.modules[f])), d.bench_files[0])
    text = verilog.bare(source.read_text())
    m = re.search(rf"\b{re.escape(d.top)}\s*(#\s*\()?", text) if d.top else None
    at = verilog.closed(text, m.end() - 1) if m and m[1] else m.end() if m else 0
    name = re.compile(r"\s*([A-Za-z_]\w*)\s*\(").match(text, at) if m else None
    inner = f"{bench}{name[1]}." if name else bench
    clocks = [*([inner + d.clock, bench + d.clock] if d.clock else []), bench + "clk", bench + "clock"]
    ports = [inner + p["name"] for p in d.ports if p["name"] != d.clock][:14]
    vcd = job.out / "signals.vcd"
    try:
        return verilator.rtl("waves").keep(vcd, source, f"{d.title}: {d.bench_top}", messages, answer, clocks, ports, bench)
    finally:
        vcd.unlink()                                                    # the recording has it, and `rtl vcd` writes any part of it again


def on_views(job) -> dict:
    """A design that comes with a description for the RTL views (design.py) and a program: that says how to run it, checks the result, and names every wait."""
    d, explain, rtl, build = job.design, *map(verilator.rtl, ("explain", "design", "build"))
    if "design.py" not in d.names:
        raise Refused("program needs a design.py beside it, which says how to load and check one: docs/PERF_RTL.md.")
    job.say("Building it for the RTL views, and running its program…")
    target = (d.path.name if d.path.parent == rtl.DESIGNS else str(d.path)) + rtl.tail(d.parameters)
    try:
        note = explain.run(d.inside(d.program), target=target)
        said, has = explain.record_of(note)["answer"], hasattr(rtl.load(note["design"]).module, "check")
    except (build.Failed, build.Unavailable, rtl.Wrong, LookupError, ValueError) as err:
        raise Refused(str(err)) from err
    if note["wrong"] or not note["done"]:
        status, answer = "fail", note["wrong"] or f"It hadn't finished after {note['cycles']:,} cycles."
    elif has:
        status, answer = "pass", f"Passed: the result is right. {said}"
    else:
        status, answer = "unknown", f"It ran, but design.py has no check of the result. {said}"
    return {"status": status, "answer": answer, "numbers": [{"name": "Cycles", "value": note["cycles"], "source": "simulated"}],
            "views": [{"title": "Open the run in the RTL view", "href": f"/rtl/#r={note['id']}"}], "data": {"recording": note["id"]}}
