"""Takes a C or C++ file as it is: reads a function's signature with Clang, makes up its inputs, and builds what the runs need.

Nothing is asked of the file. What was made up is listed in `Subject.made_up`, so the record can say so.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import made
import project

HERE = Path(__file__).resolve().parent
CPP = project.CPP
SIZE = re.compile(r"^(n|m|len|length|count|size|num|total|rows|cols|width|height|samples|elements)$|(^|_)(len|length|count|size|num)$|^(n|num)_|Count$|Size$|Len$")
SANDBOX = ('(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (subpath "{tmp}"))'
           '(allow file-write-data (literal "/dev/null"))(deny file-read-data (subpath "/Users"))(allow file-read-data (subpath "{tmp}"))')
KINDS = {"float": ("f", 4), "double": ("d", 8), "char": ("c", 1), "signed char": ("i", 1), "unsigned char": ("i", 1), "short": ("i", 2), "unsigned short": ("i", 2),
         "int": ("i", 4), "unsigned int": ("i", 4), "long": ("i", 8), "unsigned long": ("i", 8), "long long": ("i", 8), "unsigned long long": ("i", 8),
         "bool": ("i", 1), "_Bool": ("i", 1)}


class Refused(Exception):
    """Something about the file or the request stops the run, in words for a person."""


def call(cmd, cwd=None, timeout=30, **kw):
    """(code, out, err), with everything the command started ended when it runs over time (code None)."""
    p = subprocess.Popen(list(map(str, cmd)), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
                         cwd=cwd, start_new_session=True, **kw)
    try:
        out, err = p.communicate(timeout=timeout)
        return p.returncode, out, err
    except BaseException as e:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()
        if isinstance(e, subprocess.TimeoutExpired):
            return None, "", ""
        raise


def compiler(path):
    return "clang++" if path.suffix.lower() in CPP else "clang"


@dataclass
class Param:
    name: str
    type: str                   # as Clang spells it, without typedefs
    role: str                   # buffer, length or scalar
    kind: str = "i"
    size: int = 4
    out: bool = False
    ref: bool = False
    value: float | None = None  # what it was given; a buffer's is its length
    at: tuple | None = None     # (blob, place) when it is written into a struct
    end: Param | None = None      # this length is kept as the end of that buffer, as std::vector does
    fields: list = field(default_factory=list)      # (place, kind, size, count) in each element, when those are structs


@dataclass
class Subject:
    path: Path
    function: str | None        # None: the program's own main
    flags: list
    params: list = field(default_factory=list)
    returns: str = "void"
    blobs: list = field(default_factory=list)       # the arguments that are structs
    passed: list = field(default_factory=list)      # the arguments in order: a parameter, or the number of a blob
    made_up: list = field(default_factory=list)
    range: int = 1
    bytes: int = 0              # what one call reaches
    sized: bool = False         # lengths were picked here, to fit in the first cache
    within: bool = False        # the function is explained inside the file's own program, as that calls it
    symbol: str = ""            # its name in the machine code
    kept_out: bool = False      # the compiler would have merged it into its callers
    instead: str = ""           # why its inputs are made up although the file has a program
    program: tuple | None = None        # (file, flags) of the main it is explained in, when that is another file
    files: list = field(default_factory=list)       # the project's other files that were linked in
    notes: list = field(default_factory=list)       # what a reader should know about how it was built

    @property
    def digest(self):
        return hashlib.sha256(self.path.read_bytes()).hexdigest()[:16]

    @property
    def compiler(self):
        return compiler(self.path)

    @property
    def names(self):
        return {self.path.name, *(f.name for f in self.files)}

    def args(self, mode, ms=0, samples=0):
        lens = [int(p.value) for p in self.params if p.role == "buffer"]
        nums = [repr(p.value) for p in self.params if p.role != "buffer"]
        return [mode, ms, samples, self.range, *lens, *nums]


def _docs(text):
    dec, i = json.JSONDecoder(), 0
    while (i := text.find("{", i)) >= 0:
        try:
            got, i = dec.raw_decode(text, i)
            yield got
        except ValueError:
            i += 1


def _walk(node):
    yield node
    for x in node.get("inner") or []:
        if isinstance(x, dict):
            yield from _walk(x)


def ast(path, compiler, flags, name):
    code, out, err = call([compiler, "-fsyntax-only", "-w", *flags, "-Xclang", "-ast-dump=json", "-Xclang", f"-ast-dump-filter={name}", path], cwd=path.parent)
    if code != 0:
        first = next((x for x in err.splitlines() if "error:" in x), err.strip()[:300])
        raise Refused("It doesn't compile: " + first.replace(str(path), path.name))
    return [d for d in _docs(out) if d.get("kind") in ("FunctionDecl", "CXXMethodDecl", "FunctionTemplateDecl") and d.get("name") == name]


def functions(path, compiler, flags) -> list[str]:
    """The functions this file itself defines, in order."""
    code, out, err = call([compiler, "-fsyntax-only", "-w", *flags, "-Xclang", "-ast-dump", "-fno-color-diagnostics", path], cwd=path.parent)
    if code != 0:
        raise Refused("It doesn't compile: " + next((x for x in err.splitlines() if "error:" in x), err.strip()[:300]).replace(str(path), path.name))
    got, own = [], False
    for x in out.splitlines() if code == 0 else []:
        if not re.match(r"[|`]-\w", x):
            if "CompoundStmt" in x and re.match(r"[| ] +[|`]-CompoundStmt", x) and got and got[-1][1] is None:
                got[-1][1] = True
            continue
        spot = re.search(r"<([^>]*)>\s+(\S+)", x)
        where = (spot[1] + " " + spot[2]) if spot else ""
        files = re.findall(r"((?:/|\w|\.)[^\s,<>]*\.\w+):\d+:\d+", where)
        if files:
            own = Path(files[-1]).name == path.name
        m = re.search(r"FunctionDecl .*? (\w+) '", x)
        if got and got[-1][1] is None:
            got[-1][1] = False
        if m and own:
            got.append([m[1], None])
    return [n for n, body in got if body]


def _bare(t):
    return re.sub(r"\b(const|volatile|restrict|__restrict|struct|enum)\b", "", t).strip().removesuffix("&").strip()


NAMED = {"uint8_t": "unsigned char", "int8_t": "signed char", "uint16_t": "unsigned short", "int16_t": "short", "uint32_t": "unsigned int", "int32_t": "int",
         "uint64_t": "unsigned long long", "int64_t": "long long", "size_t": "unsigned long", "ssize_t": "long", "ptrdiff_t": "long", "uint": "unsigned int"}


def _plain(t, path, compiler, flags):
    """The type under a typedef's name."""
    t = _bare(t).removeprefix("std::")
    if t in KINDS or t in NAMED or not re.fullmatch(r"\w+", t):
        return NAMED.get(t, t)
    _, out, _ = call([compiler, "-fsyntax-only", "-w", *flags, "-Xclang", "-ast-dump=json", "-Xclang", f"-ast-dump-filter={t}", path], cwd=path.parent)
    for d in _docs(out):
        if d.get("kind") in ("TypedefDecl", "TypeAliasDecl") and d.get("name") == t:
            return NAMED.get(_bare(d["type"].get("desugaredQualType") or d["type"]["qualType"]), _bare(d["type"].get("desugaredQualType") or d["type"]["qualType"]))
    return t


def declared(path, function, compiler, flags):
    """The function's own declaration, with its body, as Clang describes it."""
    found = [d for d in ast(path, compiler, flags, function)]
    if not found:
        raise Refused(f"There is no function called {function} in {path.name}.")
    if any(d["kind"] == "FunctionTemplateDecl" for d in found):
        raise Refused(f"{function} is a template. Name an ordinary function that uses it.")
    d = next((x for x in found if any(y.get("kind") == "CompoundStmt" for y in x.get("inner") or [])), None)
    if d is None:
        raise Refused(f"{function} has no body in {path.name}.")
    return d


def signature(path, function, compiler, flags):
    d = declared(path, function, compiler, flags)
    if d["kind"] == "CXXMethodDecl":
        raise Refused(f"{function} belongs to a class. Give a free function, or a file with a main.")
    parms = [x for x in d.get("inner") or [] if x.get("kind") == "ParmVarDecl"]
    bounds = set()                                  # whole-number arguments that decide how long a loop runs
    for x in _walk(d):
        if x.get("kind") in ("ForStmt", "WhileStmt", "DoStmt"):
            for part in x.get("inner") or []:
                if part.get("kind") == "BinaryOperator" and part.get("opcode") in ("<", "<=", ">", ">=", "!="):
                    bounds |= {y["referencedDecl"]["id"] for y in _walk(part) if y.get("kind") == "DeclRefExpr" and y.get("referencedDecl", {}).get("kind") == "ParmVarDecl"}
    fields = {y.get("name") for x in _walk(d) if x.get("kind") in ("ForStmt", "WhileStmt", "DoStmt") for part in x.get("inner") or []
              if part.get("kind") == "BinaryOperator" and part.get("opcode") in ("<", "<=", ">", ">=", "!=") for y in _walk(part) if y.get("kind") == "MemberExpr"}
    out, blobs, passed, seen = [], [], [], {}

    def plain(t):
        if t not in seen:
            seen[t] = _plain(t, path, compiler, flags)
        return seen[t]
    types = [x["type"].get("desugaredQualType") or x["type"]["qualType"] for x in parms]
    known = _layouts(path, compiler, flags, types, plain)
    for i, x in enumerate(parms):
        t, name = types[i], x.get("name") or f"argument{i + 1}"
        if t.rstrip(" restrict_").endswith("*") or re.search(r"\*\s*(const|restrict|__restrict)?\s*(__restrict|restrict)?$", t):
            inner, how = t[:t.rindex("*")].strip(), "pointer"
        else:
            inner, how = t.removesuffix("&").strip(), "ref" if t.endswith("&") else "value"
        bare = plain(inner)
        if bare in KINDS and how == "pointer":
            k, size = KINDS[bare]
            out.append(Param(name, bare, "buffer", k, size, "const" not in inner))
            passed.append(out[-1])
        elif bare in KINDS:
            k, size = KINDS[bare]
            length = k not in "fd" and size >= 2 and (x["id"] in bounds or bool(SIZE.search(name)))
            out.append(Param(name, bare, "length" if length else "scalar", k, size, ref=how == "ref" and "const" not in t))
            passed.append(out[-1])
        elif how == "pointer" and _indexed(d, x["id"]) and (p := _elements(name, inner, known, plain)):
            out.append(p)
            passed.append(p)
        elif not t.endswith("&&") and (made_ := _struct(name, inner, how, len(blobs), known, plain, fields)):
            blobs.append(made_[0])
            passed.append(len(blobs) - 1)
            out += made_[1]
        else:
            raise Refused(f"{function}'s argument {name} is a {t}, which can't be made up. Give a file with a main that calls it.")
    if sum(p.role == "buffer" for p in out) > 32 or sum(p.role != "buffer" for p in out) > 32:
        raise Refused(f"{function} takes more numbers and arrays than can be made up. Give a file with a main that calls it.")
    ret = d["type"]["qualType"].split("(")[0].strip()
    return out, ret, d, blobs, passed


def _layouts(path, compiler, flags, types, plain):
    """How Clang lays out the structs among these types."""
    want = []
    for t in types:
        t = re.sub(r"\b(const|volatile|restrict|__restrict)\b", "", t).strip().rstrip("&* ").strip()
        v = made.vector(t)
        t = v[1].removeprefix("const ").strip() if v else t
        if plain(t) not in KINDS and "(" not in t and "*" not in t and t != "void":
            want.append(t)
    if not want:
        return {}
    with tempfile.TemporaryDirectory(prefix="perf-") as tmp:
        f = Path(tmp) / f"types{path.suffix}"
        f.write_text(f'#define main perf_their_main\n#include "{path}"\nint perf_sizes[] = {{{", ".join(f"sizeof({t})" for t in want)}}};\n')
        _, out, _ = call([compiler, "-fsyntax-only", "-w", *flags, f"-I{path.parent}", "-Xclang", "-fdump-record-layouts", f], cwd=path.parent)
    return made.layouts(out)


def _indexed(d, ident):
    """Does the function treat this pointer as an array?"""
    def its(node):
        while node.get("kind") in ("ImplicitCastExpr", "ParenExpr") and node.get("inner"):
            node = node["inner"][0]
        return node.get("kind") == "DeclRefExpr" and node.get("referencedDecl", {}).get("id") == ident
    return any(x.get("kind") == "ArraySubscriptExpr" or x.get("opcode") in ("++", "--", "+", "-", "+=", "-=") for x in _walk(d) if any(its(y) for y in x.get("inner") or []))


def _elements(name, t, known, plain):
    """An array of structs, or None."""
    got = made.members(t, known, plain, KINDS)
    if not got:
        return None
    return Param(name, re.sub(r"\bconst\b", "", t).strip(), "buffer", "s", known[made.bare(t)][0], "const" not in t, fields=[(at, *KINDS[e], n) for _, at, what, e, n in got if what == "number"])


def _struct(name, t, how, blob, known, plain, loops):
    """(blob, the numbers and arrays in it) of one struct, vector or span; None when it can't be made up."""
    kind, const = re.sub(r"^const\s+|\s+const$", "", t), bool(re.search(r"^const\b|\bconst$", t))
    out = []

    def many(at, what, e, label, element=None):
        n = Param(f"{label}.size", "unsigned long", "length", "i", 8, at=(blob, at + 8))
        if element:
            element.name, element.at = label, (blob, at)
        b = element or Param(label, e, "buffer", *KINDS[e], not const, at=(blob, at))
        if what == "vector":
            n.end = b
        out.extend((b, n))
    if v := made.vector(t):
        e = plain(v[1])
        element = None if e in KINDS else _elements(name, v[1], known, plain)
        if e not in KINDS and not element:
            return None
        many(0, v[0], e, name, element)
        return made.Blob(kind, 24 if v[0] == "vector" else 16, how), out
    got = made.members(t, known, plain, KINDS)
    if got is None or len(got) > made.MOST:
        return None
    b = made.Blob(kind, known[made.bare(t)][0], how)
    for field_, at, what, e, n in got:
        label = f"{name}.{field_}"
        if what in ("vector", "span"):
            many(at, what, e, label)
        elif what == "pointer":
            e, _, c = e.partition(" const")
            out.append(Param(label, e, "buffer", *KINDS[e], not c and " const" not in t, at=(blob, at)))
        elif what == "number" and n == 1:
            k, size = KINDS[e]
            last = field_.split(".")[-1]
            length = k not in "fd" and size >= 2 and (last in loops or bool(made.SIZE.search(last)))
            out.append(Param(label, e, "length" if length else "scalar", k, size, at=(blob, at)))
        elif what == "number":
            b.fixed.append((at, *KINDS[e], n))
            b.made_up.append(f"the contents of {label}")
        else:
            b.made_up.append(f"{label} = 0")
    return b, out


def adapter(s: Subject) -> str:
    cpp = s.compiler == "clang++"
    bufs, nums = [p for p in s.params if p.role == "buffer"], [p for p in s.params if p.role != "buffer"]
    args, decl, once = [], [], []
    for x in s.passed:
        if isinstance(x, int):
            b = s.blobs[x]
            args.append(f"({b.type} *)perf_o{x}" if b.how == "pointer" else f"*({b.type} *)perf_o{x}")
        elif x.role == "buffer":
            args.append(f"({x.type} *)b[{bufs.index(x)}]")
        else:
            k = nums.index(x)
            if x.ref:
                decl.append(f"{x.type} r{k} = ({x.type})s[{k}];")
            args.append(f"r{k}" if x.ref else f"({x.type})s[{k}]")

    def put(p, kind, value):
        decl.append(f"{{ {kind} v = {value}; __builtin_memcpy(perf_o{p.at[0]} + {p.at[1]}, &v, sizeof v); }}")
    for i, p in enumerate(bufs):
        if p.at:
            put(p, "char *", f"(char *)b[{i}]")
    for k, p in enumerate(nums):
        if p.end is not None:                       # a vector keeps where its data ends, and where its room does
            put(p, "char *", f"(char *)b[{[x is p.end for x in bufs].index(True)}] + (size_t)s[{k}] * {p.end.size}")
            decl.append(f"__builtin_memcpy(perf_o{p.at[0]} + {p.at[1] + 8}, perf_o{p.at[0]} + {p.at[1]}, 8);")
        elif p.at:
            put(p, p.type, f"({p.type})s[{k}]")
    spell = {kind_size: t for t, kind_size in reversed(KINDS.items())}
    for i, b in enumerate(s.blobs):
        for at, kind, size, n in b.fixed:
            t = spell[kind, size]
            value = f"j + 1 < {n} ? 'a' + j % 26 : 0" if kind == "c" else f"0.5 + j / {n}.0" if kind in "fd" else "1 + j % 7"
            once.append(f"for (int j = 0; j < {n}; j++) {{ {t} v = ({t})({value}); __builtin_memcpy(perf_o{i} + {at} + j * {size}, &v, {size}); }}")
    if once:
        decl.insert(0, f"static int ready; if (!ready) {{ ready = 1; {' '.join(once)} }}")
    kinds = "".join(p.kind.upper() if p.out else p.kind for p in bufs)
    table = [f"{{{i}, {at}, {ord(k)}, {size}, {n}}}" for i, p in enumerate(bufs) for at, k, size, n in p.fields]
    room = "\n".join(f"static char perf_o{i}[{b.size}] __attribute__((aligned(64)));" for i, b in enumerate(s.blobs))
    c = 'extern "C" ' if cpp else ""
    void = s.returns == "void"
    # the pointer is volatile, so the call can't be folded into the loop around it
    # these are made first because Python 3.9 takes no backslash inside an f-string's braces
    opening = 'extern "C" {' if c else ""
    blank = [a if a.startswith("*") else re.sub(r"[bs]\[(\d+)\]", "0", a) for a in args]
    blank = ", ".join(a if not re.match(r"r\d", a) else f"*({x.type} *)0" for a, x in zip(blank, s.passed))
    sink = "" if void else f"static __typeof__(perf_f({blank})) volatile perf_sink;"
    # a struct can't be stored in a volatile one in C++, and a reference can't be volatile
    plain = _bare(s.returns) in KINDS or _bare(s.returns) in NAMED or s.returns.endswith("*") or not cpp
    keep = "" if void else "perf_sink = " if plain else "(void)"
    return f"""#define main perf_their_main
#include "{s.path}"
#undef main
#include <stddef.h>
{c}void perf_call(void **b, const double *s, const size_t *len);
{c}void *perf_address(void);
static __typeof__(&{s.function}) volatile perf_f = &{s.function};
{room}
{sink if plain else ''}
void perf_call(void **b, const double *s, const size_t *len) {{ (void)b; (void)s; (void)len; {' '.join(decl)} {keep}perf_f({', '.join(args)}); }}
void *perf_address(void) {{ return (void *)&{s.function}; }}
{opening}
extern const char perf_kinds[]; extern const int perf_sizes[], perf_buffers, perf_scalars, perf_fields[][5];
const char perf_kinds[] = "{kinds}";
const int perf_sizes[] = {{{', '.join(str(p.size) for p in bufs + [Param('', '', '', size=0)])}}};
const int perf_fields[][5] = {{{', '.join(table + ['{-1, 0, 0, 0, 0}'])}}};
const int perf_buffers = {len(bufs)}, perf_scalars = {len(nums)};
{'}' if c else ''}
"""


@dataclass
class Built:
    tmp: Path
    run: Path                   # the program, or the function's caller
    probe: Path | None
    remarks: list               # (file, line, passed, text) from the vectorizer
    focus: object = None        # (lines) -> another probe that watches only the functions with these lines in them, or None


FLAGS_OK = re.compile(r"^-(O[0-3s]|Ofast|std=[\w+]+|march=[\w.+-]+|mcpu=[\w.+-]+|mtune=[\w.-]+|f(no-)?[a-z][a-z0-9-]*(=[\w.,-]+)?|D\w+(=[\w.+-]*)?|I[\w./ +-]+|W[\w=-]+|w|g|pthread)$")
NOT_OK = re.compile(r"^-f(plugin|pass-plugin|sanitize|profile|dump|save|crash|module|debug-compilation|coverage|diagnostics)")


def check_flags(flags):
    out = flags.split() if isinstance(flags, str) else list(flags or [])
    for f in out:
        if not FLAGS_OK.match(f) or NOT_OK.match(f):
            raise Refused(f"The flag {f} isn't allowed here.")
    if not any(re.match(r"-O", f) for f in out):
        out.insert(0, "-O3")
    if not any(re.match(r"-m(cpu|arch)=", f) for f in out):
        out.append("-mcpu=native")
    return out


@lru_cache(1)
def _tool_key():
    code, out, _ = call(["clang", "--version"], timeout=20)
    return hashlib.sha256((out + "".join((HERE / f).read_text() for f in ("probe.c", "shim.c", "call.c"))).encode()).hexdigest()[:12]


def helpers(l1_kb, l2_kb) -> Path:
    """probe.o, call.o, callprobe.o and shim.dylib, built once a compiler and version of them."""
    from collect import CACHE
    out = CACHE.parent / f"cpu-{_tool_key()}-{l1_kb}-{l2_kb}"
    if out.exists():
        return out
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=CACHE.parent))
    sizes = [f"-DL1_KB={l1_kb}", f"-DL2_KB={l2_kb}", "-DPROBE_MS=1800"]
    jobs = [["-O2", "-c", HERE / "probe.c", *sizes, "-o", tmp / "probe.o"], ["-O2", "-c", HERE / "call.c", "-o", tmp / "call.o"],
            ["-O2", "-c", "-DPROBE", HERE / "call.c", "-o", tmp / "callprobe.o"],
            ["-O2", "-dynamiclib", "-install_name", "@executable_path/shim.dylib", HERE / "shim.c", "-o", tmp / "shim.dylib"]]
    for j in jobs:
        code, _, err = call(["clang", "-w", *j], timeout=60)
        if code != 0:
            raise Refused("The tool's own helper didn't build: " + err.strip()[:300])
    try:
        os.replace(tmp, out)
    except OSError:
        pass
    return out


def _error(err, path):
    return "It doesn't compile: " + next((x for x in err.splitlines() if "error:" in x), err.strip()[:300]).replace(str(path), path.name)


def _object(tmp, path, flags, *more, name=None):
    """Compile one more file of the project. (object or None, what the compiler said)"""
    out = tmp / (name or f"{path.stem}-{hashlib.sha256(str(path).encode()).hexdigest()[:8]}.o")
    code, _, err = call([compiler(path), *flags, f"-I{path.parent}", "-gline-tables-only", "-w", *more, "-c", path, "-o", out], cwd=path.parent, timeout=60)
    return out if code == 0 else None, err


WATCH = ("-fsanitize=thread", "-fno-vectorize", "-fno-slp-vectorize", "-mllvm", "-tsan-instrument-read-before-write=1")
REMARKS = ("-Rpass=loop-vectorize", "-Rpass-missed=loop-vectorize", "-Rpass-analysis=loop-vectorize")


def _flags(theirs, file, s):
    return project.flags_for(file, theirs, s.flags, lambda f, _: check_flags(f))


def build(s: Subject, tmp: Path, chip, probe=True) -> Built:
    tmp = Path(tmp).resolve()
    h = helpers(chip["l1_kb"], chip["l2_kb"])
    where = [f"-I{s.path.parent}"]
    alone = s.function and not s.within
    if alone:
        src = tmp / f"adapter{'.cpp' if s.compiler == 'clang++' else '.c'}"
        src.write_text(adapter(s))
    else:
        src = s.path
    base = [s.compiler, *s.flags, *where, "-gline-tables-only", "-w"]
    merged = None
    if s.within:                                    # as code of its own, so that its time can be told from its callers'
        merged = [*base, "-Rpass=inline", "-c", src, "-o", tmp / "merged.o"]
        base += ["-mllvm", f"-force-attribute={s.symbol}:noinline"]
    (tmp / "shim.dylib").write_bytes((h / "shim.dylib").read_bytes())
    said, others, linker = {}, Future(), [s.compiler]

    def remarks(err, path):
        return [(path.name, int(m[2]), "vectorized loop" in m[4], m[4].split(" [-R")[0]) for m in re.finditer(r"^(.+?):(\d+):(\d+): remark: (.*)$", err, re.M) if Path(m[1]).name == path.name]

    def more(path, theirs):
        flags = _flags(theirs, path, s)
        o, err = _object(tmp, path, flags, *REMARKS)
        said[path] = (flags, err, o)
        return o

    def plain():
        code, _, err = call([*base, *REMARKS, "-c", src, "-o", tmp / "run.o"], cwd=s.path.parent, timeout=60)
        if code != 0:
            raise Refused(_error(err, s.path))
        helper = [h / "call.o"] if alone else [tmp / "shim.dylib"]
        files = project.Files(call, s.path)
        extra, twice = project.partners(files, [tmp / "run.o"], more, [s.program] if s.program else [])
        if extra is None:
            raise Refused(_error(said[s.program[0]][1], s.program[0]))
        s.files = [f for f, _ in extra]
        if any(compiler(f) == "clang++" for f in s.files):
            linker[0] = "clang++"
        s.notes += [f"{n} is defined in {' and in '.join(where)}. The first was used." for n, where in twice[:3]]
        if len(s.names) < 1 + len(s.files):
            s.notes.append("Two of the linked files have the same name, so their lines can't be told apart.")
        others.set_result([(f, o, said[f][0]) for f, o in extra])
        code, _, bad = call([linker[0], tmp / "run.o", *(o for _, o in extra), *helper, "-o", tmp / "run"], timeout=60)
        if code != 0:
            gone = re.findall(r'^\s+"(.+?)", referenced from:', bad, re.M)
            if gone:
                failed = [f.name for f, (_, _, o) in said.items() if o is None]
                raise Refused(f"It doesn't link: nothing {'in its project' if files.known else 'in the files beside it'} defines {', '.join(x.removeprefix('_') for x in gone[:3])}{' and more' if len(gone) > 3 else ''}."
                              + (f" {', '.join(failed[:3])} didn't compile." if failed else ""))
            raise Refused("It doesn't link: " + (bad.strip().splitlines() or ["the linker didn't say why"])[0][:300])
        call(["/usr/bin/dsymutil", tmp / "run", "-o", tmp / "run.dSYM"], timeout=60)
        return remarks(err, s.path) + [x for f in s.files for x in remarks(said[f][1], f)]

    def guarded():
        try:
            return plain()
        finally:
            if not others.done():                   # whoever waits for the list must not wait for ever
                others.set_result(None)

    def watched(name="probe", *how, only=None):
        code, _, _ = call([*base, *WATCH, *how, "-c", src, "-o", tmp / f"{name}.o"], cwd=s.path.parent, timeout=60)
        extra = others.result()
        if code != 0 or extra is None:
            return False
        with ThreadPoolExecutor(3) as ex:           # those without a line that matters run at their own speed
            objs = list(ex.map(lambda x: x[1] if only is not None and x[0].name not in only else _object(tmp, x[0], x[2], *WATCH, name=f"{x[1].stem}-{name}.o")[0], extra))
        if None in objs:
            return False
        code, _, _ = call([linker[0], tmp / f"{name}.o", *objs, h / "probe.o", *([h / "callprobe.o"] if alone else []), "-o", tmp / name], timeout=60)
        if code == 0:
            call(["/usr/bin/dsymutil", tmp / name, "-o", tmp / f"{name}.dSYM"], timeout=60)
        return code == 0

    def focus(lines):
        """Everything else then runs at its own speed, so a long preparation is soon over."""
        theirs = {f for f, _ in lines}
        if not watched("whole", "-fno-inline", only=theirs):
            return None
        _, out, _ = call(["/usr/bin/nm", "-n", tmp / "whole.o"])
        own = {x.split()[-1] for x in out.splitlines() if re.search(r" [tT] ", x)}
        _, out, _ = call(["/usr/bin/nm", "-n", tmp / "whole"])
        at = [(int(x.split()[0], 16), x.split()[-1]) for x in out.splitlines() if re.search(r" [tT] ", x)]
        table = Lines(tmp / "whole.dSYM")
        keep = {at[i][1] for a, f, n, end in table.rows if not end and (Path(f).name, n) in lines and (i := bisect.bisect_right(at, (a, "\uffff")) - 1) >= 0}
        (tmp / "others.txt").write_text("".join(f"fun:{x.removeprefix('_')}\n" for x in sorted(own - keep)))
        return tmp / "focus" if keep and watched("focus", "-fno-inline", f"-fsanitize-ignorelist={tmp / 'others.txt'}", only=theirs) else None
    with ThreadPoolExecutor(3) as ex:
        a, b = ex.submit(guarded), ex.submit(watched) if probe else None
        c = ex.submit(call, merged, s.path.parent, 60) if merged else None
        words, ok = a.result(), bool(b and b.result())
        if c:
            s.kept_out = bool(re.search(rf"remark: '([\w:~]*::)?{re.escape(s.function)}(\([^']*\))?' inlined into", c.result()[2]))
    return Built(tmp, tmp / "run", tmp / "probe" if ok else None, words, focus)


def sandboxed(tmp, *cmd):
    return ["/usr/bin/sandbox-exec", "-p", SANDBOX.format(tmp=Path(tmp).resolve()), *map(str, cmd)]


SIGNALS = {4: "It stopped on an instruction this processor doesn't have.", 5: "It hit a trap.", 6: "It aborted.", 8: "It divided a whole number by zero.",
           10: "It read or wrote a bad address.", 11: "It read or wrote outside its data.", 14: "It ran over its time.", 9: "It was stopped."}


def run(b: Built, exe, args=(), timeout=20, watch="") -> str:
    code, out, err = call(sandboxed(b.tmp, exe, *args), cwd=b.tmp, timeout=timeout, **({"env": {**os.environ, "PERF_PROBE_WATCH": watch}} if watch else {}))
    if code is None:
        raise Refused(f"It ran for over {timeout} seconds, so it was stopped.")
    if code < 0 or code > 128:
        raise Refused(SIGNALS.get(-code if code < 0 else code - 128, f"It ended with signal {code}."))
    if code == 65:
        raise Refused("It needs more data than this can make up. Give smaller sizes.")
    return out


def choose_inputs(s: Subject, b: Built, given: dict, chip):
    """Fill in every argument. Sizes are found by watching which bytes the function reaches at two small sizes."""
    unknown = [k for k in given if k not in {p.name for p in s.params}]
    if unknown:
        raise Refused(f"{s.function} has no argument called {unknown[0]}. It has {', '.join(p.name for p in s.params)}.")
    lens = [p for p in s.params if p.role == "length" and p.name not in given]
    s.made_up += [x for b in s.blobs for x in b.made_up]
    s.sized = bool(lens) and not any(p.role == "length" and p.name in given for p in s.params)
    for p in s.params:
        if p.name in given:
            try:
                p.value = float(given[p.name])
            except (TypeError, ValueError):
                raise Refused(f"{p.name} must be a number" + (", its length." if p.role == "buffer" else ".")) from None
            if p.role != "scalar" and not 0 <= p.value < 1 << 40:
                raise Refused(f"{p.name} is a length, so it can't be {given[p.name]}.")
        elif p.role == "scalar":
            low = re.search(r"(^|_)(lo|low|min|lower)", p.name)
            p.value = (0.75 if low else 1.25) if p.kind in "fd" else (1 if low else 3)
            s.made_up.append(f"{p.name} = {p.value:g}")

    def reach(n):
        for p in lens:
            p.value = n
        s.range = int(max([p.value for p in s.params if p.role == "length"] or [256]))
        for p in s.params:
            if p.role == "buffer" and p.name not in given:
                p.value = max(4096, 4 * s.range)
        out = run(b, b.probe, s.args("reach"), 8)
        m = re.search(r"^@perf reach (.*)$", out, re.M)
        if not m:
            raise Refused(f"{s.function} didn't finish on made-up data. Give its sizes, or a file with a main that calls it.")
        x = list(map(int, m[1].split()))
        return x[0], x[1::2], out
    if b.probe is None:
        raise Refused("It can't be watched while it runs, so its data can't be sized. Give a file with a main.")
    if lens:
        n1, n2 = 64, 256
        a1, r1, _ = reach(n1)
        a2, r2, _ = reach(n2)
        want, n = 48 << 10, n2
        while n < 1 << 20:                      # as big as fits comfortably in the first cache and stays quick
            up = n * 2
            f = lambda v1, v2, at: v2 * (at / n2) ** max(0, _power(v1, v2))  # noqa: E731
            if sum(f(x, y, up) for x, y in zip(r1, r2)) > want or f(a1, a2, up) > 4e6:
                break
            n = up
        while n > 16 and sum(y * (n / n2) ** max(0, _power(x, y)) for x, y in zip(r1, r2)) > 2 * want:
            n //= 2
        if not sum(r2):                         # a library does the work, where the accesses can't be seen
            n = 4096
        accesses, reached, out = reach(n)
        reached = [r or n * p.size for r, p in zip(reached, [p for p in s.params if p.role == "buffer"])]
        s.made_up += [f"{p.name} = {n}" for p in lens]
    else:
        accesses, reached, out = reach(0)
    bufs = [p for p in s.params if p.role == "buffer"]
    for p, r in zip(bufs, reached):
        if p.name not in given:
            p.value = max(1, -(-r // p.size))
    if bufs:
        s.made_up.append("the contents of " + ", ".join(p.name for p in bufs))
    m = re.search(r"^@perf touched (\d+)", out, re.M)      # with what it reaches by itself, such as a table of the file's own
    s.bytes = max(sum(reached), int(m[1]) if m else 0)
    return out


def _power(a, b):
    """How the reach grows between two sizes four times apart: 1 when it grows with the size, 2 with its square."""
    import math
    return round(math.log(b / a, 4), 1) if a > 0 and b > a else 0


class Lines:
    """address -> (file, line), from the line table dsymutil made."""

    def __init__(self, dsym, only=None):
        _, out, _ = call(["/usr/bin/dwarfdump", "--debug-line", dsym], timeout=60)
        files, rows, base = {}, [], 0
        for x in out.splitlines():
            m = re.match(r'\s*file_names\[\s*(\d+)\]:', x)
            if m:
                cur = int(m[1])
            elif re.match(r"\s*name: ", x):
                files[cur] = re.search(r'"(.*)"', x)[1]
            elif x.startswith("debug_line["):
                files, base = {}, len(rows)
            else:
                m = re.match(r"0x([0-9a-f]+)\s+(\d+)\s+(\d+)\s+(\d+)\s", x)
                if m:
                    rows.append((int(m[1], 16), files.get(int(m[4]), "?"), int(m[2]), "end_sequence" in x))
        del base
        rows.sort(key=lambda r: (r[0], not r[3]))
        self.at, self.rows = [r[0] for r in rows], rows

    def spans(self, lines) -> str:
        """Where the code of these (file, line) is, for the replay: "lo-hi,lo-hi"."""
        got = []
        for a, b in zip(self.rows, self.rows[1:]):
            if not a[3] and (Path(a[1]).name, a[2]) in lines and b[0] > a[0]:
                if got and got[-1][1] == a[0]:
                    got[-1][1] = b[0]
                else:
                    got.append([a[0], b[0]])
        return ",".join(f"{lo:#x}-{hi:#x}" for lo, hi in got[:64])

    def find(self, addr):
        i = bisect.bisect_right(self.at, addr) - 1
        if i < 0 or self.rows[i][3]:
            return None
        while self.rows[i][2] == 0 and i > 0 and not self.rows[i - 1][3]:      # code of no line belongs to the one before
            i -= 1
        return (Path(self.rows[i][1]).name, self.rows[i][2]) if self.rows[i][2] else None


def _find_program(s):
    """The file has no main: is there one program in the project that calls this function itself?"""
    try:
        symbol = declared(s.path, s.function, s.compiler, s.flags).get("mangledName", "_" + s.function).removeprefix("_")
    except Refused:
        return                                      # signature() says what is wrong with it
    with tempfile.TemporaryDirectory(prefix="perf-") as tmp:
        got = project.programs(project.Files(call, s.path), s.function, symbol, lambda f, x: _object(Path(tmp), f, _flags(x, f, s))[0])
    if len(got) == 1:
        s.within, s.program = True, got[0]
    elif got:
        s.notes.append(f"Its inputs could be real: {', '.join(f.name for f, _ in got[:4])} call it. Which one to run isn't clear, so none was.")


def subject(request, alone=False) -> Subject:
    """What was asked for. A function of a file that has a main is explained in that program's own run, with the arguments and data it really
    gets, unless inputs were given or `alone` says that this didn't work."""
    path = Path(request.path).resolve()
    if not path.is_file():
        raise Refused(f"There is no file {path}.")
    flags = check_flags(request.options.get("flags"))
    s = Subject(path, request.function, flags)
    if s.function == "main":
        s.function = None
    elif s.function and not alone and not request.inputs:
        s.within = "main" in functions(path, s.compiler, flags)
        if not s.within:
            _find_program(s)
    elif s.function is None:
        got = functions(path, s.compiler, flags)
        if "main" not in got:
            if len(got) != 1:
                raise Refused(f"Say which function to explain: {', '.join(got) or 'none found'}.")
            s.function = got[0]
    if s.within:
        s.symbol = declared(path, s.function, s.compiler, flags).get("mangledName", "_" + s.function).removeprefix("_")
    elif s.function:
        s.params, s.returns, _, s.blobs, s.passed = signature(path, s.function, s.compiler, flags)
    return s


def called_with(path, function) -> str:
    """What `why` would call this function with when no sizes are given: "real" data, in the program's own run; "nothing", as it takes no arguments;
    made-up "lengths", which are picked to fit in the first cache; or other made-up "values"."""
    s = subject(SimpleNamespace(path=path, function=function, inputs={}, options={}))
    return "real" if s.function is None or s.within else "nothing" if not s.params else "lengths" if any(p.role == "length" for p in s.params) else "values"


if __name__ == "__main__":                          # for a page that wants to say it before anything is run
    try:
        print(called_with(*sys.argv[1:3]))
    except Refused as err:
        sys.exit(str(err))
