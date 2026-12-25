"""Turns addresses and Python code into function names and source lines."""
from __future__ import annotations

import ctypes
import functools
import os
import re
import subprocess
from bisect import bisect_right

from . import golines

SYSTEM = ("/usr/lib/", "/System/", "/Library/Apple/")
LIBRARY_CODE = re.compile(r"/rustc/|/\.cargo/|/rustlib/|/lib/python3|/Python3?\.framework/|/site-packages/|^<|/node_modules/|/Xcode[^/]*\.app/|/CommandLineTools/|/go/src/|/pkg/mod/|^node:|^/usr/|/Cellar/|/perf_label\.(h|py|rs)$|/PerfLabel\.swift$|/Tracy\.hpp$")


BASE = 0x100000000


class DlInfo(ctypes.Structure):
    _fields_ = [("file", ctypes.c_char_p), ("base", ctypes.c_void_p), ("name", ctypes.c_char_p), ("at", ctypes.c_void_p)]


_c = ctypes.CDLL(None)
_c.dladdr.argtypes = [ctypes.c_void_p, ctypes.POINTER(DlInfo)]


@functools.lru_cache(None)
def _load(path):
    try:                                # only Apple's own libraries, which every program shares at the same address until a restart
        return bool(ctypes.CDLL(path))
    except OSError:
        return False


class Names:
    """For one process image. `add` everything first, then `resolve` them all at once: atos is slow to start."""

    def __init__(self, process):
        self.images = sorted(process.images)
        self.bases = [i[0] for i in self.images]
        self.codes, self.program, self.go = process.codes, process.program, False
        self.want, self.known = {}, {}

    def image(self, pc):
        i = bisect_right(self.bases, pc) - 1
        return self.images[i] if i >= 0 else (0, "")

    def add(self, stack):
        for pc in stack[0]:
            if pc not in self.known:
                base, path = self.image(pc)
                self.known[pc] = [("", "", 0)]
                if path.startswith(SYSTEM):
                    self.known[pc] = [(self._system(pc, path), "", 0)]
                elif path:
                    self.want.setdefault((base, path), []).append(pc)

    @staticmethod
    def _system(pc, path):
        _load(path)
        d = DlInfo()
        if _c.dladdr(pc, ctypes.byref(d)) and d.name and d.file and d.file.decode() == path:
            return d.name.decode("utf-8", "replace").lstrip("_")
        return ""

    @staticmethod
    def resolve(all_names):
        """Ask atos once for each file, whichever processes it was loaded in."""
        want = {}
        for n in all_names:
            for (base, path), pcs in n.want.items():
                want.setdefault(path, set()).update(pc - base for pc in pcs)
        for path, offsets in want.items():
            offsets = sorted(offsets)
            got = golines.lines(path, offsets)
            go = bool(got)
            if not got and os.path.exists(path):
                got = Names._atos(path, offsets)
                Names._no_line(path, got)
            for n in all_names:
                for (base, p), pcs in n.want.items():
                    if p == path:
                        n.go = n.go or go
                        n.known.update((pc, got.get(pc - base) or [("", "", 0)]) for pc in pcs)
        for n in all_names:
            n.want = {}

    @staticmethod
    def _atos(path, offsets) -> dict:
        got = {}
        for i in range(0, len(offsets), 1500):
            some = offsets[i:i + 1500]
            try:
                out = subprocess.run(["/usr/bin/atos", "-i", "-d", "\x1f", "-fullPath", "-o", path, "-l", hex(BASE), *(hex(BASE + x) for x in some)], capture_output=True,
                                     text=True, timeout=60).stdout
            except (OSError, subprocess.TimeoutExpired):
                break
            for x, frames in zip(some, out.split("\x1f")):      # with -i: a line for each inlined frame, and the mark after each address
                got[x] = [Names._one(f) for f in frames.splitlines() if f]
        return Names._rust(got)

    @staticmethod
    def _rust(got) -> dict:
        """atos reads C++'s and Swift's coded names, and Rust's old ones, but not the ones a newer Rust writes (_RNv...)."""
        coded = sorted({f[0] for frames in got.values() for f in frames if re.match(r"_R[A-Z]", f[0])})
        if not coded:
            return got
        try:
            read = subprocess.run(["/usr/bin/c++filt"], input="".join(f"_{n}\n" for n in coded), capture_output=True, text=True, timeout=60).stdout.splitlines()
        except (OSError, subprocess.TimeoutExpired):
            return got
        plain = dict(zip(coded, read)) if len(read) == len(coded) else {}
        return {x: [(plain.get(f[0], f[0]), *f[1:]) for f in frames] for x, frames in got.items()}

    @staticmethod
    def _no_line(path, got):
        """An instruction the compiler made up itself, such as one that loads a constant, has a file and line 0. It counts for the nearest line of
        its function, the one before it first: without a line its time would go to the caller's."""
        none = [x for x, frames in got.items() if frames and frames[0][1] and not frames[0][2]]
        near = [4 * k for k in range(-1, -9, -1)] + [4 * k for k in range(1, 9)]
        beside = Names._atos(path, sorted({x + d for x in none for d in near if x + d >= 0})) if none else {}
        for x in none:
            got[x] = next((f for d in near if (f := beside.get(x + d)) and f[0][2] and f[-1][0] == got[x][-1][0]), got[x])

    @staticmethod
    def _one(text):
        m = re.match(r"(.*?) \(in [^)]*\)(?: \((.*):(\d+)\))?", text)
        return (m[1], m[2] or "", int(m[3] or 0)) if m else ("", "", 0)

    def functions(self, stack):
        """Every function name of the native part, the innermost first."""
        return [f[0] for pc in stack[0] for f in self.known.get(pc, ()) if f[0]]

    def leaf(self, stack):
        """(image path, function) where the thread was."""
        if not stack[0]:
            return "", ""
        pc = stack[0][0]
        return self.image(pc)[1], self.known.get(pc, [("", "", 0)])[0][0]

    def line(self, stack):
        """The innermost line of the person's own code: (file, line, function), or None."""
        for code, offset in stack[1]:
            c = self.codes.get(code)
            if c and not LIBRARY_CODE.search(c[0]):
                file = os.path.abspath(c[0])
                if c[0].startswith("/") or os.path.isfile(file):        # a function made by Python itself names no file
                    return file, python_line(c, offset), c[1]
        if stack[1]:
            return None
        for pc in stack[0]:
            for name, file, line in self.known.get(pc, ()):
                if file.startswith("/") and line and not LIBRARY_CODE.search(file):
                    return file, line, name
        return None


@functools.lru_cache(200_000)
def python_line(code, offset):
    """The line at a place in a Python code object. (Objects/locations.md in CPython; before 3.10, Objects/lnotab_notes.txt.)"""
    _, _, line, table, version = code
    if version == 9:
        at = 0
        for i in range(0, len(table) - 1, 2):
            at += table[i]
            if at > offset:
                break
            line += table[i + 1] - 256 * (table[i + 1] > 127)
        return line
    i, at, unit = 0, 0, offset // 2

    def number():
        nonlocal i
        v = shift = 0
        while True:
            b = table[i]
            i += 1
            v |= (b & 63) << shift
            shift += 6
            if not b & 64:
                return v
    try:
        while i < len(table):
            head = table[i]
            i += 1
            kind, size = head >> 3 & 15, (head & 7) + 1
            if kind == 14 or kind == 13:
                v = number()
                line += -(v >> 1) if v & 1 else v >> 1
                if kind == 14:
                    number(), number(), number()
            elif 10 <= kind <= 12:
                line += kind - 10
                i += 2
            elif kind < 10:
                i += 1
            at += size
            if unit < at:
                break
    except IndexError:
        pass
    return line
