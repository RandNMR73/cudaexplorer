"""Rules that need no writing: the person names a signal or an interface and gets a check. Each is a small Verilog module beside the design, which is not changed.

    fifo(PUSH, POP, DEPTH [, COUNT])        never takes a word when it is full, never gives one when it is empty, and COUNT is right
    order(PUSH, IN, POP, OUT, DEPTH)        words come out as they went in, in the same order
    handshake(VALID, READY [, DATA ...])    once VALID is up it stays up, and DATA stays as it is, until READY
    onehot(X)  onehot0(X)                   exactly one bit is set; at most one
    range(X, LOW, HIGH)                     stays between them
    written(MEMORY, WHEN)                   while WHEN holds, no word is read that was never written
    always(X)                               anything that must hold in every cycle

PUSH, WHEN and the like are Verilog expressions over the design's signals, also those inside a block: u_queue.count. With `assume` before it, a rule is something the
world outside promises, not something to prove: assume handshake(in_valid, in_ready, in_data). With `guess` before it, it is the stage's own suggestion: when it
breaks, that is told as a guess that was wrong and not as a fault."""
from __future__ import annotations

import difflib
import re

from chipsuite import Refused
from chipsuite.verilog import closed, parts

from .net import number

NAME = r"[A-Za-z_]\w*(?:(?:\[\d+\])*\.[A-Za-z_]\w*)*"
TOKEN = re.compile(rf"(\d*'[sS]?[bBdDhHoO][0-9a-fA-F_]+|\d\w*)|(\$\w+)|({NAME})")
TAKES = {"fifo": (3, 4), "order": (5, 5), "handshake": (2, 9), "onehot": (1, 1), "onehot0": (1, 1), "range": (3, 3), "written": (2, 2), "always": (1, 1)}
FORM = {"fifo": "fifo(PUSH, POP, DEPTH) or fifo(PUSH, POP, DEPTH, COUNT)", "order": "order(PUSH, IN_DATA, POP, OUT_DATA, DEPTH)", "handshake": "handshake(VALID, READY, DATA ...)", "onehot": "onehot(SIGNAL)",
        "onehot0": "onehot0(SIGNAL)", "range": "range(SIGNAL, LOW, HIGH)", "written": "written(MEMORY, WHEN)", "always": "always(EXPRESSION)"}


def wanted(text) -> list[tuple]:
    """[(as written, assume or assert, name, [arguments])] from rules with a ; or a new line between them."""
    out, at = [], 0
    while m := re.compile(r"[\s;]*([^\s;(][^(;\n]*)").match(text, at):
        words = m[1].split()
        kind = "assume" if words[0] == "assume" and len(words) > 1 else "assert"
        guess = words[0] == "guess" and len(words) > 1
        name = words[-1]
        if name == "assume":                                            # assume(X) is short for assume always(X)
            kind, name = "assume", "always"
        if name not in TAKES or len(words) > 1 + (kind == "assume" or guess) or text[m.end():m.end() + 1] != "(":
            raise Refused(f"There is no rule {m[1].strip()!r}. There are: {'; '.join(FORM.values())}.")
        end = closed(text, m.end())
        given = [p.strip() for p in parts(text[m.end() + 1:end - 1])]
        if not TAKES[name][0] <= len(given) <= TAKES[name][1]:
            raise Refused(f"{name} is written {FORM[name]}.")
        out.append((" ".join(text[m.start(1):end].split()), kind, name, given))
        at = end
        if re.compile(r"\s*[^\s;]").match(text, at) and "\n" not in text[at:].lstrip(" ")[:1]:
            raise Refused(f"Put a ; between two rules, after {out[-1][0]}.")
    return out


def bare(text) -> str:
    """A rule without what is before it, to tell whether two are the same."""
    return re.sub(r"^\s*(guess|assume)\b|\s", "", text)


class Checker:
    """One rule as a Verilog module, with the bits of the design that its ports are tied to."""

    def __init__(self, n, rule, net, constants):
        self.text, self.kind, self.rule, given = rule
        self.guess, self.text = self.text.startswith("guess ") and self.kind == "assert", re.sub(r"^guess ", "", self.text)
        self.module, self.net, self.constants = f"kx_rule{n}", net, constants
        self.ports, self.lines, self.titles, self.line_of = {}, [], [], None
        self.args = [g if self.rule == "written" and i == 0 else self.expression(g) for i, g in enumerate(given)]
        self.given = given
        getattr(self, self.rule)(*self.args)

    def expression(self, text) -> str:
        if not re.fullmatch(r"[\w\s.$'\[\]:!&|^~()<>=+*%?{},-]+", text):
            raise Refused(f"{self.text}: {text!r} can't be used here. Write signals, numbers, and Verilog's operators.")
        names = self.net.names

        def swap(m):
            if m[1]:
                return m[1]
            if m[2]:
                if m[2] not in ("$onehot", "$onehot0", "$countones", "$past", "$stable", "$rose", "$fell"):
                    raise Refused(f"{self.text}: {m[2]} can't be used here.")
                return m[2]
            if m[3] in names:
                port = next((p for p, n in self.ports.items() if n == m[3]), None) or f"p{len(self.ports)}"
                self.ports[port] = m[3]
                return port
            if m[3] in self.constants:
                return f"({int(self.constants[m[3]])})"
            shown = list(self.net.shown())
            near = difflib.get_close_matches(m[3], shown, 1) or [n for n in shown if n.endswith("." + m[3])][:1]
            raise Refused(f"{self.text}: the design has no signal {m[3]}." + (f" Did you mean {near[0]}?" if near else f" It has: {', '.join(shown[:30])}."))
        return "(" + TOKEN.sub(swap, text) + ")"

    def check(self, title, test, when="1'b1", why=""):
        name = f"kx_c{len(self.titles)}"
        self.titles.append((name, title, why))
        self.lines.append(f"  always @* if (!rst && ({when})) {name}: {self.kind} ({test});")

    def step(self, *lines):
        self.lines += [f"  always @(EDGE clk) {x}" for x in lines]

    def width(self, text) -> int:
        """Bits of an argument that is one signal, or a part of it."""
        m = re.fullmatch(rf"({NAME})\s*(?:\[\s*(\d+)\s*(?::\s*(\d+)\s*)?\])?", text)
        if not m or m[1] not in self.net.names:
            raise Refused(f"{self.text}: {text} should be one signal of the design.")
        if m[2]:
            return int(m[2]) - int(m[3]) + 1 if m[3] else 1
        return len(self.net.names[m[1]]["bits"])

    def whole(self, text, what) -> int:
        text = text.strip("() ")
        if not text.isdigit() or not 0 < int(text) < 1 << 20:
            raise Refused(f"{self.text}: {what} should be a whole number, not {text}.")
        return int(text)

    # --- the rules

    def always(self, x):
        self.check(self.given[0], x)

    def onehot(self, x):
        self.width(self.given[0])
        self.check(f"exactly one bit of {self.given[0]} is set", f"$onehot({x})")

    def onehot0(self, x):
        self.width(self.given[0])
        self.check(f"at most one bit of {self.given[0]} is set", f"$onehot0({x})")

    def range(self, x, low, high):
        test = f"{x} <= {high}" if low.strip("() ") == "0" else f"{x} >= {low} && {x} <= {high}"
        self.check(f"{self.given[0]} stays between {self.given[1]} and {self.given[2]}", test)

    def handshake(self, valid, ready, *data):
        v, r = self.given[:2]
        self.lines.append("  reg held = 1'b0;")
        self.step(f"held <= !rst && {valid} && !{ready};")
        self.check(f"{v} stays up until {r}", valid, "held", f"{v} went down before {r} had come.")
        for i, (d, name) in enumerate(zip(data, self.given[2:])):
            self.lines.append(f"  reg [{self.width(name) - 1}:0] was{i};")
            self.step(f"was{i} <= {d};")
            self.check(f"{name} stays as it is while {v} waits for {r}", f"{d} == was{i}", "held", f"{name} changed while {v} was up and {r} had not come.")

    def model(self, push, pop, depth) -> str:
        """A count of its own of what is inside, from what goes in and out."""
        n = self.whole(depth, "DEPTH")
        self.lines.append(f"  reg [{(n + 1).bit_length() - 1}:0] level = 0;")
        self.step(f"if (rst) level <= 0; else if ({push} && !{pop}) level <= level > {n} ? level : level + 1; else if ({pop} && !{push} && level != 0) level <= level - 1;")
        return str(n)

    def fifo(self, push, pop, depth, count=None):
        n = self.model(push, pop, depth)
        self.check(f"never takes a word when all {n} are full", f"level < {n}", f"{push} && !{pop}", "A word went in while it was full, so one is lost.")
        self.check("never gives a word when it is empty", "level != 0", pop, "A word came out while it was empty. If it is meant to hand a word straight through in one cycle, this rule doesn't fit it.")
        if count:
            self.check(f"{self.given[3]} is the number of words inside", f"{count} == level", why=f"{self.given[3]} is not what went in less what came out.")

    def order(self, push, into, pop, out, depth):
        n = self.model(push, pop, depth)
        w = self.width(self.given[1])
        self.lines += ["  wire pick = $anyseq;", "  reg has = 1'b0;", f"  reg [{w - 1}:0] word;", f"  reg [{(int(n) + 1).bit_length() - 1}:0] ahead;"]
        # any one word is followed: the solver chooses which, so what holds for it holds for all
        self.step(f"if (rst) has <= 0; else if (!has && {push} && pick) begin has <= 1; word <= {into}; ahead <= level - {pop}; end else if (has && {pop}) begin if (ahead == 0) has <= 0; else ahead <= ahead - 1; end")
        self.check(f"{self.given[3]} gives the words of {self.given[1]} in their order", f"{out} == word", f"has && {pop} && ahead == 0", "The word that came out is not the one that went in at its place.")

    def written(self, memory, when):
        have = self.net.memories()
        if memory not in have:
            raise Refused(f"{self.text}: the design has no memory {memory}." + (f" It has: {', '.join(have)}." if have else " It has none."))
        cell = have[memory]
        p, w = cell["parameters"], cell["connections"]
        size, a, off, bits = number(p["SIZE"]), number(p["ABITS"]), number(p["OFFSET"]), number(p["WIDTH"])
        if re.search("1", str(p.get("INIT", "")).replace("x", "")) or "0" in str(p.get("INIT", "")).replace("x", ""):
            raise Refused(f"{self.text}: {memory} starts with contents, so every word of it counts as written.")
        reads, writes = number(p["RD_PORTS"]), number(p["WR_PORTS"])

        def port(bits_of):
            name = f"p{len(self.ports)}"
            self.ports[name] = list(bits_of)
            return name
        self.lines += [f"  wire [{a - 1}:0] at = $anyconst;", "  reg has = 1'b0;"]
        puts = []
        for i in range(writes):
            puts.append(f"({port(w['WR_ADDR'][i * a:(i + 1) * a])} == at && |{port(w['WR_EN'][i * bits:(i + 1) * bits])})")
        self.step(f"if ({' || '.join(puts) or '0'}) has <= 1;")
        for i in range(reads):
            on = port(w["RD_EN"][i:i + 1])
            self.check(f"{memory} is read only where it was written" + (f" (read port {i + 1})" if reads > 1 else ""), "has",
                       f"{when} && {on} && {port(w['RD_ADDR'][i * a:(i + 1) * a])} == at && at >= {off} && at < {off + size}", f"A word of {memory} was read that nothing had written since the start.")

    # --- as Verilog, and in the design

    def verilog(self, edge) -> str:
        size = lambda n: len(n if isinstance(n, list) else self.net.names[n]["bits"])    # noqa: E731
        ports = ["input clk", "input rst", *(f"input [{size(n) - 1}:0] {p}" for p, n in self.ports.items())]
        about = [f"  // {p}: {n}" for p, n in self.ports.items() if isinstance(n, str)]
        return "\n".join([f"// {self.text}", f"module {self.module}({', '.join(ports)});", *about, *(x.replace("EDGE", edge) for x in self.lines), "endmodule", ""])

    def tie(self, net, clock, reset):
        """Put it into a design: `net` is the one to change, `reset` a bit that is 1 while the design is held in reset."""
        ports = {"clk": [clock if clock is not None else "0"], "rst": [reset], **{p: n if isinstance(n, list) else net.names[n]["bits"] for p, n in self.ports.items()}}
        net.cell(self.module, self.module, {}, "i" * len(ports), **ports)


# --- which rules fit a design, by its names. Only ever offered: nothing is checked that nobody asked for

def fitting(net, reset) -> list[dict]:
    """[{rule, why}], the ones that a design's names and counters ask for. A counter's `rule` can come with `tighter`: the same rule with one less, in case the design goes one too far."""
    shown, ways, out = net.shown(), {n: p["direction"] for n, p in net.ports.items()}, []
    size = lambda n: len(shown[n])                                      # noqa: E731
    faces = []
    for v in shown:
        m = re.fullmatch(r"(.*?)(t?)(valid|vld)(_?[io])?", v)
        if not m or size(v) != 1:
            continue
        head, tail = m[1] + m[2], m[4] or ""
        r = next((head + w + t for w in ("ready", "rdy") for t in (tail, tail.translate(str.maketrans("io", "oi"))) if head + w + t in shown), None)
        if r and "." not in v:
            data = [n for n in shown if n not in (v, r) and head.strip("_") and n.startswith(head) and re.search(r"data|payload|last|addr|user|keep|strb|id", n[len(head):]) and "." not in n]
            faces.append((v, r, data))
    for v, r, data in faces:
        if ways.get(v) == "input":
            out.append({"rule": f"assume handshake({', '.join([v, r, *data])})", "why": f"{v} comes from outside: promise that it keeps to the rules"})
        else:
            out.append({"rule": f"handshake({', '.join([v, r, *data])})", "why": f"{v} and {r} are a handshake"})
    into, from_ = ([f for f in faces if ways.get(f[0]) == w] for w in ("input", "output"))
    mems = net.memories()
    if len(into) == len(from_) == len(mems) == 1:
        (iv, ir, idata), (ov, _or, odata) = into[0], from_[0]
        depth, name = number(next(iter(mems.values()))["parameters"]["SIZE"]), next(iter(mems))
        count = next((n for n in shown if re.search(r"(^|\.)(count|level|used|fill|usedw|occupancy)$", n)), None)
        push, pop = f"{iv} && {ir}", f"{ov} && {_or}"
        out.append({"rule": f"fifo({push}, {pop}, {depth}{', ' + count if count else ''})", "why": f"words go in and out, and {name} holds {depth}"})
        if len(idata) == len(odata) == 1 and size(idata[0]) == size(odata[0]):
            out.append({"rule": f"order({push}, {idata[0]}, {pop}, {odata[0]}, {depth})", "why": "what goes in first should come out first"})
        out.append({"rule": f"written({name}, {ov})", "why": f"{name} holds nothing at the start"})
    registers, makes = {tuple(c["connections"]["Q"]): c for c in net.registers().values()}, net.makers()
    had: set = set()                                                    # a register seen through the ports of blocks has several names, and the outermost will do
    for n, w in sorted(shown.items(), key=lambda x: x[0].count(".")):
        if 2 < len(w) <= 64 and re.search(r"one_?hot|(^|[._])(grant|gnt)s?(_|$)", n):
            out.append({"rule": f"onehot0({n})", "why": f"{n} sounds like a choice of one"})
        if tuple(w) in registers and len(w) > 1 and tuple(w) not in had:
            had.add(tuple(w))
            fits = [{"rule": f"range({n}, 0, {top})", "why": why} for top, why in kept(net, w, registers, makes) if 0 < top < (1 << len(w)) - 1]
            if fits:
                out.append({**fits[-1], **({"tighter": fits[0]} if len(fits) > 1 else {})})
    seen: set = set()
    out = [r for r in out if not (r["rule"] in seen or seen.add(r["rule"]))][:16]
    for r in [*out, *(r["tighter"] for r in out if "tighter" in r)]:
        if not r["rule"].startswith("assume "):
            r["rule"] = "guess " + r["rule"]
    return out


OPPOSITE = {"$lt": "$gt", "$gt": "$lt", "$le": "$ge", "$ge": "$le"}


def compared(net, bits, among=None) -> list[tuple]:
    """[(the comparison as the signal sees it, the number)] for each comparison of this signal with a number. `among` are the bits whose cells count."""
    got = []
    for c in net.cells.values():
        if c["type"] in ("$logic_not", "$reduce_bool", "$reduce_or") and (among is None or c["connections"]["Y"][0] in among) and c["connections"]["A"][:len(bits)] == list(bits):
            got.append(("$eq" if c["type"] == "$logic_not" else "$ne", 0))                 # how Yosys writes == 0 and != 0
        if c["type"] in ("$eq", "$ne", "$lt", "$le", "$gt", "$ge") and (among is None or c["connections"]["Y"][0] in among):
            for me, other in (("A", "B"), ("B", "A")):
                mine, w = c["connections"][me], c["connections"][other]
                if mine[:len(bits)] == list(bits) and all(b == "0" for b in mine[len(bits):]) and all(b in ("0", "1") for b in w):
                    got.append((OPPOSITE.get(c["type"], c["type"]) if me == "B" else c["type"], int("".join(reversed(w)), 2)))
    return got


def limit(net, bits):
    """The largest number that the design compares this signal with."""
    return max((n for _, n in compared(net, bits)), default=None)


def counts(makes, cell):
    """What a register can become, when the design itself decides that: (the numbers it is set to, whether it is stepped). None when it also takes a value from elsewhere, such as an input: then
    nothing here says how large that is."""
    q, d = list(cell["connections"]["Q"]), cell["connections"]["D"]
    seen, numbers, steps = set(), set(), []
    for k in ("ARST_VALUE", "SRST_VALUE"):
        if k in cell["parameters"]:
            numbers.add(number(cell["parameters"][k]))

    def small(w):
        return all(b == "0" for b in w[1:])

    def look(w, depth=0) -> bool:
        w = list(w)
        while len(w) > len(q) and w[-1] == "0":
            w.pop()
        if all(b in ("0", "1", "x") for b in w):
            numbers.add(int("".join("1" if b == "1" else "0" for b in reversed(w)), 2))
            return True
        if w == q[:len(w)]:
            return len(w) == len(q)
        if tuple(w) in seen:
            return True
        seen.add(tuple(w))
        c = makes.get(w[0])
        if c is None or depth > 200:
            return False
        p = c["connections"]
        out = p.get("Y", [])
        at = out.index(w[0]) if w[0] in out else 0
        if out[at:at + len(w)] != w:
            return False
        if c["type"] == "$pos" and not number(c["parameters"]["A_SIGNED"]):                 # the same with zeros in front
            return look([*p["A"], *["0"] * len(out)][at:at + len(w)], depth + 1)
        if c["type"] == "$mux":
            return look(p["A"][at:at + len(w)], depth + 1) and look(p["B"][at:at + len(w)], depth + 1)
        if c["type"] == "$pmux":
            n = len(out)
            return all(look(x[at:at + len(w)], depth + 1) for x in [p["A"], *(p["B"][i:i + n] for i in range(0, len(p["B"]), n))])
        if c["type"] in ("$add", "$sub") and not at:
            a, b = p["A"], p["B"]
            if c["type"] == "$add" and (small(a) or all(x in ("0", "1") for x in a)):
                a, b = b, a
            if small(b):                                                # by one, or by a bit
                steps.append(c["type"])
                return look(a[:len(w)], depth + 1)
        return False
    return (numbers, steps) if look(d) else None


def kept(net, bits, registers, makes) -> list[tuple]:
    """[(top, why)], the tightest first: the largest values that a register may be meant to reach, when the design itself keeps it down. It has to be only set to numbers and stepped, and what it
    becomes next has to depend on a comparison with the limit."""
    tops, whys = set(), {}
    c = registers[tuple(bits)]
    out = counts(makes, c)
    if out is None:
        return []
    numbers, steps = out
    top = max(numbers, default=0)
    if not steps:
        return [(top, f"the design only ever sets it to {', '.join(map(str, sorted(numbers)))}" if len(numbers) < 9 else "the design only ever sets it to numbers")]
    tests = compared(net, bits, set(net.causes(c["connections"]["D"], 0)))
    if not tests:
        return []
    SIGN = {"$eq": "==", "$ne": "!=", "$lt": "<", "$le": "<=", "$gt": ">", "$ge": ">="}
    for kind, n in tests:
        # stopped or turned at n: it gets there. Let past n only when it is n or less: it gets to n + 1, which may be one too far
        for t in ({n, n + 1} if kind in ("$le", "$gt") else {n}):
            tops.add(t)
            whys.setdefault(t, f"the design steps it, and looks whether it is {SIGN[kind]} {n}")
    most = max(tops | {top})
    if top == most:
        return [(top, f"the design sets it to {top} and steps it")]
    return [(t, whys[t]) for t in (most - 1, most) if t in tops and t >= top]
