"""The little that must be known of Verilog before any tool has run: which modules a file has, their ports and parameters, and who uses whom. It reads text, not
the language, so everything it finds is a guess that chip.json can overrule, and the tools have the last word."""
from __future__ import annotations

import re

WORDS = set("input output inout wire logic reg bit signed unsigned var int integer byte shortint longint real tri supply0 supply1 parameter localparam type".split())


def bare(text) -> str:
    """The source with comments and strings blanked out, every line still in its place."""
    blank = lambda m: re.sub(r"[^\n]", " ", m[0])                       # noqa: E731
    return re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"', blank, text, flags=re.S)


def closed(text, at) -> int:
    """Where the bracket that opens at `at` closes, one past it."""
    depth = 0
    for i in range(at, len(text)):
        depth += (text[i] in "([{") - (text[i] in ")]}")
        if not depth:
            return i + 1
    return len(text)


def parts(text) -> list[str]:
    """A list split at its own commas, not those inside brackets."""
    out, depth, last = [], 0, 0
    for i, c in enumerate(text):
        depth += (c in "([{") - (c in ")]}")
        if c == "," and not depth:
            out.append(text[last:i])
            last = i + 1
    return [p for p in [*out, text[last:]] if p.strip()]


def declared(piece) -> str | None:
    """The name a declaration gives: the last word before its value and the sizes after it."""
    piece = re.sub(r"\[[^\]]*\]", " ", re.split(r"(?<![=!<>])=(?!=)", piece)[0])
    names = [w for w in re.findall(r"[A-Za-z_]\w*", piece) if w not in WORDS]
    return names[-1] if names else None


def modules(text) -> list[dict]:
    """[{name, line, ports: [{name, way}], params: [name], uses: [every word in it], checks}], in the order they stand."""
    text, out = bare(text), []
    for m in re.finditer(r"\bmodule\s+(?:automatic\s+|static\s+)?([A-Za-z_]\w*)", text):
        end = re.compile(r"\bendmodule\b").search(text, m.end())
        end, at = end.start() if end else len(text), m.end()
        ports, params = [], []
        head = re.compile(r"(?:\s*import\b[^;]*;)*\s*(#?)\s*\(").match(text, at)
        if head and head[1]:
            stop = closed(text, head.end() - 1)
            params = [n for p in parts(text[head.end():stop - 1]) if not re.match(r"\s*localparam\b", p) and (n := declared(p))]
            head, at = re.compile(r"\s*()\(").match(text, stop), stop
        if head:
            at, way = closed(text, head.end() - 1), "input"
            for p in parts(text[head.end():at - 1]):
                said = re.search(r"\b(input|output|inout)\b", p)
                way = said[1] if said else way
                if n := declared(p):
                    ports.append({"name": n, "way": way})
        body = text[at:end]
        for d in re.finditer(r"\b(input|output|inout)\b([^;()]*);", body):       # the older style, with the directions in the body
            for p in parts(d[2]):
                if n := declared(p):
                    ports = [q for q in ports if q["name"] != n] + [{"name": n, "way": d[1]}]
        params += [n for d in re.finditer(r"\bparameter\b([^;]*);", body) for p in parts(d[1]) if (n := declared(p))]
        out.append({"name": m[1], "line": text.count("\n", 0, m.start()) + 1, "ports": ports, "params": params, "uses": sorted(set(re.findall(r"[A-Za-z_]\w*", body))),
                    "checks": len(re.findall(r"\bassert\b[^;]*;|\$error\b|\$fatal\b", body))})
    return out


def packages(text) -> tuple[list[str], list[str]]:
    """The packages a file declares, and those it reads from."""
    text = bare(text)
    return re.findall(r"\bpackage\s+(?:automatic\s+)?([A-Za-z_]\w*)", text), sorted(set(re.findall(r"\b([A-Za-z_]\w*)\s*::", text)))


def in_order(files: dict) -> list:
    """Files (name -> text) so that each package comes before those who read it, which the tools need, and otherwise as they were."""
    has = {f: packages(t) for f, t in files.items()}
    home = {p: f for f, (own, _) in has.items() for p in own}
    out, on = [], set()

    def put(f):
        if f in out or f in on:
            return
        on.add(f)
        for p in has[f][1]:
            if home.get(p, f) != f:
                put(home[p])
        out.append(f)
    for f in sorted(files, key=lambda f: not has[f][0]):
        put(f)
    return out
