"""The kernel's own list of what each thread did, through Xcode's xctrace: running, interrupted, pushed off its core, ready, or blocked.

No admin rights are needed. Only one recording can run on a Mac at a time, so any failure here means the answer is made without it.
Only the started process is asked for. The recording also names other programs that ran meanwhile: it stays in a temporary folder and is deleted,
and nothing but the rows of our own process is read from it.
"""
from __future__ import annotations

import hashlib
import os
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

from . import path as P
from . import records as R

CACHE = Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer")) / "whole"
NAME = "perfwhole"
PACKAGE = f"""<?xml version="1.0" encoding="UTF-8"?>
<package><id>local.{NAME}</id><title>{NAME}</title><owner><name>local</name></owner><import-schema>thread-state</import-schema><import-schema>virtual-memory</import-schema>
<instrument><id>local.{NAME}.i</id><title>{NAME}</title><category>CPU</category><purpose>What each thread did</purpose><icon>Generic</icon>
<create-table><id>states</id><schema-ref>thread-state</schema-ref><attribute><name>target-pid</name><string>SINGLE</string></attribute></create-table>
<create-table><id>faults</id><schema-ref>virtual-memory</schema-ref><attribute><name>target-pid</name><string>SINGLE</string></attribute></create-table>
<list><title>States</title><table-ref>states</table-ref><column>thread</column></list></instrument></package>"""


CHATTER = re.compile(r"\s*$|(Starting recording|Ctrl-C|Target app exited|Recording |Output file saved|Run issues|\* \[Error\])")


class No(Exception):
    """Why there is no recording, in a few words."""


def package() -> Path:
    try:
        dev = Path(subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True, text=True, timeout=10).stdout.strip())
        with open(dev.parent / "version.plist", "rb") as f:
            build = plistlib.load(f)["ProductBuildVersion"]
    except (OSError, subprocess.TimeoutExpired, KeyError, ValueError) as err:
        raise No("it needs the full Xcode") from err
    packages, tool = dev.parent / "Applications/Instruments.app/Contents/Packages", dev / "usr/bin/instrumentbuilder"
    if not tool.exists() or not packages.exists():
        raise No("it needs the full Xcode")
    out = CACHE / f"{NAME}-{hashlib.sha256((PACKAGE + build).encode()).hexdigest()[:12]}.instrdst"
    if (out / "Contents").exists():
        return out
    CACHE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        (Path(tmp) / "p.instrpkg").write_text(PACKAGE)
        subprocess.run([str(tool), "-i", f"{tmp}/p.instrpkg", "-o", f"{tmp}/p.instrdst", "-L", str(packages), "-l", "ktrace", "-l", "SystemTrace"], capture_output=True, timeout=60)
        if not (Path(tmp) / "p.instrdst/Contents").exists():
            raise No("Xcode couldn't build the instrument")
        try:
            os.replace(f"{tmp}/p.instrdst", out)
        except OSError as err:
            if not (out / "Contents").exists():
                raise No("Xcode couldn't build the instrument") from err
    return out


def stop(proc):
    """End our own recorder and what it launched: they share a session of their own."""
    for sig in (signal.SIGINT, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
            proc.wait(5)
        except ProcessLookupError:
            return
        except subprocess.TimeoutExpired:
            continue


def busy() -> bool:
    """Is somebody else recording? A second recording can spoil the first."""
    got = subprocess.run(["/usr/bin/pgrep", "-f", "xctrace record"], capture_output=True, text=True, timeout=10).stdout
    return bool(got.strip())


def record(starter, library, command, logs, tmp, limit, with_faults, env):
    """(States, '') or (None, why not). `logs` holds what the program wrote if it was started at all."""
    try:
        if busy():
            raise No("another recording was running, and only one can run at a time")
        inst = package()
        trace = tmp / "r.trace"
        proc = subprocess.Popen(["/usr/bin/xctrace", "record", "--package", str(inst), "--instrument", NAME, "--no-prompt", "--output", str(trace), "--time-limit", f"{limit}s",
                                 "--target-stdout", "-", *(x for k in ("PERF_WHOLE_DIR", "NODE_OPTIONS") for x in ("--env", f"{k}={env[k]}")), "--launch", "--", str(starter), "watched", str(tmp / "watched"), str(library),
                                 *map(str, command)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            said, _ = proc.communicate(timeout=limit + 60)
        except subprocess.TimeoutExpired:
            stop(proc)
            raise No("the recorder didn't stop") from None
        except BaseException:
            stop(proc)
            raise
        said = said.decode(errors="replace")
        if "Error" in said and not re.search(r"Recording completed", said):
            raise No("another recording was running, or macOS refused: only one can run at a time")
        print("\n".join(x for x in said.splitlines() if not CHATTER.match(x)), file=sys.stderr)
        for table in ("thread-state", "virtual-memory") if with_faults else ("thread-state",):
            got = subprocess.run(["/usr/bin/xctrace", "export", "--input", str(trace), "--xpath", f'/trace-toc/run/data/table[@schema="{table}"]', "--output", str(tmp / f"{table}.xml")],
                                 capture_output=True, timeout=300)
            if got.returncode or not (tmp / f"{table}.xml").exists():
                raise No("the recording couldn't be read")
        shutil.rmtree(trace, ignore_errors=True)
        states = read(tmp / "thread-state.xml", (tmp / "watched").read_text().split("\n"))
        if with_faults:
            for tid, a, b, got in rows_of(tmp / "virtual-memory.xml", states.pid):
                states.faults[tid].append((a + states.shift, b + states.shift, got["vm-op"].attrib["fmt"], int(got["address"].text) if "address" in got else 0))
            for rows in states.faults.values():
                rows.sort()
        return states, ""
    except No as err:
        return None, str(err)
    except (OSError, subprocess.SubprocessError) as err:
        return None, f"{type(err).__name__}"


def rows_of(xml, pid):
    """(thread, start, end, the row's cells) for every row of one process, in seconds of the recording."""
    ids = {}

    def real(e):
        return ids.get(e.attrib["ref"], e) if "ref" in e.attrib else e
    for _, e in ET.iterparse(xml, events=("end",)):
        if "id" in e.attrib:
            ids[e.attrib["id"]] = e
        if e.tag != "row":
            continue
        got = {c.tag: real(c) for c in e}
        thread = got.get("thread")
        if thread is not None and "duration" in got:
            process = thread.find("process")
            if process is not None and f"({pid})" in real(process).attrib.get("fmt", ""):
                a = int(got["start-time"].text) * 1e-9
                yield int(real(thread.find("tid")).text), a, a + int(got["duration"].text) * 1e-9, got


def read(xml, lines) -> P.States:
    """What each thread did, on the Mac's clock. The starter's five sleeps say how far the recording's clock is from it."""
    rows, cores = defaultdict(list), defaultdict(list)
    pid = next(int(x.split()[1]) for x in lines if x.startswith("pid "))
    tid0 = next(int(x.split()[1]) for x in lines if x.startswith("tid "))
    sleeps = [(int(x.split()[1]) * R.TICK, int(x.split()[2]) * R.TICK) for x in lines if x.startswith("sleep ")]
    for tid, a, b, got in rows_of(xml, pid):
        if "thread-state" in got:
            rows[tid].append((a, b, got["thread-state"].attrib["fmt"]))
            if "core" in got:
                cores[tid].append((a, got["core"].attrib["fmt"]))
    blocked = sorted(x for x in rows.get(tid0, ()) if x[2] == "Blocked" and x[1] - x[0] > 0.0025)
    if len(blocked) < 5 or len(sleeps) != 5:
        raise No("its clock couldn't be lined up with ours")
    # each block begins a moment after the sleep was asked for: the smallest difference is the nearest to the truth
    shift = max(s[0] - b[0] for s, b in zip(sleeps, blocked[:5]))
    states = P.States({t: sorted((a + shift, b + shift, s) for a, b, s in v) for t, v in rows.items()})
    states.cores = {t: sorted((a + shift, c) for a, c in v) for t, v in cores.items()}
    states.pid, states.shift, states.faults = pid, shift, defaultdict(list)
    return states
