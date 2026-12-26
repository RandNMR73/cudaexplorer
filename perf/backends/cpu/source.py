"""Takes a C or C++ file as it is: reads a function's signature with Clang, makes up its inputs, and builds what the runs need.

Nothing is asked of the file. What was made up is listed in `Subject.made_up`, so the record can say so.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
CPP = (".cc", ".cpp", ".cxx", ".mm")
SIZE = re.compile(r"^(n|m|len|length|count|size|num|total|rows|cols|width|height|samples|elements)$|(^|_)(len|length|count|size|num)$|^(n|num)_|Count$|Size$|Len$")
SANDBOX = ('(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (subpath "{tmp}"))'
           '(allow file-write-data (literal "/dev/null"))(deny file-read-data (subpath "/Users"))(allow file-read-data (subpath "{tmp}"))')
KINDS = {"float": ("f", 4), "double": ("d", 8), "char": ("c", 1), "signed char": ("i", 1), "unsigned char": ("i", 1), "short": ("i", 2), "unsigned short": ("i", 2),
         "int": ("i", 4), "unsigned int": ("i", 4), "long": ("i", 8), "unsigned long": ("i", 8), "long long": ("i", 8), "unsigned long long": ("i", 8),
         "bool": ("i", 1), "_Bool": ("i", 1)}


class Refused(Exception):
    """Something about the file or the request stops the run, in words for a person."""


class Failed(Refused):
    """The program itself ended with an error, so there is nothing to explain."""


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


@dataclass
class Subject:
    path: Path
    function: str | None        # None: the program's own main
    flags: list
    params: list = field(default_factory=list)
    returns: str = "void"
    made_up: list = field(default_factory=list)
    range: int = 1
    bytes: int = 0              # what one call reaches
    sized: bool = False         # lengths were picked here, to fit in the first cache
    within: bool = False        # the function is explained inside the file's own program, as that calls it
    symbol: str = ""            # its name in the machine code
    kept_out: bool = False      # the compiler would have merged it into its callers
    instead: str = ""           # why its inputs are made up although the file has a program
    notes: list = field(default_factory=list)       # about its flags, for the caveats

    @property
    def alone(self):
        """A function that is called on its own, not inside its program's run (`within`)."""
        return bool(self.function) and not self.within

    @property
    def digest(self):
        return hashlib.sha256(self.path.read_bytes()).hexdigest()[:16]

    @property
    def compiler(self):
        return "clang++" if self.path.suffix.lower() in CPP else "clang"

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
    out = []
    for i, x in enumerate(parms):
        t = x["type"].get("desugaredQualType") or x["type"]["qualType"]
        name = x.get("name") or f"argument{i + 1}"
        if t.rstrip(" restrict_").endswith("*") or re.search(r"\*\s*(const|restrict|__restrict)?\s*(__restrict|restrict)?$", t):
            inner = t[:t.rindex("*")].strip()
            bare = _plain(inner, path, compiler, flags)
            if bare not in KINDS:
                raise Refused(f"{function}'s argument {name} is a {t}, which can't be made up. Give a file with a main that calls it.")
            k, size = KINDS[bare]
            out.append(Param(name, bare, "buffer", k, size, "const" not in inner))
        elif (bare := _plain(t, path, compiler, flags)) in KINDS:
            k, size = KINDS[bare]
            length = k not in "fd" and size >= 2 and (x["id"] in bounds or bool(SIZE.search(name)))
            out.append(Param(name, bare, "length" if length else "scalar", k, size, ref=t.endswith("&") and "const" not in t))
        else:
            raise Refused(f"{function}'s argument {name} is a {t}, which can't be made up. Give a file with a main that calls it.")
    ret = d["type"]["qualType"].split("(")[0].strip()
    return out, ret, d


def adapter(s: Subject) -> str:
    kinds, sizes, args, decl, b, k = "", [], [], [], 0, 0
    for p in s.params:
        if p.role == "buffer":
            kinds += p.kind.upper() if p.out else p.kind
            sizes.append(p.size)
            args.append(f"({p.type} *)b[{b}]")
            b += 1
        else:
            if p.ref:
                decl.append(f"{p.type} r{k} = ({p.type})s[{k}];")
            args.append(f"r{k}" if p.ref else f"({p.type})s[{k}]")
            k += 1
    c = 'extern "C" ' if s.compiler == "clang++" else ""
    void = s.returns == "void"
    # the pointer is volatile, so the call can't be folded into the loop around it
    # these are made first because Python 3.9 takes no backslash inside an f-string's braces
    opening = 'extern "C" {' if c else ""
    blank = [re.sub(r"[bs]\[(\d+)\]", "0", x) for x in args]
    blank = ", ".join(a if not a.startswith("r") else f"*({p.type} *)0" for a, p in zip(blank, s.params))
    sink = "" if void else f"static __typeof__(perf_f({blank})) volatile perf_sink;"
    return f"""#define main perf_their_main
#include "{s.path}"
#undef main
#include <stddef.h>
{c}void perf_call(void **b, const double *s, const size_t *len);
{c}void *perf_address(void);
static __typeof__(&{s.function}) volatile perf_f = &{s.function};
{sink}
void perf_call(void **b, const double *s, const size_t *len) {{ (void)b; (void)s; (void)len; {' '.join(decl)} {'' if void else 'perf_sink = '}perf_f({', '.join(args)}); }}
void *perf_address(void) {{ return (void *)&{s.function}; }}
{opening}
extern const char perf_kinds[]; extern const int perf_sizes[], perf_buffers, perf_scalars;
const char perf_kinds[] = "{kinds}";
const int perf_sizes[] = {{{', '.join(map(str, sizes + [0]))}}};
const int perf_buffers = {b}, perf_scalars = {k};
{'}' if c else ''}
"""


@dataclass
class Built:
    tmp: Path
    run: Path                   # the program, or the function's caller
    probe: Path | None
    remarks: list               # (line, passed, text) from the vectorizer
    about: Subject | None = None
    focus: object = None        # (lines) -> another probe that watches only the functions with these lines in them, or None


FLAGS_OK = re.compile(r"-(O[0-3sgz]|Ofast|std=[\w+]+|march=[\w.+-]+|mcpu=[\w.+-]+|mtune=[\w.-]+|mmacosx-version-min=[\d.]+|f(no-)?[a-z][a-z0-9-]*(=[\w.,-]+)?|[DU]\w+(\([\w, .]*\))?(=.*)?"
                      r"|(I|F|isystem|iquote|idirafter|include|isysroot).+|W[\w=-]+|w|g|pthread)", re.S)
NOT_OK = re.compile(r"-f(plugin|pass-plugin|sanitize|profile|dump|save|crash|module|debug-compilation|coverage|diagnostics)")
STANDARDS = ("gnu++20", "gnu++14", "gnu++98")       # Apple's clang takes C++98 when nothing is said, which no project means


def allowed(flag) -> bool:
    return bool(FLAGS_OK.fullmatch(flag)) and not NOT_OK.match(flag)


def check_flags(flags, path=None, project=False):
    """The flags to use: those given, with optimization, and for a C++ file a standard, when they say none. A project's own build says what core it is for."""
    out = flags.split() if isinstance(flags, str) else list(flags or [])
    for f in out:
        if not allowed(f):
            raise Refused(f"The flag {f} isn't allowed here.")
    if not any(re.match(r"-O", f) for f in out):
        out.insert(0, "-O3")
    if not project and not any(re.match(r"-m(cpu|arch)=", f) for f in out):
        out.append("-mcpu=native")
    if path and Path(path).suffix.lower() in CPP and not any(f.startswith("-std=") for f in out):
        out.append("-std=" + standard(Path(path), tuple(out)))
    return out


@lru_cache(32)
def standard(path, flags) -> str:
    """The newest standard this file compiles with, as code from before C++17 can use what that took away. The newest when it compiles with none."""
    for x in STANDARDS:
        if call(["clang++", "-fsyntax-only", "-w", *flags, f"-std={x}", path], cwd=path.parent, timeout=60)[0] == 0:
            return x
    return STANDARDS[0]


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

    def plain():
        code, _, err = call([*base, "-Rpass=loop-vectorize", "-Rpass-missed=loop-vectorize", "-Rpass-analysis=loop-vectorize", "-c", src, "-o", tmp / "run.o"], cwd=s.path.parent, timeout=60)
        if code != 0:
            raise Refused("It doesn't compile: " + next((x for x in err.splitlines() if "error:" in x), err.strip()[:300]).replace(str(s.path), s.path.name))
        code, _, bad = call([s.compiler, tmp / "run.o", *([h / "call.o"] if alone else [tmp / "shim.dylib"]), "-o", tmp / "run"], timeout=60)
        if code != 0:
            raise Refused("It doesn't link by itself: " + bad.strip().splitlines()[0][:300] if bad.strip() else "It doesn't link by itself.")
        call(["/usr/bin/dsymutil", tmp / "run", "-o", tmp / "run.dSYM"], timeout=60)
        return [(int(m[2]), "vectorized loop" in m[4], m[4].split(" [-R")[0]) for m in re.finditer(r"^(.+?):(\d+):(\d+): remark: (.*)$", err, re.M) if Path(m[1]).name == s.path.name]

    def watched(name="probe", *more):
        code, _, _ = call([*base, "-fsanitize=thread", "-fno-vectorize", "-fno-slp-vectorize", "-mllvm", "-tsan-instrument-read-before-write=1", *more, "-c", src, "-o", tmp / f"{name}.o"], cwd=s.path.parent, timeout=60)
        if code == 0:
            code, _, _ = call([s.compiler, tmp / f"{name}.o", h / "probe.o", *([h / "callprobe.o"] if alone else []), "-o", tmp / name], timeout=60)
        if code == 0:
            call(["/usr/bin/dsymutil", tmp / name, "-o", tmp / f"{name}.dSYM"], timeout=60)
        return code == 0

    def focus(lines):
        """Everything else then runs at its own speed, so a long preparation is soon over."""
        if not watched("whole", "-fno-inline"):
            return None
        _, out, _ = call(["/usr/bin/nm", "-n", tmp / "whole.o"])
        own = {x.split()[-1] for x in out.splitlines() if re.search(r" [tT] ", x)}
        _, out, _ = call(["/usr/bin/nm", "-n", tmp / "whole"])
        at = [(int(x.split()[0], 16), x.split()[-1]) for x in out.splitlines() if re.search(r" [tT] ", x)]
        table = Lines(tmp / "whole.dSYM")
        keep = {at[i][1] for a, f, n, end in table.rows if not end and (Path(f).name, n) in lines and (i := bisect.bisect_right(at, (a, "\uffff")) - 1) >= 0}
        (tmp / "others.txt").write_text("".join(f"fun:{x.removeprefix('_')}\n" for x in sorted(own - keep)))
        return tmp / "focus" if keep and watched("focus", "-fno-inline", f"-fsanitize-ignorelist={tmp / 'others.txt'}") else None
    with ThreadPoolExecutor(3) as ex:
        a, b = ex.submit(plain), ex.submit(watched) if probe else None
        c = ex.submit(call, merged, s.path.parent, 60) if merged else None
        remarks, ok = a.result(), bool(b and b.result())
        if c:
            s.kept_out = bool(re.search(rf"remark: '([\w:~]*::)?{re.escape(s.function)}(\([^']*\))?' inlined into", c.result()[2]))
    return Built(tmp, tmp / "run", tmp / "probe" if ok else None, remarks, s, focus)


def sandboxed(tmp, *cmd):
    return ["/usr/bin/sandbox-exec", "-p", SANDBOX.format(tmp=Path(tmp).resolve()), *map(str, cmd)]


SIGNALS = {4: "It stopped on an instruction this processor doesn't have.", 5: "It hit a trap (SIGTRAP). The compiler puts one where the code can only go wrong, such as writing through a null pointer.", 6: "It aborted (SIGABRT).", 8: "It divided a whole number by zero.",
           10: "It read or wrote a bad address (SIGBUS).", 11: "It read or wrote outside its data (SIGSEGV).", 14: "It ran over its time.", 9: "It was stopped."}


def run(b: Built, exe, args=(), timeout=20, watch="") -> str:
    code, out, err = call(sandboxed(b.tmp, exe, *args), cwd=b.tmp, timeout=timeout, **({"env": {**os.environ, "PERF_PROBE_WATCH": watch}} if watch else {}))
    if code is None:
        raise Refused(f"It ran for over {timeout} seconds, so it was stopped.")
    if code == 65 and b.about and b.about.alone:
        raise Refused("It needs more data than this can make up. Give smaller sizes.")
    if code:
        raise Failed(failure(b, code, out, err))
    return out


def failure(b, code, out, err) -> str:
    """What to say of a program that ended with an error: how, what it said last, the file it couldn't open here, and how to run it with its data."""
    s, number = b.about, -code if code < 0 else code - 128 if code > 128 else 0
    how = SIGNALS.get(number) or (f"It ended with signal {number}." if number else f"It ended with an error, code {code}.")
    said = [x.strip() for x in (err.strip() or "\n".join(x for x in out.splitlines() if not x.startswith("@perf "))).splitlines() if x.strip()][-3:]
    name = s and (s.function if s.alone else s.path.name)
    text = f"{name} failed, so there is nothing to explain. {how}" if name else how
    if said:
        text += f" The last it said: {' / '.join(said)[:400]}"
        text += "" if text.endswith((".", "!", "?")) else "."
    if not s or s.alone:
        return text
    hidden, missing = opened(b)
    if hidden:
        text += f" It asked for {', '.join(hidden[:3])}{' and more' if len(hidden) > 3 else ''}, which a program given as a file can't see: it runs shut in, without your files, the network or arguments."
    elif missing:
        text += f" It asked for {', '.join(missing[:3])}, which isn't in {s.path.parent} either."
    else:
        text += " A program given as a file runs shut in, without your files, the network or arguments."
        if number in SIGNALS and number not in (9, 14):
            return text + f" To see the line it happened on: `{checked(s)}`"
    return text + f" To run it as you would, with its data: `{as_you_would(s)}`" + (" and then its arguments." if not hidden else "")


def opened(b) -> tuple[list, list]:
    """The files the program asked for and didn't get, as shim.c noted them: (those that are there outside the sandbox, the others)."""
    try:
        names = list(dict.fromkeys((b.tmp / "perf-opens").read_text(errors="replace").splitlines()))
    except OSError:
        return [], []
    names = [n for n in names if not n.startswith(("/dev/", "/System/", "/usr/", "/etc/", "/Library/", "/private/var/db/"))]
    real = {n: next((p for p in (b.about.path.parent / n, Path.cwd() / n) if p.exists()), None) for n in names}
    return [str(p) for p in real.values() if p], [n for n, p in real.items() if not p]


def checked(s) -> str:
    """A command that builds the file with the compiler's own checks and runs it, which prints the line that went wrong."""
    out = unused(s)
    return (f"cd {shlex.quote(str(s.path.parent))} && {s.compiler} {shlex.join(s.flags)} -g -fsanitize=address,undefined {shlex.quote('./' + s.path.name)} -o {shlex.quote(out)}"
            f" && {shlex.quote('./' + out)}")


def unused(s) -> str:
    """A name for the built program that nothing beside the file has."""
    return next(n for n in (s.path.stem, *(f"{s.path.stem}-perf{i or ''}" for i in range(1000))) if not (s.path.parent / n).exists())


def as_you_would(s) -> str:
    """A command that builds the file beside its data, under a name nothing there has, and explains that program."""
    out = unused(s)
    explorer = HERE.parents[2] / "explorer.py"
    return (f"cd {shlex.quote(str(s.path.parent))} && {s.compiler} {shlex.join(s.flags)} -g {shlex.quote('./' + s.path.name)} -o {shlex.quote(out)}"
            f" && python3 {shlex.quote(str(explorer))} why --on cpu --run {shlex.quote('./' + out)}")


def choose_inputs(s: Subject, b: Built, given: dict, chip):
    """Fill in every argument. Sizes are found by watching which bytes the function reaches at two small sizes."""
    unknown = [k for k in given if k not in {p.name for p in s.params}]
    if unknown:
        raise Refused(f"{s.function} has no argument called {unknown[0]}. It has {', '.join(p.name for p in s.params)}.")
    lens = [p for p in s.params if p.role == "length" and p.name not in given]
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


def subject(request, alone=False) -> Subject:
    """What was asked for. A function of a file that has a main is explained in that program's own run, with the arguments and data it really
    gets, unless inputs were given or `alone` says that this didn't work."""
    path = Path(request.path).resolve()
    if not path.is_file():
        raise Refused(f"There is no file {path}.")
    import flags as building
    flags, notes = building.choose(path, request.options.get("flags"))
    s = Subject(path, request.function, flags, notes=notes)
    if s.function == "main":
        s.function = None
    elif s.function and not alone and not request.inputs:
        s.within = "main" in functions(path, s.compiler, flags)
    elif s.function is None:
        got = functions(path, s.compiler, flags)
        if "main" not in got:
            if len(got) != 1:
                raise Refused(f"Say which function to explain: {', '.join(got) or 'none found'}.")
            s.function = got[0]
    if s.within:
        s.symbol = declared(path, s.function, s.compiler, flags).get("mangledName", "_" + s.function).removeprefix("_")
    elif s.function:
        s.params, s.returns, _ = signature(path, s.function, s.compiler, flags)
    return s


def called_with(path, function, flags=None) -> str:
    """What `why` would call this function with when no sizes are given: "real" data, in the program's own run; "nothing", as it takes no arguments;
    made-up "lengths", which are picked to fit in the first cache; or other made-up "values"."""
    s = subject(SimpleNamespace(path=path, function=function, inputs={}, options={"flags": flags}))
    return "real" if s.function is None or s.within else "nothing" if not s.params else "lengths" if any(p.role == "length" for p in s.params) else "values"


if __name__ == "__main__":                          # for a page that wants to say it before anything is run
    import source                                   # flags.py raises that module's Refused, not this one's
    try:
        print(source.called_with(*sys.argv[1:4]))
    except source.Refused as err:
        sys.exit(str(err))
