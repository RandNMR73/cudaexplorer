"""Hardware counters on Apple silicon without root: an instrument package of our own, recorded by Xcode's xctrace.

Apple documents the two tables used here in Instruments' ktrace package: one samples the counters every so many microseconds, the
other every so many occurrences of an event. Each sample carries the thread, the core and the address being run.
"""
from __future__ import annotations

import hashlib
import io
import os
import plistlib
import re
import shutil
import signal
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

CACHE = Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer")) / "pmc"
FIXED = ("FIXED_CYCLES", "FIXED_INSTRUCTIONS")
RECORDER = 7500             # instructions that macOS runs to take one sample, in the counts of the thread it interrupts: 7,500 to 12,000 in loops
                            # with a known number of turns, at 500 and at 1,000 us alike. The least of them, so as never to take off the program's own
CONFIGURABLE = 8            # besides the two fixed ones


class Unavailable(Exception):
    """The counters can't be read here, and why."""


@lru_cache(1)
def xcode():
    """(developer folder, Instruments' packages, version) of the chosen Xcode."""
    try:
        dev = Path(subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True, text=True, timeout=10).stdout.strip())
    except (OSError, subprocess.TimeoutExpired) as err:
        raise Unavailable("Xcode isn't set up.") from err
    packages = dev.parent / "Applications/Instruments.app/Contents/Packages"
    if not (dev / "usr/bin/instrumentbuilder").exists() or not (packages / "ktrace.instrdst").exists():
        raise Unavailable("Counters need the full Xcode, not only its command line tools.")
    with open(dev.parent / "version.plist", "rb") as f:
        return dev, packages, plistlib.load(f)["ProductBuildVersion"]


@lru_cache(1)
def events() -> dict:
    """This chip's events: name -> {number, mask, about}. `mask` is the counters it may use, or None for any."""
    def get(name):
        return int(subprocess.run(["/usr/sbin/sysctl", "-n", name], capture_output=True, text=True, timeout=5).stdout)
    f = Path(f"/usr/share/kpep/cpu_{get('hw.cputype'):x}_{get('hw.cpusubtype'):x}_{get('hw.cpufamily') & 0xffffffff:x}.plist")
    if not f.exists():
        raise Unavailable("macOS has no list of counters for this chip.")
    with open(f, "rb") as h:
        listed = plistlib.load(h)["system"]["cpu"]["events"]
    return {k: {"number": v.get("number"), "mask": v.get("counters_mask"), "about": v.get("description", "")} for k, v in listed.items()}


def fits(names) -> bool:
    """Can these events be counted at once? Counters 0 and 1 are the fixed ones."""
    slots = [events()[n]["mask"] for n in names if n not in FIXED]
    if len(slots) > CONFIGURABLE:
        return False
    owner = {}

    def place(i, seen):
        for c in range(2, 2 + CONFIGURABLE):
            if c not in seen and (slots[i] is None or slots[i] >> c & 1):
                seen.add(c)
                if c not in owner or place(owner[c], seen):
                    owner[c] = i
                    return True
        return False
    return all(place(i, set()) for i in range(len(slots)))


def package(names, micros=1000, every=None) -> Path:
    """An instrument that samples these events, built once. `every` = (event, count) samples on the event instead of on time."""
    dev, packages, build = xcode()
    for n in [*names, *([every[0]] if every else [])]:
        if n not in events():
            raise Unavailable(f"This chip has no counter called {n}.")
    if every and every[0] in FIXED:
        raise Unavailable("Sampling on cycles or instructions hangs the recorder. Sample on time instead.")
    if not fits(names):
        raise Unavailable("These events can't be counted together.")
    key = hashlib.sha256(repr((tuple(names), micros, every, build, 1)).encode()).hexdigest()[:16]
    out = CACHE / f"{key}.instrdst"
    if (out / "Contents").exists():
        return out
    CACHE.mkdir(parents=True, exist_ok=True)
    listed = "".join(f"<string>{n}</string>" for n in names)
    schema = "kdebug-counters-with-pmi-sample" if every else "kdebug-counters-with-time-sample"
    how = (f"<attribute><name>pmi-event</name><string>{every[0]}</string></attribute><attribute><name>pmi-threshold</name><integer>{every[1]}</integer></attribute>"
           if every else f"<attribute><name>sample-rate-micro-seconds</name><integer>{micros}</integer></attribute>")
    text = f"""<?xml version="1.0" encoding="UTF-8"?>
<package><id>local.perf.k{key}</id><title>Perf {key}</title><owner><name>local</name></owner>
<import-schema>{schema}</import-schema>
<instrument><id>local.perf.k{key}.i</id><title>Perf{key}</title><category>CPU</category><purpose>Counters</purpose><icon>Generic</icon>
<create-table><id>samples</id><schema-ref>{schema}</schema-ref>{how}
<attribute><name>target</name><string>SINGLE</string></attribute>
<attribute><name>callstack</name><string>user</string></attribute>
{f'<attribute><name>pmc-events</name><array>{listed}</array></attribute>' if names else ''}</create-table>
<list><title>Samples</title><table-ref>samples</table-ref><column>time</column></list></instrument></package>"""
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        (Path(tmp) / "p.instrpkg").write_text(text)
        got = subprocess.run([str(dev / "usr/bin/instrumentbuilder"), "-i", f"{tmp}/p.instrpkg", "-o", f"{tmp}/p.instrdst", "-L", str(packages), "-l", "ktrace"],
                             capture_output=True, text=True, timeout=60)
        if not (Path(tmp) / "p.instrdst/Contents").exists():
            raise Unavailable("Xcode couldn't build the counter instrument: " + (got.stderr + got.stdout).strip()[-300:])
        try:
            os.replace(f"{tmp}/p.instrdst", out)
        except OSError:                     # somebody else built it meanwhile
            if not (out / "Contents").exists():
                raise
    return out


@dataclass
class Sample:
    t: int                  # nanoseconds from the start of the recording
    tid: int
    thread: str
    core: int
    pcore: bool
    pc: int | None
    counts: tuple           # as the counters stood, one per event
    stack: tuple = ()


@dataclass
class Recording:
    names: tuple
    samples: list
    out: str                # what the program printed
    code: int | None
    started: float = 0.0    # wall-clock second the recording began, to the millisecond
    took: dict = field(default_factory=dict)

    def steps(self, micros=1000):
        """(earlier, later, {event: count}) for neighbouring samples of one thread that stayed on one core.

        The counters belong to the core. A gap of over 1.6 periods means the thread left it, and somebody else may have run."""
        last = {}
        for s in self.samples:
            p = last.get(s.core)
            last[s.core] = s
            if p and p.tid == s.tid and s.t - p.t < 1600 * micros and all(b >= a for a, b in zip(p.counts, s.counts)):
                yield p, s, dict(zip(self.names, (b - a for a, b in zip(p.counts, s.counts))))


def parse(data: bytes) -> list[Sample]:
    ids, out = {}, []

    def real(e):
        return ids.get(e.attrib["ref"]) if e is not None and "ref" in e.attrib else e
    for ev, e in ET.iterparse(io.BytesIO(data), events=("start", "end")):
        if ev == "start":
            if "id" in e.attrib:
                ids[e.attrib["id"]] = e
            continue
        if e.tag != "row":
            continue
        got = {}
        for c in e:
            if c.tag != "sentinel":
                got.setdefault(c.tag, real(c))
        core, thread, when = got.get("core"), got.get("thread"), got.get("sample-time")
        state = got.get("thread-state")
        if core is None or thread is None or when is None or state is not None and state.attrib.get("fmt") != "Running":
            continue
        pc, stack, bt = None, (), got.get("kperf-bt")
        if bt is not None:
            here = real(bt.find("text-address"))
            pc = int(here.text) if here is not None and here.text else None
            frames = real(bt.find("text-addresses"))
            stack = tuple(int(x) for x in (frames.text or "").split()) if frames is not None else ()
        pmc = got.get("pmc-events")
        out.append(Sample(int(when.text), int(real(thread.find("tid")).text), thread.attrib["fmt"].split("  0x")[0].strip(), int(core.text),
                          "P Core" in core.attrib["fmt"], pc, tuple(map(int, pmc.text.split())) if pmc is not None and pmc.text else (), stack))
    return out


def _stop(proc):
    """End a recorder that hangs, and what it launched. Only our own: they share its session."""
    for sig in (signal.SIGINT, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
            proc.wait(4)
            if sig == signal.SIGINT:
                os.killpg(proc.pid, signal.SIGKILL)
            return
        except ProcessLookupError:
            return
        except subprocess.TimeoutExpired:
            continue


def record(cmd, names=(), micros=1000, every=None, limit=20, cwd=None, ran=lambda: None) -> Recording:
    """Run a command under the counters. Always FIXED_CYCLES and FIXED_INSTRUCTIONS first when sampling on time.
    `ran` is called once the program has ended, before the recording is read."""
    names = tuple(names) if every else (*FIXED, *(n for n in names if n not in FIXED))
    inst = package(names, micros, every)
    schema = "kdebug-counters-with-pmi-sample" if every else "kdebug-counters-with-time-sample"
    tmp = tempfile.mkdtemp(prefix="perf-trace-")
    try:
        trace, t0 = f"{tmp}/r.trace", time.time()
        proc = subprocess.Popen(["/usr/bin/xctrace", "record", "--package", str(inst), "--instrument", f"Perf{inst.stem}", "--no-prompt", "--output", trace,
                                 "--time-limit", f"{limit}s", "--target-stdout", "-", "--launch", "--", *map(str, cmd)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=cwd, start_new_session=True)
        try:
            out, _ = proc.communicate(timeout=limit + 25)
        except subprocess.TimeoutExpired as err:
            _stop(proc)
            raise Unavailable("The recorder didn't finish in time.") from err
        except BaseException:
            _stop(proc)
            raise
        t1 = time.time()
        ran()
        text = out.decode(errors="replace")

        def export(*what):
            return subprocess.run(["/usr/bin/xctrace", "export", "--input", trace, *what], capture_output=True, timeout=60).stdout
        toc = export("--toc") if every is None and not names else b""
        data = export("--xpath", f'/trace-toc/run/data/table[@schema="{schema}"]')
        if b"<schema" not in data:
            raise Unavailable("The recording couldn't be read: " + text.strip()[-300:])
        took = {"recorder, with the run": round(t1 - t0, 2), "read the recording": round(time.time() - t1, 2)}
        code = re.search(rb'return-exit-status="(\d+)"', toc)
        lines = [x for x in text.splitlines() if not re.match(r"(Starting recording|Ctrl-C|Target app exited|Recording completed|Output file saved|Recording was stopped)", x)]
        return Recording(names, parse(data), "\n".join(lines), int(code[1]) if code else None, t0, took)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def totals(rec: Recording, keep=lambda a, b: True, micros=1000) -> Counter:
    """Everything counted over the steps `keep` accepts, with `ns` for the time they cover."""
    c = Counter()
    for a, b, d in rec.steps(micros):
        if keep(a, b):
            c.update(d)
            c["ns"] += b.t - a.t
            c["steps"] += 1
    return c
