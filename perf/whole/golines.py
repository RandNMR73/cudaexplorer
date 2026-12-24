"""The functions and lines of a Go program, from the table every Go program carries for its own stack traces, inlined calls included.

The table is Go's runtime/symtab.go, unchanged in shape since Go 1.20. An older or stripped program gives no lines.
"""
from __future__ import annotations

import struct
from bisect import bisect_right

BASE = 0x100000000
MAGIC = 0xFFFFFFF1


class Table:
    def __init__(self, data, at, text, funcs):
        self.d, self.text, self.funcs = data, text, funcs
        magic, self.quantum, _, count, _, _, names, units, files, pcs, lines = struct.unpack_from("<IxxBBQQQQQQQQ", data, at)
        if magic != MAGIC:
            raise ValueError("another shape")
        self.names, self.units, self.files, self.pcs, self.lines = (at + x for x in (names, units, files, pcs, lines))
        rows = struct.unpack_from(f"<{count * 2}I", data, self.lines)
        self.starts, self.where = rows[::2], rows[1::2]

    def text_at(self, i):
        return self.d[i:self.d.index(b"\0", i)].decode("utf-8", "replace")

    def number(self, i):
        v = shift = 0
        while True:
            b = self.d[i]
            i += 1
            v |= (b & 127) << shift
            shift += 7
            if b < 128:
                return v, i

    def value(self, table, target):
        """What one of a function's tables says at an offset in it, or -1."""
        if not table:
            return -1
        i, pc, v, first = self.pcs + table, 0, -1, True
        while True:
            d, i = self.number(i)
            if not d and not first:
                return -1
            v += -(d >> 1) - 1 if d & 1 else d >> 1
            d, i = self.number(i)
            pc += d * self.quantum
            if target < pc:
                return v
            first = False

    def frames(self, address):
        """[(function, file, line)], the innermost inlined call first."""
        k = bisect_right(self.starts, address - self.text) - 1
        if k < 0 or address < self.text:
            return []
        f = self.lines + self.where[k]
        entry, name, _, _, _, pcfile, pcline, tables, unit, _, _, _, _, datas = struct.unpack_from("<IiiIIIIIIiBBBB", self.d, f)
        table = struct.unpack_from(f"<{tables}I", self.d, f + 44)
        data = struct.unpack_from(f"<{datas}I", self.d, f + 44 + 4 * tables)
        tree = self.funcs + data[3] if datas > 3 and data[3] != 0xFFFFFFFF else None
        pc, out = address - self.text - entry, []
        for _ in range(40):
            inner = self.value(table[2], pc) if tables > 2 and tree else -1
            file, line = self.value(pcfile, pc), self.value(pcline, pc)
            place = struct.unpack_from("<I", self.d, self.units + 4 * (unit + file))[0] if file >= 0 else 0xFFFFFFFF
            own = name if inner < 0 else struct.unpack_from("<i", self.d, tree + 16 * inner + 4)[0]
            out.append((self.text_at(self.names + own), self.text_at(self.files + place) if place != 0xFFFFFFFF else "", max(line, 0)))
            if inner < 0:
                break
            pc = struct.unpack_from("<i", self.d, tree + 16 * inner + 8)[0]
        return out


def load(path):
    """The table of a program, or None when it isn't Go's or can't be read."""
    try:
        with open(path, "rb") as f:
            if b"__gopclntab" not in f.read(16384):
                return None
            f.seek(0)
            d = f.read()
        if struct.unpack_from("<I", d)[0] != 0xFEEDFACF:
            return None
        i, segments, table, symbols = 32, [], None, None
        for _ in range(struct.unpack_from("<I", d, 16)[0]):
            kind, size = struct.unpack_from("<II", d, i)
            if kind == 0x19:                            # LC_SEGMENT_64
                start, length, place = struct.unpack_from("<QQQ", d, i + 24)
                segments.append((start, start + length, place))
                for s in range(struct.unpack_from("<I", d, i + 64)[0]):
                    j = i + 72 + 80 * s
                    if d[j:j + 16].rstrip(b"\0") == b"__gopclntab":
                        table = struct.unpack_from("<I", d, j + 48)[0]
            elif kind == 2:                             # LC_SYMTAB
                symbols = struct.unpack_from("<IIII", d, i + 8)
            i += size
        found = {}
        for n in range(symbols[1]):
            name, kind, _, _, value = struct.unpack_from("<IBBHQ", d, symbols[0] + 16 * n)
            if not kind & 0xE0:
                j = symbols[2] + name
                if d.startswith((b"_runtime.text\0", b"_go:func.*\0"), j):
                    found[d[j + 1:j + 5]] = value
        text, funcs = found[b"runt"], found[b"go:f"]
        funcs = next(funcs - a + place for a, b, place in segments if a <= funcs < b)
        return Table(d, table, text, funcs)
    except (OSError, ValueError, KeyError, IndexError, StopIteration, TypeError, struct.error):
        return None


def lines(path, offsets) -> dict:
    """{offset in the program: its frames} for the offsets that have some."""
    t, out = load(path), {}
    for x in offsets if t else ():
        try:
            got = t.frames(BASE + x)
        except (ValueError, IndexError, struct.error):
            continue
        if got:
            out[x] = got
    return out
