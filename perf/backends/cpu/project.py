"""The other files of a project: which of them a file needs to link, and which program runs a function.

Only text and symbol tables decide. A file is compiled only when its text seems to define a name that is still missing, and it is taken only
when its symbol table says that it does.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

C, CPP = (".c",), (".cc", ".cpp", ".cxx", ".mm")
MOST = 60                                           # files compiled to find the missing names, at most


def entries(path):
    """[(file, flags)] of the build that this file belongs to. Without a compile_commands.json the files beside it, with no flags known."""
    try:
        import flags
        known = flags.database(path)
    except ImportError:
        known = None
    if known:
        got = {Path(e["file"]).resolve(): flags.flags_of(e)[0] for e in known[1]}
        return [(f, x) for f, x in got.items() if f.suffix.lower() in C + CPP and f.is_file()], True
    beside = sorted(x for x in path.parent.iterdir() if x.suffix.lower() in C + CPP and x.is_file())
    return [(x.resolve(), None) for x in beside[:400]], False


def flags_for(file, theirs, ours, checked):
    """A file's own flags, or, when nothing says them, those of the file that was asked about."""
    if theirs is not None:
        return checked(theirs, file)
    cpp = file.suffix.lower() in CPP
    return [f for f in ours if not f.startswith("-std=") or ("++" in f) == cpp]


def _code(text):
    """Without comments, and with nothing inside quotes."""
    return re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"', lambda m: '""' if m[0][0] == '"' else " ", text, flags=re.S)


class Files:
    def __init__(self, call, path):
        self.call, self.path = call, path.resolve()
        self.all, self.known = entries(self.path)
        self.text = {}

    def code(self, f):
        if f not in self.text:
            try:
                self.text[f] = _code(f.read_text(errors="replace")) if f.stat().st_size < 4 << 20 else ""
            except OSError:
                self.text[f] = ""
        return self.text[f]

    def others(self):
        near = lambda x: (len(set(x[0].parent.parts) ^ set(self.path.parent.parts)), str(x[0]))  # noqa: E731
        return sorted((x for x in self.all if x[0] != self.path), key=near)

    def symbols(self, obj):
        """(defined, missing) names of an object file, those other files can see."""
        _, out, _ = self.call(["/usr/bin/nm", "-g", "-P", obj])
        got = [x.split()[:2] for x in out.splitlines() if len(x.split()) >= 2]
        return {n for n, k in got if k not in "Uuw"}, {n for n, k in got if k == "U"}

    def names(self, symbols):
        """symbol -> the identifier it has in the source."""
        symbols = sorted(symbols)
        if not symbols:
            return {}
        _, out, _ = self.call(["/usr/bin/xcrun", "c++filt", "-_", *symbols])
        got = {}
        for s, x in zip(symbols, out.splitlines()):
            x = re.sub(r"\(.*$", "", x.replace("(anonymous namespace)", ""))
            while (y := re.sub(r"<[^<>]*>", "", x)) != x:
                x = y
            m = re.search(r"(~?\w+)(\[abi:\w+\])?\s*$", x)
            if m:
                got[s] = m[1].removeprefix("_") if x.startswith("_") and not s.startswith("__Z") else m[1]
        return got

    def seems_to_define(self, f, name):
        n = re.escape(name)
        return bool(re.search(rf"(?<![\w~]){n}\s*\([^;{{}}]*\)[^;(){{}}]*(\([^;{{}}]*\)[^;{{}}]*)?\{{", self.code(f))
                    or re.search(rf"^(?!\s*extern\b)[\w:<>,\s*&]*[\s*&:]{n}\s*(\[[^\]]*\]\s*)*(=|;|\{{)", self.code(f), re.M))


def partners(files, objects, compile, first=()):
    """The other files needed to link, as [(file, object)], and the names that two of them define. `compile(file, flags)` gives an object or None."""
    have, need = set(), set()
    for o in objects:
        d, u = files.symbols(o)
        have, need = have | d, need | u
    got, tried, twice = [], {}, []

    def obj(x):
        if x[0] not in tried:
            tried[x[0]] = compile(*x)
        return tried[x[0]]

    def take(x):
        nonlocal have, need
        d, u = files.symbols(obj(x))
        got.append((x[0], obj(x)))
        have, need = have | d, need | u
    for x in first:
        if obj(x) is None:
            return None, []
        take(x)
    rest, looked = [x for x in files.others() if x[0] not in {g[0] for g in got}], set()
    while todo := need - have - looked:
        looked |= todo
        names = files.names(todo)
        maybe = {s: [x for x in rest if files.seems_to_define(x[0], names[s])] for s in todo if s in names}
        wanted = {x[0]: x for xs in maybe.values() for x in xs if x[0] not in tried}
        if len(tried) + len(wanted) > MOST:
            wanted = dict(list(wanted.items())[:max(0, MOST - len(tried))])
        with ThreadPoolExecutor(4) as ex:
            list(ex.map(obj, wanted.values()))
        for s in sorted(maybe):
            if s in have:
                continue
            real = [x for x in maybe[s] if tried.get(x[0]) and s in files.symbols(tried[x[0]])[0] and "_main" not in files.symbols(tried[x[0]])[0]]
            if real:
                if len(real) > 1:
                    twice.append((names[s], [x[0].name for x in real]))
                take(real[0])
    return got, twice


def programs(files, function, symbol, compile):
    """Files with a main that call this function by themselves: the runs it can be seen in."""
    out = []
    for f, flags in files.others():
        text = files.code(f)
        if re.search(r"\bmain\s*\(", text) and re.search(rf"\b{re.escape(function)}\s*\(", text):
            if len(out) == 8:
                break
            o = compile(f, flags)
            if o:
                d, u = files.symbols(o)
                if "_main" in d and "_" + symbol in u:
                    out.append((f, flags))
    return out
