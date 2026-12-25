"""Debug information, read from `dwarfdump`'s text: every struct with its fields, every global, and which function (inlined ones too) and source place an address is in.

    info = read(PATH)          an object file, a program with a .dSYM beside it, or an ELF file (needs llvm-dwarfdump there)

Nothing here runs the program. It reads what C, C++, Rust and Swift compilers write alike; what is different between them is said where it matters.
"""
from __future__ import annotations

import bisect
import functools
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


class Unreadable(Exception):
    """The file has no debug information that can be read, and why."""


@dataclass
class Die:
    at: int
    tag: str
    parent: "Die | None"
    a: dict = field(default_factory=dict)
    kids: list = field(default_factory=list)

    @property
    def name(self):
        return self.a.get("name")


HEAD = re.compile(r"^0x([0-9a-f]+):( +)(?:DW_TAG_(\w+)|NULL)")
ATTR = re.compile(r"^\s+DW_AT_(\w+)\s+\((.*)$")
WANTED = {"name", "byte_size", "type", "data_member_location", "decl_file", "decl_line", "location", "low_pc", "high_pc", "ranges", "abstract_origin", "specification", "call_file", "call_line",
          "call_column", "count", "upper_bound", "bit_size", "data_bit_offset", "alignment", "linkage_name", "declaration", "frame_base", "language", "producer", "comp_dir", "artificial", "encoding", "virtuality", "byte_stride", "external"}


@functools.lru_cache(None)
def tool():
    for name in ("dwarfdump", "llvm-dwarfdump"):
        got = shutil.which(name)
        if got:
            return [got]
    if shutil.which("xcrun"):
        got = subprocess.run(["xcrun", "-f", "dwarfdump"], capture_output=True, text=True).stdout.strip()
        if got:
            return [got]
    for p in ("/opt/homebrew/opt/llvm/bin/llvm-dwarfdump", *(f"/usr/bin/llvm-dwarfdump-{v}" for v in range(21, 11, -1))):
        if os.path.exists(p):
            return [p]
    raise Unreadable("Reading debug information needs dwarfdump: on a Mac it comes with Apple's command line tools (xcode-select --install), on Linux with LLVM (llvm-dwarfdump).")


def _dump(path, *what):
    r = subprocess.run([*tool(), *what, str(path)], capture_output=True, text=True, errors="replace")
    if r.returncode:
        raise Unreadable(f"dwarfdump couldn't read {Path(path).name}: {(r.stderr.strip().splitlines() or ['no reason given'])[0]}")
    return r.stdout


def _value(name, text):
    """What stands in the brackets, as a number, a text, or (for a reference) the place it refers to."""
    text = text.rstrip()
    text = text[:-1] if text.endswith(")") else text
    if text.startswith('"'):
        return text[1:text.rfind('"')]
    if name in ("type", "abstract_origin", "specification"):
        return int(text.split(" ", 1)[0], 16)
    if name in ("location", "frame_base", "ranges"):
        return text
    if name == "data_member_location" and "DW_OP" in text:
        m = re.search(r"DW_OP_plus_uconst (0x[0-9a-f]+|\d+)", text)
        return int(m[1], 0) if m else None
    if re.fullmatch(r"-?(0x[0-9a-f]+|\d+)", text):
        return int(text, 0)
    return text == "true" if text in ("true", "false") else text


def parse(text):
    """The tree of entries as a list, and {place: entry}."""
    every, stack, cur, more = [], [], None, None
    for raw in text.splitlines():
        if raw.startswith("0x"):
            m = HEAD.match(raw)
            more = None
            if not m:
                cur = None
                continue
            depth = len(m[2])
            while stack and stack[-1][0] >= depth:
                stack.pop()
            if not m[3]:
                cur = None
                continue
            cur = Die(int(m[1], 16), m[3], stack[-1][1] if stack else None)
            if cur.parent:
                cur.parent.kids.append(cur)
            every.append(cur)
            stack.append((depth, cur))
        elif cur is not None:
            m = ATTR.match(raw)
            if m:
                more = None
                if m[1] in WANTED:
                    cur.a[m[1]] = _value(m[1], m[2])
                    if m[1] in ("ranges", "location") and not m[2].rstrip().endswith("))"):
                        more = m[1]
            elif more:
                cur.a[more] += "\n" + raw.strip()
    return every, {d.at: d for d in every}


# ---------------------------------------------------------------- types

STRUCTS = ("structure_type", "class_type", "union_type")
SKIP = ("const_type", "volatile_type", "restrict_type", "atomic_type", "typedef", "packed_type")


class Info:
    def __init__(self, path, dump=None):
        self.path = Path(path)
        self.every, self.by = parse(dump if dump is not None else _dump(path, "--debug-info"))
        if not self.every:
            raise Unreadable(f"{self.path.name} has no debug information. Build it with -g.")
        self.units = [d for d in self.every if d.tag == "compile_unit"]
        self._aligned, self._sized = {}, {}

    def of(self, die):
        """The entry of a thing's type, or None for void."""
        return self.by.get(die.a.get("type")) if die is not None else None

    def bare(self, die):
        while die is not None and die.tag in SKIP:
            die = self.of(die)
        return die

    def volatile(self, die):
        while die is not None and die.tag in (*SKIP, "array_type"):
            if die.tag == "volatile_type":
                return True
            die = self.of(die)
        return False

    def atomic(self, die):
        while die is not None and die.tag in (*SKIP, "array_type"):
            if die.tag == "atomic_type":
                return True
            die = self.of(die)
        return bool(die is not None and die.name and re.match(r"(atomic<|__cxx_atomic|Atomic(\w+)$|Atomic<)", die.name))

    def counts(self, die):
        out = []
        for k in die.kids:
            if k.tag == "subrange_type":
                n = k.a.get("count")
                up = k.a.get("upper_bound")
                out.append(n if isinstance(n, int) else up + 1 if isinstance(up, int) else 0)
        return out or [0]

    def size(self, die):
        die = self.bare(die)
        if die is None:
            return 0
        if die.at not in self._sized:
            n = die.a.get("byte_size")
            if not isinstance(n, int):
                n = 8 if die.tag in ("pointer_type", "reference_type", "rvalue_reference_type", "ptr_to_member_type") else 0
                if die.tag == "array_type":
                    n = self.size(self.of(die))
                    for c in self.counts(die):
                        n *= c
            self._sized[die.at] = n
        return self._sized[die.at]

    def align(self, die):
        """What the type's address must be a multiple of. Debug information gives it only when the source asked for more than usual, so the rest is worked out."""
        given, d = 0, die
        while d is not None and d.tag in SKIP:
            given, d = max(given, d.a.get("alignment") or 0), self.of(d)
        if d is None:
            return max(given, 1)
        if d.at not in self._aligned:
            self._aligned[d.at] = 1
            own = d.a.get("alignment") or 0
            if d.tag in STRUCTS:
                own = max([own, *(max(self.align(self.of(k)), k.a.get("alignment") or 0) for k in d.kids if k.tag in ("member", "inheritance") and not k.a.get("external"))])
                if any(k.tag == "member" and isinstance(k.a.get("data_member_location"), int) and self.size(self.of(k)) and k.a["data_member_location"] % max(1, self.align(self.of(k))) for k in d.kids):
                    own = d.a.get("alignment") or 1                             # packed
            elif d.tag == "array_type":
                own = max(own, self.align(self.of(d)))
            else:
                n = self.size(d)
                own = max(own, next((p for p in (16, 8, 4, 2) if n >= p and n % p == 0), 1))
            self._aligned[d.at] = max(1, own)
        return max(given, self._aligned[d.at])

    def said(self, die):
        """A type as a person writes it."""
        if die is None:
            return "void"
        if die.tag in ("const_type", "volatile_type", "restrict_type", "atomic_type"):
            inner = self.said(self.of(die))
            return inner if die.tag in ("const_type", "restrict_type") else ("volatile " if die.tag == "volatile_type" else "_Atomic ") + inner
        if die.tag == "pointer_type":
            to = self.of(die)
            return die.name or ("function pointer" if to is not None and to.tag == "subroutine_type" else self.said(to) + " *")
        if die.tag in ("reference_type", "rvalue_reference_type"):
            return self.said(self.of(die)) + " &"
        if die.tag == "array_type":
            return self.said(self.of(die)) + "".join(f"[{n}]" if n else "[]" for n in self.counts(die))
        return die.name or self.typedefs.get(die.at) or {"structure_type": "struct", "class_type": "class", "union_type": "union", "enumeration_type": "enum"}.get(die.tag, die.tag)

    @functools.cached_property
    def typedefs(self):
        """The name a nameless struct got by a typedef, or by the member or variable that holds it."""
        out = {}
        for d in self.every:
            if d.tag == "typedef" and d.name:
                to = self.of(d)
                if to is not None and not to.name:
                    out.setdefault(to.at, d.name)
        for d in self.every:
            if d.tag in ("member", "variable") and d.name:
                to = self.bare(self.of(d))
                while to is not None and to.tag == "array_type":
                    to = self.bare(self.of(to))
                if to is not None and to.tag in STRUCTS and not to.name:
                    out.setdefault(to.at, f"(the type of {d.name})")
        return out

    def language(self, die):
        while die is not None and die.tag != "compile_unit":
            die = die.parent
        said = str(die.a.get("language", "")) if die is not None else ""
        return "Rust" if "Rust" in said else "Swift" if "Swift" in said else "C++" if "plus_plus" in said else "C"

    def path_of(self, die):
        """Its name with the namespaces, modules and types around it."""
        out, p = [die.name or self.typedefs.get(die.at) or "?"], die.parent
        while p is not None and p.tag in ("namespace", *STRUCTS):
            if p.name and p.name != "__1":
                out.append(p.name)
            p = p.parent
        return "::".join(reversed(out))

    # ------------------------------------------------ places in the code

    @staticmethod
    def spans(die):
        lo, hi = die.a.get("low_pc"), die.a.get("high_pc")
        if isinstance(lo, int) and isinstance(hi, int):
            return [(lo, hi)]
        return [(int(a, 16), int(b, 16)) for a, b in re.findall(r"\[(0x[0-9a-f]+), (0x[0-9a-f]+)\)", str(die.a.get("ranges", "")))]

    @functools.cached_property
    def functions(self):
        """[(first address, address after the last, entry)], sorted."""
        return sorted((lo, hi, d) for d in self.every if d.tag == "subprogram" for lo, hi in self.spans(d) if hi > lo)

    @functools.cached_property
    def _starts(self):
        return [f[0] for f in self.functions]

    def called(self, die):
        """A function's own entry: an inlined copy or a definition points to the one with the name."""
        seen = 0
        while die is not None and not die.name and seen < 8:
            die, seen = self.by.get(die.a.get("abstract_origin", die.a.get("specification"))), seen + 1
        return die

    def function(self, pc):
        i = bisect.bisect_right(self._starts, pc) - 1
        return self.functions[i][2] if i >= 0 and pc < self.functions[i][1] else None

    def chain(self, pc):
        """[(function's name, (file, line, column) it stands at)] from the innermost inlined function outwards."""
        f = self.function(pc)
        if f is None:
            return []
        path, todo = [f], f
        while todo is not None:
            todo = next((x for x in self._inner(todo) if any(lo <= pc < hi for lo, hi in self.spans(x))), None)
            if todo is not None:
                path.append(todo)
        out, place = [], self.lines.at(pc)
        for d in reversed(path):
            named = self.called(d)
            out.append(((self.path_of(named) if named is not None else "?"), place))
            place = (d.a.get("call_file"), d.a.get("call_line"), d.a.get("call_column") or 0)
        return out

    def _inner(self, die):
        for k in die.kids:
            if k.tag == "inlined_subroutine":
                yield k
            elif k.tag == "lexical_block":
                yield from self._inner(k)

    @functools.cached_property
    def lines(self):
        return Lines(_dump(self.path, "--debug-line"))


class Lines:
    """The line table: address to (file, line, column)."""

    def __init__(self, text):
        self.rows, files, folders, name, base = [], {}, {}, None, ""
        for x in text.splitlines():
            m = re.match(r"(0x[0-9a-f]+)\s+(\d+)\s+(\d+)\s+(\d+)\s+\d+\s+\d+(?:\s+\d+)?(.*)", x)
            if m:
                self.rows.append((int(m[1], 16), files.get(int(m[4])), int(m[2]), int(m[3]), "end_sequence" in m[5]))
                continue
            if x.startswith("debug_line["):
                files, folders = {}, {}
            elif m := re.match(r'include_directories\[\s*(\d+)\] = "(.*)"', x):
                folders[int(m[1])] = m[2]
            elif m := re.match(r"file_names\[\s*(\d+)\]:", x):
                name = int(m[1])
            elif m := re.match(r'\s+name: "(.*)"', x):
                base = m[1]
            elif m := re.match(r"\s+dir_index: (\d+)", x):
                files[name] = base if base.startswith("/") else os.path.normpath(os.path.join(folders.get(0, "") if not folders.get(int(m[1]), "/").startswith("/") else "", folders.get(int(m[1]), ""), base))
        self.rows.sort(key=lambda r: (r[0], not r[4]))              # where one part ends another may begin
        self.starts = [r[0] for r in self.rows]

    def at(self, pc):
        i = bisect.bisect_right(self.starts, pc) - 1
        if i < 0 or self.rows[i][4]:
            return None, None, 0
        return self.rows[i][1:4]


def read(path):
    return Info(path)
