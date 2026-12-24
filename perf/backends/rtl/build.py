"""Builds a design with Verilator, once for each version of its source, and runs programs on it.

Everything is kept in ~/.cache/kernel-explorer/rtl (or $KERNEL_EXPLORER_HOME/rtl): designs/ for downloaded source, built/ for simulators,
runs/ for the newest recordings.
"""
from __future__ import annotations

import array
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOBS = int(os.environ.get("KERNEL_EXPLORER_JOBS") or min(4, os.cpu_count() or 1))
KEEP_RUNS, KEEP_BUILT = 12, 40             # a simulator is about 1 MB, and a sweep needs one for each value


class Unavailable(RuntimeError):
    """Something is not installed or not fetched. The text says what to do."""


class Failed(RuntimeError):
    """A build or a run that didn't work, with what the tool said."""


def home() -> Path:
    return Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer")) / "rtl"


def verilator() -> str:
    found = shutil.which("verilator") or next((p for p in ("/opt/homebrew/bin/verilator", "/usr/local/bin/verilator") if os.access(p, os.X_OK)), None)
    if not found:
        raise Unavailable("Verilator isn't installed. It turns a hardware design into a program: brew install verilator, or apt install verilator (5.0 or later).")
    return found


@lru_cache(1)
def version() -> str:
    said = subprocess.run([verilator(), "--version"], capture_output=True, text=True, timeout=30).stdout
    got = re.search(r"Verilator (\d+)\.(\d+)", said)
    if not got or int(got[1]) < 5:
        raise Unavailable(f"This needs Verilator 5 or later, not {said.strip() or 'an unknown version'}.")
    return got[0]


def source_root(d) -> Path:
    """Where a design's own source is: its folder, or the copy that `fetch` made."""
    got = d.get("SOURCE").get("fetch")
    return home() / "designs" / f"{plain(d.base)}-{got['commit'][:12]}" if got else d.folder


def fetched(d) -> bool:
    return not d.get("SOURCE").get("fetch") or (source_root(d) / ".fetched").exists()


def fetch(d, say=print) -> Path:
    """Get the parts of a design's repository it needs, at the commit it names. Only ever run when a person or an agent asks."""
    want, root = d.get("SOURCE").get("fetch"), source_root(d)
    if fetched(d):
        return root
    root.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{plain(d.base)}-", dir=root.parent))

    def git(*args, cwd=tmp):
        got = subprocess.run(["git", "-c", "advice.detachedHead=false", *args], cwd=cwd, capture_output=True, text=True, timeout=900,
                             env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        if got.returncode:
            raise Failed(f"git {args[0]} failed: {got.stderr.strip()[-400:]}")
    try:
        say(f"Fetching {want['url']} at {want['commit'][:12]}: {', '.join(want['paths'])}")
        git("init", "-q")
        git("remote", "add", "origin", want["url"])
        git("config", "remote.origin.promisor", "true")
        git("config", "remote.origin.partialclonefilter", "blob:none")
        git("sparse-checkout", "set", "--no-cone", *want["paths"])
        git("fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", want["commit"])
        git("checkout", "-q", "FETCH_HEAD")
        if hasattr(d.module, "prepare"):
            d.module.prepare(tmp)
        shutil.rmtree(tmp / ".git")
        (tmp / ".fetched").write_text(want["commit"] + "\n")
        os.replace(tmp, root)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return root


def flags(d, target) -> list[str]:
    at = {"src": str(source_root(d)), "here": str(d.folder)}
    return [re.sub(r"\{(src|here)\}", lambda m: at[m[1]], f) for f in d.get("VERILATOR", []) + d.get("TARGETS")[target]["flags"]]


def plain(name) -> str:
    """A design's name as part of a file name: one from another folder has a path, and one with other settings has them."""
    return re.sub(r"[^\w.-]+", "_", name)[-80:]


def readable(d) -> str:
    return "`verilator_config\n" + "".join(f'public_flat_rw -module "{m}" -var "*"\n' for m in d.get("READABLE"))


def verilate(d, target, vlt) -> list[str]:
    """What Verilator is told about a design, for a simulator and for its trees alike."""
    return ["-O3", "--top-module", d.get("TOP"), "--prefix", "Vtop", "-Wno-fatal", "-Wno-lint", "-Wno-style", "--no-timing", f"-I{d.folder}", *flags(d, target), str(vlt),
            *map(str, d.source_files())]


def digest(d, target) -> str:
    h = hashlib.sha256()
    for part in (version(), d.get("TOP"), d.get("CLOCK"), d.get("RESET"), str(d.get("RESET_LOW")), d.get("DONE"), json.dumps(d.get("READABLE")),
                 json.dumps(d.get("VERILATOR", []) + d.get("TARGETS")[target]["flags"]), json.dumps(d.get("SOURCE"))):
        h.update(part.encode() + b"\0")
    for f in sorted([HERE / "harness.cpp", *(p for p in d.folder.rglob("*") if p.suffix in (".sv", ".svh", ".v", ".vh", ".vlt"))]):
        h.update(f.name.encode() + f.read_bytes())
    return h.hexdigest()[:16]


@contextlib.contextmanager
def held(path):
    """One process at a time builds one thing; the others wait and find it done."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def built(d, target) -> Path | None:
    p = home() / "built" / f"{plain(d.name)}-{digest(d, target)}" / "sim"
    return p if p.exists() else None


def build(d, target, say=lambda s: print(s, file=sys.stderr, flush=True)) -> dict:
    """{sim, seconds, fresh}: the simulator for this design, built if its source changed."""
    if not fetched(d):
        raise Unavailable(f"{d.get('TITLE')}'s source isn't here yet. Get it with: python3 explorer.py rtl setup {d.base}")
    here = home() / "built" / f"{plain(d.name)}-{digest(d, target)}"
    note = here / "built.json"
    if note.exists():
        os.utime(here)
        return {**json.loads(note.read_text()), "sim": here / "sim", "fresh": False}
    with held(home() / "built" / f".{here.name}.lock"):
        if note.exists():
            return {**json.loads(note.read_text()), "sim": here / "sim", "fresh": False}
        say(f"Building {d.get('TITLE')} with {version()}. This happens once for each version of its source.")
        tmp = Path(tempfile.mkdtemp(prefix=f".{plain(d.name)}-", dir=here.parent))
        try:
            t0 = time.perf_counter()
            (tmp / "readable.vlt").write_text(readable(d))
            cflags = f"-std=c++17 -O2 -DCLK={d.get('CLOCK')} -DRST={d.get('RESET')} -DRST_ON={int(not d.get('RESET_LOW', False))} -DDONE={d.get('DONE')}"
            cmd = [verilator(), "--cc", "--exe", "--build", "-j", str(JOBS), "-Mdir", str(tmp / "obj"), "-CFLAGS", cflags, "-o", str(tmp / "sim"),
                   *verilate(d, target, tmp / "readable.vlt"), str(HERE / "harness.cpp")]
            got = subprocess.run(cmd, capture_output=True, text=True, timeout=3600, cwd=tmp)
            if got.returncode or not (tmp / "sim").exists():
                lines = [s for s in (got.stderr + got.stdout).splitlines() if "%Error" in s or "error:" in s] or (got.stderr + got.stdout).splitlines()[-12:]
                raise Failed(f"Verilator could not build {d.name}:\n" + "\n".join(lines[:12]))
            shutil.rmtree(tmp / "obj")
            seconds = round(time.perf_counter() - t0, 1)
            (tmp / "built.json").write_text(json.dumps({"seconds": seconds, "with": version(), "when": time.time()}))
            shutil.rmtree(here, ignore_errors=True)
            os.replace(tmp, here)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
    trim(home() / "built", KEEP_BUILT)
    return {"sim": here / "sim", "seconds": seconds, "fresh": True}


def trim(folder, keep):
    old = sorted((p for p in folder.iterdir() if p.is_dir() and not p.name.startswith(".")), key=lambda p: p.stat().st_mtime, reverse=True)[keep:]
    for p in old:
        shutil.rmtree(p, ignore_errors=True)


def words(values) -> bytes:
    a = array.array("I", values)
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


def simulate(d, target, loaded, into, window=(0, 0), most=None) -> dict:
    """Run a loaded program. The record goes to into/record.bin; returns what the harness said, with the memories asked for under `dumps`."""
    sim = build(d, target)
    into.mkdir(parents=True, exist_ok=True)
    plan = [f"reset {d.get('RESET_CYCLES', 4)}", f"max {most or d.get('MAX_CYCLES', 1_000_000)}", f"from {window[0]}", f"to {window[1]}", f"after {d.get('DRAIN_CYCLES', 0)}"]
    with tempfile.TemporaryDirectory(dir=into) as tmp:
        for i, (path, values) in enumerate(loaded["memories"].items()):
            file = Path(tmp) / f"load{i}"
            file.write_bytes(values if isinstance(values, bytes) else words(values))
            plan.append(f"load {path} {file}")
        plan += [f"{'window' if s['window'] else 'watch'} {i} {s['path']}" for i, s in enumerate(d.sites) if not s["window"] or window[1] > window[0]]
        plan += [f"dump {p} {Path(tmp) / f'dump{i}'}" for i, p in enumerate(loaded.get("check", []))]
        (Path(tmp) / "plan").write_text("\n".join(plan) + "\n")
        try:
            got = subprocess.run([str(sim["sim"]), str(Path(tmp) / "plan"), str(into / "record.bin")], capture_output=True, text=True, timeout=600)
        except subprocess.TimeoutExpired as err:
            raise Failed("The simulation ran for 10 minutes and was stopped. Use a smaller input.") from err
        try:
            said = json.loads(got.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            raise Failed(f"The simulator stopped with code {got.returncode}: {(got.stderr or got.stdout).strip()[-400:]}") from None
        if said.get("missing"):
            raise Failed(f"{d.folder / 'design.py'} names signals the design doesn't have: {', '.join(said['missing'][:8])}. "
                         "Check the path, and that the module is in READABLE.")
        if said.get("error") or not said["wrote"]:
            raise Failed(said.get("error") or "The recording could not be written. Is the disk full?")
        said["dumps"] = {}
        for i, p in enumerate(loaded.get("check", [])):
            a = array.array("I")
            raw = (Path(tmp) / f"dump{i}").read_bytes()
            a.frombytes(raw + bytes(-len(raw) % 4))                     # a signal of a few bits is one byte
            if sys.byteorder == "big":
                a.byteswap()
            said["dumps"][p] = a
    said["printed"] = got.stdout.strip().splitlines()[:-1]
    said["build"] = {"seconds": sim["seconds"], "fresh": sim["fresh"]}
    return said
