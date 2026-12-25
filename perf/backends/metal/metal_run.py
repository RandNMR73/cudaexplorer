"""Builds kernels with Apple's documented tools and runs them on this Mac's GPU through metal_host.m."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import select
import struct
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer")) / "metal"


class Unavailable(Exception):
    """It can't be done here, and the text says why."""


def _tool(command, timeout=60, **more):
    try:
        return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", timeout=timeout, **more)
    except FileNotFoundError as err:
        raise Unavailable(f"There is no {command[0]} here.") from err
    except subprocess.TimeoutExpired as err:
        raise Unavailable(f"{Path(command[0]).name} didn't finish in {timeout} s.") from err


@lru_cache(None)
def xcode() -> dict:
    """The environment that picks an Xcode whose Metal compiler runs: the one chosen with xcode-select, else another in /Applications.

    From Xcode 26 on the compiler is a separate download, and without it `xcrun -f metal` still names a file. So the compiler is asked for its version.
    Another Xcode is chosen for this process alone, with DEVELOPER_DIR; nothing on the Mac is changed.
    """
    said = ""
    folders = [None] + sorted(str(f) for f in Path("/Applications").glob("Xcode*.app/Contents/Developer"))
    for folder in folders:
        env = {**os.environ, **({"DEVELOPER_DIR": folder} if folder else {})}
        try:
            r = subprocess.run(["xcrun", "-sdk", "macosx", "metal", "--version"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if not r.returncode and "Apple metal version" in r.stdout:
            return env
        said = said or r.stderr.strip()
    if "Metal Toolchain" in said:
        raise Unavailable("Xcode is here without its Metal compiler, which is a separate download: xcodebuild -downloadComponent MetalToolchain")
    raise Unavailable("Apple's Metal compiler isn't here. It comes with Xcode; the command line tools alone don't have it.")


@lru_cache(None)
def find(tool) -> str:
    """Where Xcode keeps a tool."""
    r = _tool(["xcrun", "-sdk", "macosx", "-f", tool], env=xcode())
    if r.returncode or not r.stdout.strip():
        raise Unavailable(f"Xcode's {tool} isn't here. The command line tools alone don't have it.")
    return r.stdout.strip()


@lru_cache(None)
def version() -> str:
    return _tool([find("metal"), "--version"]).stdout.splitlines()[0]


@lru_cache(None)
def sdk() -> str:
    return _tool(["xcrun", "-sdk", "macosx", "--show-sdk-path"], env=xcode()).stdout.strip()


def built(source, name, *flags) -> Path:
    """A small Objective-C program or library of this folder, built once for each version of its source."""
    code = (HERE / source).read_bytes()
    out = CACHE / f"{name}-{hashlib.sha256(code + repr(flags).encode()).hexdigest()[:16]}"
    if not out.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        part = out.with_suffix(f".{os.getpid()}")
        r = _tool([find("clang"), "-O2", "-fobjc-arc", "-isysroot", sdk(), "-mmacosx-version-min=14.0", *flags, "-framework", "Metal", "-framework", "Foundation", str(HERE / source), "-o", str(part)])
        if r.returncode:
            raise Unavailable(f"{source} didn't build: {r.stderr.strip()[:400]}")
        part.replace(out)
    return out


def air(path, flags=()) -> str:
    """The kernel file as AIR text, with the line each instruction came from."""
    path = Path(path).resolve()
    r = _tool([find("metal"), "-S", "-emit-llvm", "-gline-tables-only", *flags, str(path), "-o", "-"], cwd=path.parent)
    if r.returncode:
        raise Unavailable("The kernel doesn't compile:\n" + r.stderr.strip()[:2000])
    return r.stdout


def library(text, folder, name) -> Path:
    """A .metallib made from AIR text."""
    ll, obj, lib = (Path(folder) / f"{name}.{x}" for x in ("ll", "air", "metallib"))
    ll.write_text(text, encoding="utf-8")
    for command in ([find("metal"), "-c", str(ll), "-o", str(obj)], [find("metallib"), str(obj), "-o", str(lib)]):
        r = _tool(command)
        if r.returncode:
            raise Unavailable(f"Apple's compiler refused the rewritten kernel ({name}): {r.stderr.strip()[:600]}")
    return lib


class Failed(Exception):
    """The GPU or Metal said no. `code` is Metal's own for a command buffer, or None."""
    def __init__(self, text, code=None):
        super().__init__(text)
        self.code = code


class Host:
    """The program that talks to Metal, kept open for a whole answer. Use it with `with`."""

    def __init__(self):
        self.err = tempfile.TemporaryFile()
        self.p = subprocess.Popen([str(built("metal_host.m", "host"))], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err)

    def ask(self, do, timeout=60, **q) -> dict:
        self.p.stdin.write(json.dumps({"do": do, **q}).encode() + b"\n")
        self.p.stdin.flush()
        if not select.select([self.p.stdout], [], [], timeout)[0]:
            self.p.kill()
            raise Failed(f"The GPU didn't answer in {timeout} s, so the run was stopped.")
        line = self.p.stdout.readline()
        if not line:
            raise Failed("The program that talks to Metal stopped.")
        got = json.loads(line)
        if "error" in got:
            raise Failed(got["error"], got.get("code"))
        return got

    def run(self, runs, samples=1, limit=0.3, budget=5.0, reference=None, warm=0.0):
        """{run id: [Sample]} and why it stopped early, if it did."""
        more = {"reference": reference, "warm": warm} if reference else {}
        got = self.ask("run", timeout=budget + 30, runs=runs, samples=samples, limit=limit, budget=budget, **more)
        return {k: [Sample(*s) for s in v] for k, v in got["samples"].items()}, got.get("stopped")

    def words(self, name, n) -> tuple:
        data = base64.b64decode(self.ask("read", id=name, bytes=4 * n)["bytes"])
        return struct.unpack(f"<{len(data) // 4}I", data)

    def close(self):
        if self.p.poll() is None:
            self.p.stdin.close()
            try:
                self.p.wait(5)
            except subprocess.TimeoutExpired:
                self.p.kill()
        self.p.stdout.close()
        self.err.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class Sample:
    """One command buffer, in seconds: on the GPU; building it; handing it over; from there to the GPU's start; from the GPU's end until the program knew;
    how long the reference took around it, which gives the clock."""
    __slots__ = ("gpu", "encode", "commit", "queue", "notify", "ref", "at")

    def __init__(self, gpu, encode, commit, queue, notify, ref, at):
        self.gpu, self.encode, self.commit, self.queue, self.notify, self.ref, self.at = gpu, encode, commit, queue, notify, ref, at


def raw(data) -> dict:
    """A small argument handed over by value."""
    return {"bytes": base64.b64encode(data).decode()}


@lru_cache(None)
def clocks() -> dict:
    """{GPU performance state: hertz} from the power manager's own table. Private: `voltage-states9` is not documented, and another chip may name it differently."""
    r = _tool(["ioreg", "-r", "-w0", "-k", "voltage-states9", "-d", "1"])
    import re
    m = re.search(r'"voltage-states9" = <([0-9a-f]+)>', r.stdout)
    if not m:
        return {}
    words = struct.unpack(f"<{len(m[1]) // 8}I", bytes.fromhex(m[1]))
    table = [f for f in words[::2] if f]
    return {f"P{i}": f for i, f in enumerate(table, 1)} if table and max(table) > 1e8 else {}


@lru_cache(None)
def cores() -> int | None:
    r = _tool(["ioreg", "-r", "-w0", "-c", "AGXAccelerator", "-d", "1", "-k", "gpu-core-count"])
    import re
    m = re.search(r'"gpu-core-count" = (\d+)', r.stdout)
    return int(m[1]) if m else None


class Meter:
    """What macOS counts about the whole GPU between two readings: joules, and the clock while it was on. Its own programs and the screen are in it."""

    def __init__(self):
        import sys
        if str(HERE.parents[1]) not in sys.path:
            sys.path.insert(0, str(HERE.parents[1]))
        import ioreport
        self.io, self.reader, self.why = ioreport, None, ""
        try:
            self.reader = ioreport.Reader(("Energy Model", "GPU Stats"))
        except ioreport.Unavailable as err:
            self.why = str(err)

    def read(self):
        return self.reader.read() if self.reader else None

    def between(self, a, b) -> dict:
        """{"seconds", "joules", "on": the part of the time the GPU was on, "hz": its mean clock while on, "held": reasons for a lower clock}; None for what isn't known."""
        if not a or not b:
            return {"seconds": None, "joules": None, "on": None, "hz": None, "held": None}
        got = self.io.since(a, b)
        find = {k[2]: v for k, v in got.items() if k[0] == "Energy Model" or k[1] in ("GPU Performance States", "PMU Loop Lost Performance Reason Code States")}
        states, table = find.get("GPUPH", {}).get("states", {}), clocks()
        on = {k: v for k, v in states.items() if k != "OFF"}
        ticks, whole = sum(on.values()), sum(states.values())
        known = ticks and all(k in table for k, v in on.items() if v)
        why = find.get("PMU_RC", {}).get("states")
        return {"seconds": b["at"] - a["at"], "joules": find.get("GPU Energy", {}).get("joules"), "on": ticks / whole if whole else None,
                "hz": sum(table[k] * v for k, v in on.items() if v) / ticks if known else None,
                "held": [k for k, v in why.items() if v and k not in ("NONE", "INVALID")] if why else None}

    def close(self):
        if self.reader:
            self.reader.close()
