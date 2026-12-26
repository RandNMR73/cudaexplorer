"""Finds every assert, assume and cover in a design's text, and rewrites the common forms of SystemVerilog assertions, which Yosys's own reader refuses, into
ones that it takes. A form that is not known here is taken out of the copy and handed back with its line and the reason: none is dropped in silence.

Rewritten: @(posedge clk), disable iff, |->, |=>, ##N with a whole N, not, named properties and sequences without arguments, default clocking, default disable iff,
the action after an immediate assert, and a -> b. Each rewrite stays on its own lines, so a line number means the same in the copy."""
from __future__ import annotations

import re
from dataclasses import dataclass

from chipsuite.verilog import bare, closed, parts

KINDS = {"assert": "assert", "assume": "assume", "restrict": "assume", "cover": "cover", "expect": "assert"}
KNOWN = set("$past $rose $fell $stable $changed $onehot $onehot0 $countones $signed $unsigned $clog2 $bits".split())
QUIET = set("$error $fatal $warning $info $display $write $stop $finish $strobe $time $realtime $sformatf $sampled".split())
FORMS = [(r"##\s*\[", "a delay with a range, ##[a:b]"), (r"\[\s*\*", "repetition, [*n]"), (r"\[\s*\+", "repetition, [+]"), (r"\[\s*=", "repetition, [=n]"), (r"\[\s*->", "repetition, [->n]"),
         *((rf"\b{w}\b", w) for w in "throughout within intersect first_match s_eventually eventually until until_with s_until s_until_with nexttime s_nexttime s_always always strong weak accept_on "
           "reject_on sync_accept_on sync_reject_on implies iff inside dist matches and or not if else case tagged triggered matched ended".split()),
         (r"\|=>|\|->", "an implication inside another expression"), (r"#-#|#=#", "followed-by, #-# or #=#"), (r"##", "a delay that isn't a plain number, or is inside brackets"),
         (r"(?<![-<=|])->(?!>)", "-> inside a larger expression"), (r"@", "a second clock"), (r"==\?|!=\?", "a comparison with wildcards")]


class No(Exception):
    """This form can't be checked. The text says which it is."""


@dataclass
class Prop:
    kind: str                       # assert, assume or cover
    file: str
    line: int
    text: str                       # as it was written, on one line
    label: str = ""
    why_not: str = ""               # not empty: it can't be read, and this says why
    note: str = ""                  # what a rewrite means, where that isn't plain
    at: tuple = (0, 0)              # line and column of its keyword in the copy


def flat(text) -> str:
    return re.sub(r"\s+", " ", text).strip()


def statement(t, i) -> int:
    """Where the statement that starts at `i` ends, one past it. `t` is bare text."""
    m = re.compile(r"\s*").match(t, i)
    i = m.end()
    w = re.compile(r"[A-Za-z_$]\w*").match(t, i)
    word = w[0] if w else ""
    if t[i:i + 1] == "@":
        m = re.compile(r"@\s*(\*|\w+)?").match(t, i)
        i = m.end()
        if m[1] is None:
            i = closed(t, i)
        return statement(t, i)
    if t[i:i + 1] == "#":
        m = re.compile(r"#\s*[\w.]*").match(t, i)
        return statement(t, closed(t, m.end()) if t[m.end():m.end() + 1] == "(" else m.end())
    for a, b in (("begin", "end"), ("case", "endcase"), ("casez", "endcase"), ("casex", "endcase"), ("fork", "join")):
        if word == a:
            depth = 0
            for k in re.compile(rf"\b(?:{'case|casez|casex' if b == 'endcase' else a}|{b}{'|join_any|join_none' if a == 'fork' else ''})\b").finditer(t, i):
                depth += -1 if k[0].startswith(b) else 1
                if not depth:
                    return k.end()
            return len(t)
    if word in ("unique", "unique0", "priority", "else"):
        return statement(t, w.end())
    if word in ("if", "for", "while", "repeat", "foreach", "wait"):
        at = t.find("(", i)
        end = statement(t, closed(t, at)) if at >= 0 else len(t)
        other = re.compile(r"\s*else\b").match(t, end)
        return statement(t, other.end()) if word == "if" and other else end
    if word in KINDS:
        return assertion(t, i)["end"]
    if w and (m := re.compile(r"\s*:(?!:)").match(t, w.end())):
        return statement(t, m.end())
    while i < len(t) and t[i] != ";":
        i = closed(t, i) if t[i] in "([{" else i + 1
    return i + 1


def assertion(t, i) -> dict:
    """The parts of the assertion whose keyword is at `i`: {what, body: (from, to) inside the brackets, acts: [(from, to)], end}."""
    m = re.compile(r"\w+\s*(property\b|sequence\b|final\b|#\s*0)?\s*").match(t, i)
    if t[m.end():m.end() + 1] != "(":
        return {"what": m[1] or "", "body": None, "acts": [], "end": min(len(t), t.find(";", i) + 1 or len(t))}
    stop = closed(t, m.end())
    acts, end = [], stop
    other = re.compile(r"\s*else\b")
    if not other.match(t, end) and t[end:].lstrip()[:1] != ";":
        begun, end = end, statement(t, end)
        acts.append((begun, end))
    if o := other.match(t, end):
        begun, end = o.end(), statement(t, o.end())
        acts.append((begun, end))
    if not acts:
        end = t.find(";", end) + 1 or len(t)
    return {"what": m[1] or "", "body": (m.end() + 1, stop - 1), "acts": acts, "end": end}


def procedural(t) -> list[tuple]:
    """The spans of text that are inside always, initial and final blocks, functions and tasks."""
    out, i = [], 0
    start = re.compile(r"\b(always(?:_comb|_ff|_latch)?|initial|final|function|task)\b")
    while m := start.search(t, i):
        if m[1] in ("function", "task"):
            e = re.compile(rf"\bend{m[1]}\b").search(t, m.end())
            i = e.end() if e else len(t)
        elif m[1] == "final" and re.search(r"\b(assert|assume|cover)\s*$", t[:m.start()]):
            i = m.end()
            continue
        else:
            i = max(m.end(), statement(t, m.end()))
        out.append((m.start(), i))
    return out


def split(text, pattern) -> list[str]:
    """Text split at what `pattern` matches outside of brackets; the matches themselves stand between the pieces."""
    out, last, i, p = [], 0, 0, re.compile(pattern)
    while i < len(text):
        if text[i] in "([{":
            i = closed(text, i)
        elif m := p.match(text, i):
            out += [text[last:i], m[0]]
            last = i = m.end()
        else:
            i += 1
    return [*out, text[last:]]


def peeled(text) -> str:
    text = text.strip()
    while text.startswith("(") and closed(text, 0) == len(text):
        text = text[1:-1].strip()
    return text


def plain(text) -> str:
    """A yes-or-no expression that Yosys reads with its own meaning, or No with the form that it doesn't."""
    text = text.strip()
    if not text:
        raise No("an empty expression")
    text = re.sub(r"\$sampled\b", "", text)
    if m := re.match(r"not\b(.*)", text, re.S):
        return f"!({plain(m[1])})"
    if len(halves := split(text, r"(?<![-<=|])->(?!>)")) == 3:
        return f"(!({plain(halves[0])}) || ({plain(halves[2])}))"
    for pattern, name in FORMS:
        if re.search(pattern, text):
            raise No(name if not name.isidentifier() else f"the operator {name}")
    for f in re.findall(r"\$\w+", text):
        if f not in KNOWN:
            raise No(f"the function {f}" + (", because a proof has only 0 and 1, no X" if f == "$isunknown" else ""))
    return text


def chain(text) -> list[tuple]:
    """A sequence of plain expressions a fixed number of cycles apart: [(cycles after the one before, expression)]."""
    parts, out = split(peeled(text), r"##\s*\d+"), []
    parts = parts[1:] if not parts[0].strip() and len(parts) > 1 else ["##0", *parts]
    for d, e in zip(parts[::2], parts[1::2]):
        out.append((int(d[2:]), plain(e)))
    if sum(d for d, _ in out) > 200:
        raise No("a delay of over 200 cycles")
    return out


def written(ident, kind, clock, off, body) -> tuple[str, str]:
    """(module text, a note) that checks one concurrent property on every cycle."""
    sides = split(peeled(body), r"\|->|\|=>")
    if len(sides) > 3:
        raise No("more than one implication in a property")
    n, out = 0, []
    dead = f"({off})" if off else ""

    def later(e, cycles):
        nonlocal n
        for _ in range(cycles):
            n += 1
            out.append(f"reg kx{ident}_{n} = 1'b0; always @({clock}) kx{ident}_{n} <= {f'!{dead} && ' if dead else ''}({e});")
            e = f"kx{ident}_{n}"
        return e
    match = "1'b1"
    if len(sides) == 3:
        for d, e in chain(sides[0]):
            match = later(match, d)
            match = f"({e})" if match == "1'b1" else f"({match} && ({e}))"
        if sides[1] == "|=>":
            match = later(match, 1)
    checks = []
    for d, e in chain(sides[-1]):
        match = later(match, d)
        checks.append((match, e))
        if kind == "cover":
            match = f"({match} && ({e}))"
    alive, note = f"!{dead}" if dead else "1'b1", ""
    if kind == "cover":
        test = f"cover ({match});"
        note = "Counted only when its condition really came up." if len(sides) == 3 else ""
    else:
        when = " || ".join(m for m, _ in checks)
        if not any(m == "1'b1" for m, _ in checks):
            alive = f"{alive} && ({when})"
        test = f"{kind} ({' && '.join(f'(!{m} || ({e}))' for m, e in checks) if len(checks) > 1 else checks[0][1]});"
    return f"{' '.join(out)} always @({clock}) if ({alive}) {test}", note


def read(files: dict, headers=(), every=False) -> tuple[dict, list[Prop]]:
    """(the copies, name -> text; every property) of a design's files, name -> text. `headers` are the texts of files that may be included. With `every`, macros that hold
    a plain assert are spelled out too, not only those that Yosys would refuse."""
    copies, props, known = {}, [], macros([*headers, *files.values()], every)
    for name, text in files.items():
        copies[name] = one(name, spelled_out(text, known), props)
    return copies, props


DEFINE = re.compile(r"^[ \t]*`define[ \t]+(\w+)(\([^)\n]*\))?((?:[^\n]*\\\r?\n)*[^\n]*)", re.M)


def macros(texts, every=False) -> dict:
    """Name -> (arguments, text) of each macro that holds a property with a clock or a sequence, which Yosys would refuse where it is used."""
    out, twice = {}, set()
    for text in texts:
        for m in DEFINE.finditer(text):
            body = re.sub(r"\\\r?\n", " ", bare(m[3]))
            if re.search(r"\b(assert|assume|cover|restrict)\b\s*" + (r"(\(|property\b|final\b|#)" if every else r"property\b"), body):
                got = ([a.split("=")[0].strip() for a in m[2][1:-1].split(",")] if m[2] else None, body.strip())
                if out.setdefault(m[1], got) != got:
                    twice.add(m[1])
    return {k: v for k, v in out.items() if k not in twice}             # one with two meanings depends on an `ifdef, and is left to Yosys


def spelled_out(text, known) -> str:
    """The text with those macros replaced by what they stand for, each on the line where it is used."""
    if not known:
        return text
    t, out, last = bare(text), [], 0
    inside = [m.span() for m in DEFINE.finditer(t)]
    for m in re.finditer(rf"`({'|'.join(map(re.escape, known))})\b", t):
        if m.start() < last or any(a <= m.start() < b for a, b in inside):
            continue
        names, body = known[m[1]]
        end = m.end()
        if names is not None:
            at = re.compile(r"\s*\(").match(t, end)
            if not at:
                continue
            end = closed(t, at.end() - 1)
            given = [g.strip() for g in parts(t[at.end():end - 1])]
            if len(given) != len(names):
                continue
            body = re.sub(r"``", "", re.sub(r"\b[A-Za-z_]\w*\b", lambda w: dict(zip(names, given)).get(w[0], w[0]), body))
        out += [text[last:m.start()], body, "\n" * text.count("\n", m.start(), end)]
        last = end
    return "".join([*out, text[last:]])


def one(name, text, props) -> str:
    t = bare(text)
    for m in re.finditer(r"^[ \t]*`define\b(?:[^\n]*\\\n)*[^\n]*", t, re.M):          # a macro's own text isn't an assertion until it is used
        t = t[:m.start()] + re.sub(r"[^\n]", " ", m[0]) + t[m.end():]
    edits, named = [], {}                                                               # (from, to, what stands there instead, its property)

    def blank(a, b, by=""):
        edits.append((a, b, by, None))
    modules = [(m.start(), (re.compile(r"\bendmodule\b").search(t, m.end()) or m).end()) for m in re.finditer(r"\bmodule\b", t)] or [(0, len(t))]
    home = lambda i: next((k for k, (a, b) in enumerate(modules) if a <= i < b), None)   # noqa: E731
    inside = []
    for m in re.finditer(r"\b(property|sequence)\s+([A-Za-z_]\w*)\s*(\(|;)(.*?)\bend\1\b(\s*:\s*\w+)?", t, re.S):
        if re.search(r"\b(assert|assume|cover|restrict|expect)\s*$", t[:m.start()]):
            continue
        given = m[3] == "(" and t[m.start(3) + 1:closed(t, m.start(3)) - 1].strip()
        body = None if given else m[4].split(";", 1)[-1] if m[3] == "(" else m[4]
        named[home(m.start()), m[2]] = None if body is None else re.sub(r";\s*$", "", body.strip())
        inside.append((m.start(), m.end()))
        blank(m.start(), m.end())
    clocks, offs = {}, {}
    for m in re.finditer(r"\bdefault\s+clocking\b[^@;]*@\s*(\([^)]*\)|\w+)\s*;.*?\bendclocking\b(\s*:\s*\w+)?", t, re.S):
        clocks[home(m.start())] = m[1]
        blank(m.start(), m.end())
    for m in re.finditer(r"\bdefault\s+disable\s+iff\b\s*", t):
        end = t.find(";", m.end())
        offs[home(m.start())] = peeled(t[m.end():end])
        blank(m.start(), end + 1)
    blocks = procedural(t)
    for m in re.finditer(r"\b(assert|assume|cover|restrict|expect)\b(?=\s*(\(|property\b|sequence\b|final\b|#))", t):
        i = m.start()
        if any(a <= i < b for a, b in inside):
            continue
        a = assertion(t, i)
        tag = re.search(r"\b([A-Za-z_]\w*)\s*:\s*$", t[:i])
        p = Prop(KINDS[m[1]], name, t.count("\n", 0, i) + 1, flat(text[i:a["body"][1] + 1] if a["body"] else text[i:a["end"]]), tag[1] if tag and tag[1] != "default" else "")
        props.append(p)
        steps = any(x <= i < y for x, y in blocks)
        try:
            if a["body"] is None:
                raise No("this way of writing it")
            for x, y in a["acts"]:
                did = t[x:y]
                calls = set(re.findall(r"\$\w+", did))
                rest = re.sub(r"\$\w+\s*(\([^;]*\))?|\bbegin\b|\bend\b|[;\s]", "", did)
                if rest or not calls <= QUIET:
                    raise No("an action after it that does more than print")
            body, what = t[a["body"][0]:a["body"][1]], re.sub(r"\s", "", a["what"])
            if what in ("property", "sequence"):
                by, p.note = concurrent(len(props), p.kind, body, named, home(i), clocks.get(home(i)), offs.get(home(i)), steps)
                start = tag.start() if tag and not steps else i
            else:
                by, start = f"{p.kind} ({plain(body)});", i
            edits.append((start, a["end"], by, p))
        except No as no:
            p.why_not = str(no)
            if steps:                                                   # a statement must stay where one is expected: one that says nothing, found again by its place
                edits.append((i, a["end"], f"{p.kind} (1'b1);", p))
            else:
                blank(tag.start() if tag else i, a["end"])
    out, last = [], 0
    for a, b, by, p in sorted(edits, key=lambda e: e[0]):
        if a < last:
            continue
        out.append(text[last:a])
        if p:
            so_far = "".join(out)
            at = re.search(rf"\b{p.kind} \(", by).start()
            p.at = (so_far.count("\n") + 1, len(so_far) - (so_far.rfind("\n") + 1) + at + 1)
        out.append(by + "\n" * text.count("\n", a, b))
        last = b
    out.append(text[last:])
    return "".join(out)


def concurrent(ident, kind, body, named, at, clock, off, steps) -> tuple[str, str]:
    for _ in range(9):                                                                  # names stand for their text, which can have names in it
        got = re.sub(r"(?<![.$`\w])[A-Za-z_]\w*", lambda m: swap(m, named, at), body)
        if got == body:
            break
        body = got
    body = peeled(body)
    if m := re.match(r"@\s*", body):
        i = m.end()
        end = closed(body, i) if body[i:i + 1] == "(" else re.compile(r"\w*").match(body, i).end()
        clock, body = body[i:end], peeled(body[end:])
    if m := re.match(r"disable\s+iff\s*(?=\()", body):
        end = closed(body, m.end())
        off, body = peeled(body[m.end():end]), body[end:]
    if off:
        off = plain(off)
    sides = split(peeled(body), r"\|->|\|=>")
    if steps:
        if len(sides) > 3 or sides[1:2] == ["|=>"] or "##" in body:
            raise No("a property with cycles in it, inside an always block. Move it out of the block")
        test = plain(peeled(sides[0])) if len(sides) == 1 else f"({plain(sides[0])}) && ({plain(sides[2])})" if kind == "cover" else f"!({plain(sides[0])}) || ({plain(sides[2])})"
        when = " && ".join([*([f"!({off})"] if off else []), *([f"({plain(sides[0])})"] if len(sides) == 3 else [])])
        return f"begin if ({when}) {kind} ({test}); end" if when else f"{kind} ({test});", ""
    if not clock:
        if not re.search(r"##|\|=>|\|->|\$(past|rose|fell|stable|changed)\b", body) and not off:
            return f"always @* {kind} ({plain(body)});", "It names no clock, so it is checked in every cycle."
        raise No("a property without a clock: add @(posedge clk)")
    clock = flat(peeled(clock))
    if not re.fullmatch(r"(posedge|negedge) [\w.\[\]]+", clock):
        raise No(f"the clock @({clock}): only posedge or negedge of one signal")
    return written(ident, kind, clock, off, body)


def swap(m, named, at):
    if (at, m[0]) not in named:
        return m[0]
    body = named[at, m[0]]
    if body is None:
        raise No(f"{m[0]}, because a property or sequence with arguments isn't read")
    return f"({body})" if not body.lstrip().startswith("@") else body
