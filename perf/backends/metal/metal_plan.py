"""What to run a kernel with when nobody said: how many threads, how large its buffers are and what is in them.

A kernel file doesn't say how it is started, so this is made up and the record says so. One rule for each kind of argument:
a whole number is the number of threads (in two dimensions the width, or the height when its name says so), a fraction is 0.5, a buffer of fractions holds
random values from 0 to 1, a buffer of whole numbers holds random numbers below the number of threads, so that they can be places in another buffer.
A buffer is as long as the kernel reaches, which the counting build measures.
"""
from __future__ import annotations

import re
import struct

import metal_air as A
import metal_run as R

MOST_BUFFER = 512 << 20
KINDS = {"float": "float", "half": "half", "uint": "int32", "int": "int32", "ushort": "int16", "short": "int16", "uchar": "int8", "char": "int8", "bool": "int8",
         "uint32_t": "int32", "int32_t": "int32", "ulong": "int32", "long": "int32"}
GRID = {1: (1 << 20, 1, 1), 2: (1024, 1024, 1), 3: (128, 128, 64)}
START = {1: (1024, 1, 1), 2: (32, 32, 1), 3: (16, 16, 4)}


class Refused(Exception):
    """Something the person can act on. The text says how."""


def plain(name):
    """(kind of value, lanes, size) of one of Metal's own types, or None for a struct."""
    m = re.match(r"(?:packed_)?([a-z_]+?(?:32_t)?)([234])?$", name or "")
    if name == "metal::_atomic" or (name or "").startswith("atomic"):
        return "atomic", 1, 4
    if not m or m[1] not in KINDS:
        return None
    return KINDS[m[1]], int(m[2] or 1), {"float": 4, "half": 2, "int32": 8 if m[1] in ("ulong", "long") else 4, "int16": 2, "int8": 1}[KINDS[m[1]]]


class Plan:
    def __init__(self, kernel, inputs=None, threads=None, tag=""):
        self.tag = tag                              # two kernels in one program keep their buffers apart
        self.k, self.inputs, self.used = kernel, dict(inputs or {}), {}
        self.dims = 1
        for a in kernel.arguments:
            if a["what"] in ("thread_position_in_grid", "threads_per_grid", "threadgroup_position_in_grid"):
                self.dims = max(self.dims, A.type_of(a["ir"])[1])
        self.most, self.least = list(GRID[self.dims]), list(START[self.dims])
        self.given = threads is not None
        if threads:
            if self.dims == 1:
                self.most = [threads, 1, 1]
            else:
                side = max(1, round(threads ** (1 / self.dims)))
                self.most = [side, side, side if self.dims == 3 else 1]
            self.least = [min(a, b) for a, b in zip(self.least, self.most)]
        self.grid, self.size = list(self.least), {}
        names = {a["name"] for a in kernel.arguments if a["what"] == "buffer"}
        for n in self.inputs:
            if n not in names:
                raise Refused(f"The kernel has no argument called {n}. It has: {', '.join(sorted(names))}.")
        self.buffers = [a for a in kernel.arguments if a["what"] == "buffer" and a["space"] in (A.DEVICE, A.CONSTANT) and not a["fixed"]]
        for a in self.buffers:
            if a["name"] in self.inputs and self.inputs[a["name"]] < 1:
                raise Refused(f"{a['name']} is a buffer, so its value is how many elements it has.")

    @property
    def threads(self):
        return self.grid[0] * self.grid[1] * self.grid[2]

    def group(self, most, width):
        """The threadgroup Metal's own examples use: as many threads as the pipeline allows."""
        if self.dims == 1:
            return [min(most, self.grid[0]), 1, 1]
        return [min(width, self.grid[0]), min(max(1, most // width), self.grid[1]), 1]

    def scalar(self, name, kind):
        if name in self.inputs:
            return self.inputs[name]
        if kind in ("float", "half"):
            return 0.5
        if self.dims == 1:
            return self.threads
        return self.grid[1] if re.search(r"height|rows|^h$|^ny$", name, re.I) else self.grid[2] if re.search(r"depth|^nz$", name, re.I) else self.grid[0]

    def value(self, a) -> bytes:
        """The bytes of an argument handed over by value."""
        kind, out = plain(a["type"]), bytearray(a["fixed"])
        fields = [(0, a["fixed"], 0, a["type"], a["name"])] if kind else a["fields"]
        for at, _, many, what, name in fields:
            p = plain(what)
            if not p or p[0] == "atomic":
                continue
            v = self.scalar(name, p[0])
            code = {"float": "f", "half": "e", "int32": "I" if p[2] == 4 else "Q", "int16": "H", "int8": "B"}[p[0]]
            v = float(v) if code in "fe" else int(v) % (1 << 8 * p[2])
            for j in range(max(1, many) * p[1]):
                if at + (j + 1) * p[2] <= len(out):
                    struct.pack_into("<" + code, out, at + j * p[2], v)
            self.used[name] = v
        return bytes(out)

    def fill(self, a) -> dict:
        p = plain(a["type"])
        below = max(2, self.threads)
        if p and p[0] == "atomic":
            return {"fill": "zero"}
        if p:
            return {"fill": p[0], "below": min(below, 1 << 8 * p[2]) if p[0] != "int32" else below, "seed": a["index"] + 1}
        rows = []
        for at, _, many, what, _ in a["fields"]:
            q = plain(what)
            if q and q[0] != "atomic":
                rows += [[at + j * q[2], q[0]] for j in range(max(1, many) * q[1])]
        return {"fill": "record", "fields": rows, "step": a["size"] or 4, "below": below, "seed": a["index"] + 1} if rows and len(rows) <= 64 else {"fill": "float", "seed": a["index"] + 1}

    def bytes_of(self, a) -> int:
        n = self.inputs.get(a["name"])
        want = int(n) * (a["size"] or 4) if n else max(self.threads * (a["size"] or 4), self.size.get(a["name"], 0))
        room = 4096
        while room < want:                          # a power of two, so that a mask can hold an address inside it
            room *= 2
        return room

    def place(self, host):
        """Makes the buffers for the grid as it is now."""
        for a in self.buffers:
            n = self.bytes_of(a)
            if n > MOST_BUFFER:
                raise Refused(f"{a['name']} would need {n >> 20} MB. Give smaller sizes, such as --set {a['name']}=1000000 or --threads 65536.")
            host.ask("buffer", id=f"{self.tag}b{a['index']}", bytes=n, **self.fill(a))

    def bind(self, masks=None, near=()) -> dict:
        """The arguments. `masks` maps an access's number to the bytes it may reach; the rest reach their whole buffer."""
        out = {}
        for a in self.k.arguments:
            if a["what"] != "buffer":
                continue
            if a["fixed"]:
                out[str(a["index"])] = R.raw(self.value(a))
            elif a["space"] in (A.DEVICE, A.CONSTANT):
                out[str(a["index"])] = {"buffer": f"{self.tag}b{a['index']}"}
        if masks is not None:
            rows = []
            for o in self.k.sites:
                a = self.k.base(o.pointer)
                full = self.bytes_of(a) if a else 1 << 62
                rows.append(min(full, masks.get(o.site, full)) - 1)
            rows += [1, 1]
            out[str(A.LIMITS)] = R.raw(struct.pack(f"<{len(rows)}Q", *rows))
        return out

    def groups(self) -> dict:
        """Threadgroup memory given from outside: 4 KB each, or what was asked for."""
        out = {}
        for a in self.k.arguments:
            if a["what"] == "buffer" and a["space"] == A.GROUP:
                n = int(self.inputs.get(a["name"], 4096 // (a["size"] or 4))) * (a["size"] or 4)
                out[str(a["index"])] = -(-n // 16) * 16
        return out

    def words(self) -> dict:
        """The inputs, for the record."""
        for a in self.k.arguments:
            if a["what"] == "buffer" and a["fixed"]:
                self.value(a)
        sizes = {a["name"]: self.bytes_of(a) // (a["size"] or 4) for a in self.buffers}
        return {**{"threads": " x ".join(str(x) for x in self.grid[:self.dims])}, **sizes, **self.used}
