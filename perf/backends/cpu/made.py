"""Arguments that are structs, or std::vector and std::span of numbers: which numbers and arrays are in them, and where.

Clang prints how it lays a type out. Everything is then written by its place, so private members and types without a name need nothing special.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

SIZE = re.compile(r"^(n|m|w|h|d|nx|ny|nz|len|length|count|size|num|total|rows|cols|width|height|depth|stride|pitch|cap|capacity|samples|elements|used)$"
                  r"|(^|_)(len|length|count|size|num|stride|capacity)_?$|^(n|num)_|(Count|Size|Len|Stride|Width|Height)$")
VECTOR = re.compile(r"^std::(?:__1::)?(vector|span)<\s*(.+?)\s*(?:,\s*(?:std::(?:__1::)?allocator<.*>|18446744073709551615.*|dynamic_extent))?>$")
MOST = 24                                           # numbers and arrays in one struct


@dataclass
class Blob:
    """An argument that is written into memory of its own and handed over from there."""
    type: str
    size: int
    how: str                                        # value, ref or pointer
    fixed: list = field(default_factory=list)       # (place, kind, size, count): arrays inside it, filled once
    made_up: list = field(default_factory=list)


def bare(t):
    return re.sub(r"\b(const|volatile|struct|class)\b", "", t).strip()


def vector(t):
    """(vector or span, element type) or None."""
    m = VECTOR.match(re.sub(r"^((const|class|struct)\s+)+|\s+const$", "", t.strip()))
    return (m[1], m[2]) if m and bare(m[2]) != "bool" else None


def layouts(text) -> dict:
    """type -> (size, [(place, depth, type and name)])"""
    out = {}
    for block in text.split("*** Dumping AST Record Layout")[1:]:
        rows = [(m[1], len(m[2]), m[3].rstrip()) for m in re.finditer(r"^\s*([\d:-]+) \|(\s+)(.*)$", block, re.M)]
        size = re.search(r"\[sizeof=(\d+)", block)
        if rows and size:
            out.setdefault(bare(rows[0][2]).removesuffix(" (empty)"), (int(size[1]), rows[1:]))
    return out


def members(kind, known, plain, kinds):
    """The numbers in a struct: [(name, place, what, type, count)], where what is number, pointer, vector, span or empty; or None when it can't be made up."""
    if bare(kind) not in known:
        return None
    rows, out, i, filled = known[bare(kind)][1], [], 0, 0
    path = []
    while i < len(rows):
        at, depth, text = rows[i]
        i += 1
        while path and path[-1][0] >= depth:
            path.pop()
        if "vtable pointer" in text or "vbtable" in text or "virtual base" in text:
            return None
        inside = i < len(rows) and rows[i][1] > depth
        if text.endswith((" (base)", " (primary base)", " (empty)")):
            path.append((depth, ""))
            continue
        t, _, name = text.rpartition(" ")
        t = t.strip()
        full = ".".join([n for _, n in path if n] + [name])
        if ":" in at:                               # single bits stay zero
            out.append((full, int(at.split(":")[0]), "empty", t, 0))
            continue
        at = int(at)
        if v := vector(t):
            while i < len(rows) and rows[i][1] > depth:
                i += 1
            e = plain(v[1])
            out.append((full, at, v[0] if e in kinds else "empty", e, 1))
            filled = at + (24 if v[0] == "vector" else 16)
            continue
        if inside:
            path.append((depth, name))
            continue
        if at < filled:                             # another member of a union
            continue
        if t.endswith("*"):
            e = plain(t[:-1])
            out.append((full, at, "pointer" if e in kinds else "empty", t[:-1].strip() if e not in kinds else e + (" const" if re.search(r"\bconst\b", t) else ""), 1))
            filled = at + 8
            continue
        many = 1
        if m := re.match(r"^(.*?)((?:\[\d+\])+)$", t):
            t = m[1].strip()
            for n in re.findall(r"\d+", m[2]):
                many *= int(n)
        if "*" in t or "(" in t and bare(t) not in known:
            out.append((full, at, "empty", t, 0))
        elif re.match(r"^enum\b", t):
            out.append((full, at, "empty", t, 0))
            filled = at + 4 * many
        elif (e := plain(t)) in kinds:
            out.append((full, at, "number", e, many))
            filled = at + kinds[e][1] * many
        elif bare(t) in known:                      # an array of structs inside it
            part = members(t, known, plain, kinds)
            size = known[bare(t)][0]
            if part is None or len(part) * many > 256:
                return None
            out += [(f"{full}[{k}].{n}", at + k * size + p, w if w == "number" else "empty", x, c) for k in range(many) for n, p, w, x, c in part]
            filled = at + size * many
        else:
            out.append((full, at, "empty", t, 0))
    return out
