"""SystemVerilog for Yosys. Yosys's own reader knows only part of the language: no import in a module's header, no structs in patterns, no arrays as ports. Verilator
reads all of it and can print what it understood as a tree, with every parameter, type and width settled. This turns that tree into the plain Verilog that Yosys does
read, and remembers which piece of it came from which line and column of the source.

It knows a fixed list of things and refuses, at its line, anything that isn't on it: nothing is ever left out in silence, except what makes no gates (prints,
assertions, and the checks Verilator adds). tests/test_reader.py has Yosys prove the result equal to its own reading, for designs that both can read."""
from __future__ import annotations

import bisect
import json
import re
from pathlib import Path

from chipsuite import Refused

TWO = {"AND": "&", "OR": "|", "XOR": "^", "ADD": "+", "SUB": "-", "MUL": "*", "DIV": "/", "MODDIV": "%", "EQ": "==", "NEQ": "!=", "EQCASE": "===", "NEQCASE": "!==",
       "LT": "<", "GT": ">", "LTE": "<=", "GTE": ">=", "SHIFTL": "<<", "SHIFTR": ">>", "LOGAND": "&&", "LOGOR": "||"}
SIGNED = {"MULS": "*", "DIVS": "/", "MODDIVS": "%", "LTS": "<", "GTS": ">", "LTES": "<=", "GTES": ">=", "SHIFTRS": ">>>"}
ONE = {"NOT": "~", "LOGNOT": "!", "NEGATE": "-", "REDAND": "&", "REDOR": "|", "REDXOR": "^"}
WIDE = {"int": 32, "integer": 32, "byte": 8, "shortint": 16, "longint": 64, "time": 64, "logic": 1, "bit": 1}
NOTHING = {"DISPLAY", "STOP", "FINISH", "COMMENT", "TYPEDEF", "FUNC", "INITIALAUTOMATICSTMT", "COVERINC", "COVERDECL", "COVER", "MODPORT", "PRAGMA"}
WORDS = {"JUMPGO": "a jump", "VARXREF": "a name inside another module", "DELAY": "a delay", "FTASKREF": "a task", "TASKREF": "a task", "FORK": "a fork", "IFACE": "an interface",
         "CLASS": "a class", "EVENTCONTROL": "a wait for an event", "SLICESEL": "a slice of an array", "IFACEREFDTYPE": "an interface"}
MOST_TURNS = 200_000


def val(text):
    """The width, and the value when it has no x or z, of a constant as Verilator writes it: 32'sh8, 3'b1zz."""
    m = re.fullmatch(r"(\d+)'(s?)([hbd])([0-9a-fxz_?]+)", text)
    if not m:
        return None
    base, digits = {"h": 16, "b": 2, "d": 10}[m[3]], m[4].replace("_", "")
    return int(m[1]), (int(digits, base) if not re.search("[xz?]", digits) else None), m[3], digits


def signed(v, w):
    return v - (1 << w) if v >> (w - 1) & 1 else v


class Plain:
    """The plain Verilog of one design. `text` is what Yosys reads; `origin(line, col, line, col)` says where a piece of it came from."""

    def __init__(self, tree, meta):
        self.files = {k: v["realpath"] for k, v in meta["files"].items()}
        self.at, self.types = {}, {}
        self.assigned, self.loops, self.spread = set(), set(), {}
        self.index(tree)
        self.mods = [m for m in tree["modulesp"] if m["type"] == "MODULE"]
        self.lines, self.spans, self.arrays, self.params = [], [], {}, {}
        self.titles = {m["name"]: m.get("origName") or m["name"] for m in self.mods}
        for m in tree["modulesp"]:
            if m["type"] in ("IFACE", "CLASS", "PRIMITIVE") and not m["name"].startswith("std"):
                self.no(m)
        for m in self.mods:
            self.module(m)
        self.text = "\n".join(self.lines) + "\n"
        self.starts = sorted(self.spans)

    def index(self, n):
        todo = [n]
        while todo:
            n = todo.pop()
            if isinstance(n, list):
                todo += n
            elif isinstance(n, dict):
                if "addr" in n:
                    self.at[n["addr"]] = n
                if n.get("type") in ("ASSIGN", "ASSIGNDLY", "READMEM"):
                    self.assigned |= self.named(n.get("lhsp") or n.get("memp"), "WR")
                if n.get("type") == "LOOP":                             # its counters: what its test reads and its turns set
                    tests = [x["condp"] for x in n.get("stmtsp", []) if x["type"] == "LOOPTEST"]
                    self.loops |= self.named(tests) & self.named([x["lhsp"] for x in self.under(n, "ASSIGN")])
                todo += [v for v in n.values() if isinstance(v, (list, dict))]

    @staticmethod
    def under(n, kind):
        """Every node of a kind in `n`."""
        out, todo = [], [n]
        while todo:
            n = todo.pop()
            if isinstance(n, dict):
                if n.get("type") == kind:
                    out.append(n)
                n = n.values()
            todo += [v for v in n if isinstance(v, (list, dict))]
        return out

    def named(self, n, access=None):
        return {v["varp"] for v in self.under(n, "VARREF") if access in (None, v.get("access"))}

    def where(self, n):
        """(file, line, column, last line, last column) in the source. A block's own place is only its first word, so it is stretched over what is in it."""
        f, a, b = n["loc"].split(",")
        first, last = tuple(map(int, a.split(":"))), tuple(map(int, b.split(":")))
        if n["type"] in ("ALWAYS", "INITIAL", "IF", "CASE", "CASEITEM"):
            if n["addr"] not in self.spread:
                todo, ends = [n], [last]
                while todo:
                    x = todo.pop()
                    if isinstance(x, dict):
                        g, _, e = x["loc"].split(",") if "loc" in x else ("", "", "")
                        if g == f:
                            ends.append(tuple(map(int, e.split(":"))))
                        x = x.values()
                    todo += [v for v in x if isinstance(v, (list, dict))]
                self.spread[n["addr"]] = max(ends)
            last = self.spread[n["addr"]]
        return (self.files.get(f, f), *first, *last)

    def no(self, n, what=None):
        file, line = self.where(n)[:2]
        raise Refused(f"{Path(file).name}:{line} uses {what or WORDS.get(n['type'], n['type'].lower())}, which this stage can't turn into gates.")

    # --- types

    def shape(self, addr, n):
        """(sizes of its unpacked arrays, bits of one element, the first index of each array)"""
        t, dims, lows = self.at[addr], [], []
        while t["type"] in ("UNPACKARRAYDTYPE", "REFDTYPE", "CONSTDTYPE"):
            if t["type"] == "UNPACKARRAYDTYPE":
                a, b = map(int, re.fullmatch(r"\[(-?\d+):(-?\d+)\]", t["declRange"]).groups())
                dims.append(abs(a - b) + 1)
                lows.append(min(a, b))
            t = self.at[t["refDTypep"]]
        return dims, self.bits(t, n), lows

    def bits(self, t, n):
        kind = t["type"]
        if kind == "BASICDTYPE":
            if "range" in t:
                a, b = map(int, t["range"].split(":"))
                return abs(a - b) + 1
            if t.get("keyword") in WIDE:
                return WIDE[t["keyword"]]
        elif kind == "PACKARRAYDTYPE":
            a, b = map(int, re.fullmatch(r"\[(-?\d+):(-?\d+)\]", t["declRange"]).groups())
            return (abs(a - b) + 1) * self.bits(self.at[t["refDTypep"]], n)
        elif kind in ("STRUCTDTYPE", "UNIONDTYPE") and t.get("packed"):
            sizes = [self.bits(m, n) for m in t.get("membersp", [])]
            return sum(sizes) if kind == "STRUCTDTYPE" else max(sizes)
        elif kind in ("REFDTYPE", "ENUMDTYPE", "MEMBERDTYPE", "CONSTDTYPE"):
            return self.bits(self.at[t["refDTypep"]], n)
        self.no(n, f"the type {t.get('keyword') or t.get('name') or kind.lower()}")

    def width(self, n):
        if "widthConst" in n:
            return n["widthConst"]
        if n["type"] == "CONST":
            return val(n["name"])[0]
        dims, w, _ = self.shape(n["dtypep"], n)
        for d in dims:
            w *= d
        return w

    # --- writing: \1 number \2 text \3 marks a piece that came from node `number`

    def mark(self, n, text):
        self.nodes.append(n)
        return f"\1{len(self.nodes) - 1}\2{text}\3"

    def put(self, text, n=None):
        """One line. Where each marked piece begins and ends in it is kept."""
        self.pending.append(self.mark(n, text) if n else text)

    def flush(self):
        for raw in "\n".join(self.pending).split("\n"):
            out, col, opened = [], 1, []
            for piece in re.split("(\1\\d+\2|\3)", raw):
                if piece[:1] == "\1":
                    opened.append((int(piece[1:-1]), col))
                elif piece == "\3":
                    k, was = opened.pop()
                    self.spans.append((len(self.lines) + 1, was, len(self.lines) + 1, col, self.where(self.nodes[k])))
                else:
                    out.append(piece)
                    col += len(piece)
            self.lines.append("".join(out))

    def origin(self, a, b, c, d):
        """Where the text from line a, column b to line c, column d came from: the smallest piece that holds it. None when nothing does."""
        if c != a:                                                      # a block: its first line says which
            here = [s for s in self.starts[bisect.bisect_left(self.starts, (a,)):bisect.bisect_left(self.starts, (a + 1,))]]
            return max(here, key=lambda s: s[3] - s[1])[4] if here else None
        best = None
        i = bisect.bisect_right(self.starts, (a, b + 1))
        while i and self.starts[i - 1][0] == a:
            i -= 1
            _, s, _, e, at = self.starts[i]
            if s <= b and (c, d) <= (a, e) and (best is None or e - s < best[0]):
                best = (e - s, at)
        return best[1] if best else None

    # --- a module

    def module(self, m):
        self.names, self.taken, self.memories = {}, set(), None
        self.uses, self.flags, self.helpers, self.funcs = {}, 0, {}, {}
        self.nodes, self.pending = [], []
        self.body(m)                                                    # once to see how each array is used, and once to write it down
        self.memories = {v for v, how in self.uses.items() if how["turning"] and not how["whole"] and not how["loose"]}
        self.names, self.taken, self.nodes, self.pending, self.flags, self.helpers, self.funcs = {}, set(), [], [], 0, {}, {}
        self.body(m)
        self.flush()

    def body(self, m):
        self.env, self.extra, flat = {}, [], []

        def walk(items, path):
            for n in items:
                if n["type"] == "GENBLOCK":
                    walk(n.get("itemsp", []), f"{path}{n['name']}.")
                else:
                    flat.append((n, path))
        walk(m.get("stmtsp", []), "")
        self.mod = m["name"]
        ports = [n for n, _ in flat if n["type"] == "VAR" and n.get("varType") in ("PORT", "WIRE") and n.get("direction") in ("INPUT", "OUTPUT", "INOUT")]
        self.params[self.mod] = {n["name"]: val(n["valuep"][0]["name"])[1] for n, _ in flat if n["type"] == "VAR" and n.get("varType") == "GPARAM" and n.get("valuep") and n["valuep"][0]["type"] == "CONST"
                                 and val(n["valuep"][0]["name"])}
        for n, path in flat:
            if n["type"] == "VAR":
                self.name(n, path)
        self.put(f"module \\{self.mod} ({', '.join(self.names[p['addr']] for p in ports)});", m)
        for n, _ in flat:
            if n["type"] == "VAR":
                self.declare(n, n in ports)
        mark = len(self.pending)
        for n, path in flat:
            self.item(n, path)
        self.pending[mark:mark] = [*self.extra, *(h for h in self.helpers.values())]
        self.put("endmodule")

    def name(self, n, path=""):
        want = path + n["name"].replace(" ", "_")
        k, got = 2, want
        while got in self.taken:
            got, k = f"{want}${k}", k + 1
        self.taken.add(got)
        self.names[n["addr"]] = f"\\{got} "
        return self.names[n["addr"]]

    def declare(self, n, port=False, kind=None):
        """A variable. An array is one long vector, unless it is only ever reached one element at a time, and not always the same ones: then it is a memory."""
        if n.get("isParam") or n.get("varType") == "GENVAR":
            if n.get("valuep") and n["valuep"][0]["type"] in ("CONSARRAY", "INITARRAY"):
                w = self.width(n)
                self.put(f"wire [{w - 1}:0] {self.names[n['addr']]} = {self.ex(n['valuep'][0])[0]};", n)
            return
        dims, w, lows = self.shape(n["dtypep"], n)
        count = 1
        for d in dims:
            count *= d
        name = self.names[n["addr"]]
        if dims:
            self.arrays[(self.mod, name[1:-1])] = {"dims": dims, "width": w, "lows": lows}
            if port:
                self.use(n["addr"])["whole"] = True
        if self.memories is not None and n["addr"] in self.memories:
            return self.put(f"reg [{w - 1}:0] {name}[0:{count - 1}];", n)
        way = {"INPUT": "input", "OUTPUT": "output reg", "INOUT": "inout"}[n["direction"]] if port else kind or ("reg" if n["addr"] in self.assigned else "wire")
        if way == "output reg" and n["addr"] not in self.assigned:
            way = "output"
        self.put(f"{way} [{w * count - 1}:0] {name};", n)

    def use(self, addr):
        return self.uses.setdefault(addr, {"turning": False, "whole": False, "loose": False})

    def item(self, n, path=""):
        kind = n["type"]
        if kind in ("VAR", "VARSCOPE") or kind in NOTHING:
            return
        self.env, self.clocked, self.first = {}, False, False
        if kind == "ALWAYS" and n.get("keyword") == "cont_assign":
            for s in n["stmtsp"]:
                if s["type"] != "ASSIGNW":
                    self.no(s)
                self.put(f"assign {self.left(s['lhsp'][0])} = {self.ex(s['rhsp'][0])[0]};", s)
        elif kind == "ASSIGNW":
            self.put(f"assign {self.left(n['lhsp'][0])} = {self.ex(n['rhsp'][0])[0]};", n)
        elif kind == "ALWAYS":
            edges = [e for t in n.get("sentreep", []) for e in t.get("sensesp", [])]
            for e in edges:
                if e.get("edgeType") not in ("POS", "NEG", "CHANGED", "ANYEDGE", "COMBO") or e.get("condp"):
                    self.no(e, "a kind of trigger")
            clocked = [e for e in edges if e["edgeType"] in ("POS", "NEG")]
            if clocked and len(clocked) != len(edges):
                self.no(n, "a trigger that mixes edges and levels")
            self.clocked = bool(clocked)
            on = " or ".join(f"{e['edgeType'].lower()}edge {self.ex(e['sensp'][0])[0]}" for e in clocked)
            self.put(f"always @({on or '*'}) begin", n)
            self.block(n.get("stmtsp", []))
            self.put("end")
        elif kind in ("INITIAL", "INITIALSTATIC"):
            self.clocked = self.first = True
            self.put("initial begin", n)
            self.block(n.get("stmtsp", []))
            self.put("end")
        elif kind == "CELL":
            pins = []
            for p in n.get("pinsp", []):
                port = self.at[p["modVarp"]]
                if port.get("isParam"):
                    continue
                e = p.get("exprp")
                outward = port["direction"] != "INPUT"
                pins.append(f".\\{port['name']} ({self.left(e[0]) if outward else self.ex(e[0])[0]})" if e else f".\\{port['name']} ()")
            if n.get("rangep"):
                self.no(n, "an array of instances")
            self.put(f"\\{n['modName']} \\{path}{n['name']} ({', '.join(pins)});", n)
        else:
            self.no(n)

    # --- statements

    clocked = first = False

    def block(self, items):
        """Statements in a row. After one that may jump out, the rest only happens if it didn't."""
        closing = 0
        for s in items:
            self.stmt(s)
            if s["type"] == "JUMPGO":
                break
            for flag in self.jumps(s) if s is not items[-1] else ():
                self.put(f"if (!{flag}) begin")
                closing += 1
        for _ in range(closing):
            self.put("end")

    targets: dict = {}

    def jumps(self, s):
        """The flags of the blocks around `s` that something in it jumps out of."""
        if not self.targets:
            return []
        found, todo = [], [s]
        while todo:
            n = todo.pop()
            if isinstance(n, list):
                todo += n
            elif isinstance(n, dict):
                if n.get("type") == "JUMPGO" and n["blockp"] in self.targets and self.targets[n["blockp"]] not in found:
                    found.append(self.targets[n["blockp"]])
                todo += [v for v in n.values() if isinstance(v, (list, dict))]
        return found

    def stmt(self, s):
        kind = s["type"]
        if kind in NOTHING:
            return None
        if kind == "VAR":
            if s["addr"] not in self.names:
                self.name(s)
                keep, self.pending = self.pending, []
                self.declare(s, kind="reg")
                self.extra += self.pending
                self.pending = keep
        elif kind == "BEGIN":
            self.block(s.get("stmtsp", []))
        elif kind in ("ASSIGN", "ASSIGNDLY"):
            return self.assign(s)
        elif kind == "IF":
            if s["condp"][0]["type"] == "CEXPR":                        # what Verilator adds to check an assertion
                return None
            text, v = self.ex(s["condp"][0])
            if v is not None:
                return self.block(s.get("thensp" if v else "elsesp", []))
            self.put(f"if ({text}) begin", s)
            self.branch(s.get("thensp", []))
            if s.get("elsesp"):
                self.put("end else begin")
                self.branch(s["elsesp"])
            self.put("end")
        elif kind == "CASE":
            how = {"CASE": "case", "CASEZ": "casez", "CASEX": "casex", "CASEINSIDE": "casez"}[s["caseType"]]
            self.put(f"{how} ({self.ex(s['exprp'][0])[0]})", s)
            for i in s.get("itemsp", []):
                conds = [self.ex(c, wild=True)[0] for c in i.get("condsp", [])]
                self.put(f"{', '.join(conds) or 'default'}: begin", i)
                self.branch(i.get("stmtsp", []))
                self.put("end")
            self.put("endcase")
        elif kind == "LOOP":
            self.loop(s)
        elif kind == "JUMPBLOCK":
            self.flags += 1
            flag = f"\\jumped${self.flags} "
            self.extra.append(f"reg {flag};")
            self.put(f"{flag} = 0;")
            was, self.targets = self.targets, {**self.targets, s["addr"]: flag}
            self.block(s.get("stmtsp", []))
            self.targets = was
        elif kind == "JUMPGO":
            self.put(f"{self.targets[s['blockp']]} = 1;", s)
        elif kind == "READMEM":
            name = s["memp"][0]
            file = s["filenamep"][0]
            if name["type"] != "VARREF" or file["type"] != "CONST" or s.get("lsbp"):
                self.no(s, "a file for part of a memory")
            self.use(name["varp"])
            self.put(f"$readmem{'h' if s.get('isHex') else 'b'}({json.dumps(file['name'].strip(chr(92) + chr(34)))}, {self.names[name['varp']]});", s)
        else:
            self.no(s)
        return None

    def branch(self, items):
        """One way of a decision that is taken while the chip runs. A loop's counter must not depend on it."""
        was = dict(self.env)
        self.block(items)
        for k, v in was.items():
            if self.env.get(k) != v:
                self.no(self.at[k], "a loop whose length depends on a signal")
        self.env = was

    def assign(self, s):
        lhs, rhs = s["lhsp"][0], s["rhsp"][0]
        if rhs["type"] == "CRESET":
            return None
        if lhs["type"] == "VARREF" and lhs["varp"] in self.loops:
            v = self.ex(rhs)[1]
            if v is None:
                self.no(s, "a loop whose length depends on a signal")
            self.env[lhs["varp"]] = v
            return None
        self.put(f"{self.left(lhs, delayed=s['type'] == 'ASSIGNDLY')} {'<=' if s['type'] == 'ASSIGNDLY' else '='} {self.ex(rhs)[0]};", s)
        return None

    def loop(self, s):
        """A loop has a fixed number of turns, or it could not become gates. Here each turn is written out."""
        ends = 0
        for turn in range(MOST_TURNS + 1):
            if turn == MOST_TURNS:
                self.no(s, f"a loop of over {MOST_TURNS:,} turns")
            over = False
            for x in s.get("stmtsp", []):
                if x["type"] == "LOOPTEST":
                    v = self.ex(x["condp"][0])[1]
                    if v is None:
                        self.no(s, "a loop whose length depends on a signal")
                    if not v:
                        over = True
                        break
                    continue
                self.stmt(x)
                for flag in self.jumps(x):
                    self.put(f"if (!{flag}) begin")
                    ends += 1
            if over:
                break
        for _ in range(ends):
            self.put("end")

    # --- places: something that has a name, or a part of it

    def place(self, n, writing=False):
        """(name, memory index or None, fixed offset, moving offsets, width) of a named thing or a part of one; None for anything else."""
        kind = n["type"]
        if kind == "VARREF":
            if n["varp"] in self.loops and n["varp"] in self.env:
                return None
            var = self.at[n["varp"]]
            if n["varp"] not in self.names:
                if not var.get("isParam"):
                    self.no(n, f"{n['name']}, from outside its module")
                self.name(var)
                keep, self.pending = self.pending, []
                self.declare(var)
                self.extra += self.pending
                self.pending = keep
            if self.shape(var["dtypep"], n)[0]:
                self.use(n["varp"])["whole"] = True
            return self.names[n["varp"]], None, 0, [], self.width(n)
        if kind == "ARRAYSEL":
            chain, at = [], n
            while at["type"] == "ARRAYSEL":
                chain.append(at["bitp"][0])
                at = at["fromp"][0]
            if at["type"] != "VARREF":
                return None
            var, (dims, w, _) = at["varp"], self.shape(self.at[at["varp"]]["dtypep"], n)
            size = [w]
            for d in dims[:0:-1]:
                size.append(size[-1] * d)
            size.reverse()                                              # bits that one step of each index moves by
            fixed, moving = 0, []
            for i, step in zip(reversed(chain), size):
                text, v = self.ex(i)
                if v is not None:
                    fixed += v * step
                else:
                    moving.append((self.long(i, text), step))
            how = self.use(var)
            how["whole"] |= len(chain) < len(dims) or bool(self.at[var].get("isParam"))
            how["turning"] |= bool(moving)
            if writing and not self.clocked or writing == "now" and not self.first:
                how["loose"] = True
            if var not in self.names:
                self.place(at)
            if self.memories is not None and var in self.memories:
                index = " + ".join([*(f"{t} * 32'd{s // w}" if s != w else t for t, s in moving), *([f"32'd{fixed // w}"] if fixed or not moving else [])])
                return self.names[var], index, 0, [], w
            return self.names[var], None, fixed, moving, self.width(n)
        if kind == "SEL":
            got = self.place(n["fromp"][0], writing)
            if not got:
                return None
            name, index, fixed, moving, _ = got
            text, v = self.ex(n["lsbp"][0])
            return (name, index, fixed + v, moving, n["widthConst"]) if v is not None else (name, index, fixed, [*moving, (self.long(n["lsbp"][0], text), 1)], n["widthConst"])
        return None

    def long(self, n, text):
        """An index in 32 bits, made longer only after it is worked out: Verilog would otherwise work it out in 32 bits."""
        w = self.width(n)
        return f"{{{32 - w}'d0, {text}}}" if w < 32 else text

    def spelled(self, got, whole):
        name, index, fixed, moving, w = got
        at = name if index is None else f"{name}[{index}]"
        if moving:
            off = " + ".join([*(f"{t} * 32'd{s}" if s != 1 else t for t, s in moving), *([f"32'd{fixed}"] if fixed else [])])
            return f"{at}[{off} +: {w}]"
        return at if whole == w and not fixed else f"{at}[{fixed + w - 1}:{fixed}]"

    def whole(self, n):
        while n["type"] == "SEL" or n["type"] == "ARRAYSEL":
            if n["type"] == "ARRAYSEL" and self.memories is not None:
                at = n
                while at["type"] == "ARRAYSEL":
                    at = at["fromp"][0]
                if at["type"] == "VARREF" and at["varp"] in self.memories:
                    return self.width(n)
            n = n["fromp"][0]
        return self.width(n)

    def left(self, n, delayed=False):
        if n["type"] == "CONCAT":
            return f"{{{self.left(n['lhsp'][0], delayed)}, {self.left(n['rhsp'][0], delayed)}}}"
        got = self.place(n, "later" if delayed else "now")
        if not got:
            self.no(n, "something that can't be assigned to")
        return self.mark(n, self.spelled(got, self.whole(n)))

    # --- expressions: (text, its value if that is known now). Everything is unsigned, and exactly as wide as Verilator says

    def ex(self, n, wild=False):
        text, v = self.ex_(n, wild)
        if v is not None:
            w = self.width(n)
            v &= (1 << w) - 1
            return f"{w}'h{v:x}", v
        return text, None

    def ex_(self, n, wild):
        kind = n["type"]
        if kind == "CONST":
            got = val(n["name"])
            if not got:
                self.no(n, "a constant that isn't a number")
            w, v, base, digits = got
            if v is None:                                               # zeros in front aren't printed, and Verilog would fill up with the first digit
                digits = digits.rjust(w if base == "b" else (w + 3) // 4, "0")
                return f"{w}'{base}{digits}", None
            return "", v
        if kind == "VARREF" and n["varp"] in self.loops and n["varp"] in self.env:
            return "", self.env[n["varp"]]
        if kind in ("VARREF", "ARRAYSEL", "SEL"):
            if kind == "VARREF":
                p = self.at[n["varp"]]
                if p.get("isParam") and p.get("valuep") and p["valuep"][0]["type"] == "CONST":
                    return self.ex_(p["valuep"][0], wild)
            got = self.place(n)
            if got:
                return self.mark(n, self.spelled(got, self.whole(n))), None
            if kind == "SEL":
                (a, x), (b, y), w = self.ex(n["fromp"][0]), self.ex(n["lsbp"][0]), n["widthConst"]
                if x is not None and y is not None:
                    return "", x >> y
                return self.mark(n, f"{w}'({a} >> {b})" if y != 0 else f"{w}'({a})"), None
            self.no(n, "part of an array that has no name")
        if kind in TWO or kind in SIGNED or kind == "EQWILD":
            (a, x), (b, y) = self.ex(n["lhsp"][0]), self.ex(n["rhsp"][0], kind == "EQWILD")
            if x is not None and y is not None:
                got = self.sum(kind, x, y, self.width(n["lhsp"][0]), self.width(n["rhsp"][0]))
                if got is not None:
                    return "", got
            if kind == "EQWILD":
                if y is None and n["rhsp"][0]["type"] != "CONST":
                    self.no(n, "a comparison with a pattern that changes")
                if y is None:
                    f = f"wild{len(self.helpers)}"
                    self.helper(f, f"function automatic \\{f} ; input [{self.width(n['lhsp'][0]) - 1}:0] a; casez (a) {b.replace('x', 'z')}: \\{f} = 1; default: \\{f} = 0; endcase endfunction")
                    return self.mark(n, f"\\{f} ({a})"), None
                return self.mark(n, f"({a} == {b})"), None
            if kind in SIGNED:
                rhs = b if kind == "SHIFTRS" else f"$signed({b})"
                return self.mark(n, f"$unsigned($signed({a}) {SIGNED[kind]} {rhs})"), None
            return self.mark(n, f"({a} {TWO[kind]} {b})"), None
        if kind in ONE:
            a, x = self.ex(n["lhsp"][0])
            if x is not None:
                w = self.width(n["lhsp"][0])
                return "", {"NOT": ~x, "LOGNOT": not x, "NEGATE": -x, "REDAND": x == (1 << w) - 1, "REDOR": x != 0, "REDXOR": bin(x).count("1") & 1}[kind] + 0
            return self.mark(n, f"({ONE[kind]}{a})"), None
        if kind in ("EXTEND", "EXTENDS"):
            a, x = self.ex(n["lhsp"][0])
            w, was = self.width(n), self.width(n["lhsp"][0])
            if x is not None:
                return "", signed(x, was) if kind == "EXTENDS" else x
            return (self.mark(n, f"{{{w - was}'d0, {a}}}" if kind == "EXTEND" else f"$unsigned({w}'($signed({a})))") if w > was else a), None
        if kind in ("SIGNED", "UNSIGNED"):
            return self.ex(n["lhsp"][0])
        if kind == "CONCAT":
            (a, x), (b, y) = self.ex(n["lhsp"][0]), self.ex(n["rhsp"][0])
            if x is not None and y is not None:
                return "", x << self.width(n["rhsp"][0]) | y
            return f"{{{a}, {b}}}", None
        if kind == "REPLICATE":
            (a, _), (_, k) = self.ex(n["srcp"][0]), self.ex(n["countp"][0])
            if k is None:
                self.no(n, "a repeat count that changes")
            return f"{{{k}{{{a}}}}}", None
        if kind == "COND":
            c, v = self.ex(n["condp"][0])
            if v is not None:
                return self.ex(n["thenp" if v else "elsep"][0])
            return self.mark(n, f"({c} ? {self.ex(n['thenp'][0])[0]} : {self.ex(n['elsep'][0])[0]})"), None
        if kind in ("CONSARRAY", "INITARRAY"):
            dims, w, _ = self.shape(n["dtypep"], n)
            for d in dims[1:]:
                w *= d
            got = {i.get("index", 0): self.ex(i["valuep"][0])[0] for i in n.get("itemsp", n.get("initsp", []))}
            other = self.ex(n["defaultp"][0])[0] if n.get("defaultp") else None
            if any(i not in got and other is None for i in range(dims[0])):
                self.no(n, "an array with elements left out")
            return "{" + ", ".join(got.get(i, other) for i in reversed(range(dims[0]))) + "}", None
        if kind in ("COUNTONES", "ONEHOT", "ONEHOT0", "STREAML"):
            a, w = self.ex(n["lhsp"][0])[0], self.width(n["lhsp"][0])
            if kind == "STREAML":
                step = self.ex(n["rhsp"][0])[1]
                if not step:
                    self.no(n, "a stream whose slice changes")
                parts = [f"a[{min(i + step, w) - 1}:{i}]" for i in range(0, w, step)]
                f = self.helper(f"stream{w}_{step}", f"function automatic [{w - 1}:0] \\stream{w}_{step} ; input [{w - 1}:0] a; \\stream{w}_{step} = {{{', '.join(parts)}}}; endfunction")
                return self.mark(n, f"\\{f} ({a})"), None
            f = self.helper(f"ones{w}", f"function automatic [31:0] \\ones{w} ; input [{w - 1}:0] a; \\ones{w} = {' + '.join(f'a[{i}]' for i in range(w))}; endfunction")
            text = {"COUNTONES": f"\\{f} ({a})", "ONEHOT": f"(\\{f} ({a}) == 32'd1)", "ONEHOT0": f"(\\{f} ({a}) <= 32'd1)"}[kind]
            return self.mark(n, text), None
        if kind == "FUNCREF":
            return self.call(n)
        if kind == "ISUNKNOWN":
            return "", 0
        return self.no(n)

    @staticmethod
    def sum(kind, x, y, w, wy):
        if kind in SIGNED:
            x, y, kind = signed(x, w), signed(y, wy) if kind != "SHIFTRS" else y, {"SHIFTRS": "SHIFTR"}.get(kind, kind[:-1])
        if kind in ("DIV", "MODDIV") and not y:
            return None
        if kind == "SHIFTL" and y > 4096:
            return 0
        div = lambda: abs(x) // abs(y) * (1 if (x < 0) == (y < 0) else -1)                 # noqa: E731
        return {"AND": lambda: x & y, "OR": lambda: x | y, "XOR": lambda: x ^ y, "ADD": lambda: x + y, "SUB": lambda: x - y, "MUL": lambda: x * y, "DIV": div, "MODDIV": lambda: x - y * div(),
                "EQ": lambda: x == y, "NEQ": lambda: x != y, "EQCASE": lambda: x == y, "NEQCASE": lambda: x != y, "EQWILD": lambda: x == y, "LT": lambda: x < y, "GT": lambda: x > y, "LTE": lambda: x <= y,
                "GTE": lambda: x >= y, "SHIFTL": lambda: x << y, "SHIFTR": lambda: x >> y, "LOGAND": lambda: bool(x and y), "LOGOR": lambda: bool(x or y)}[kind]() + 0

    def helper(self, key, text):
        self.helpers.setdefault(key, text)
        return key

    def call(self, n):
        """A function: written once in the module that calls it."""
        f = self.at[n["taskp"]]
        if f["addr"] not in self.funcs:
            keep = self.pending, self.env, self.extra, self.targets, self.clocked
            self.pending, self.env, self.extra, self.targets, self.clocked = [], {}, [], {}, False
            back = f["fvarp"][0]
            name = self.name({"addr": f["addr"], "name": f["name"]})
            self.names[back["addr"]] = name
            args = [v for v in f.get("stmtsp", []) if v["type"] == "VAR" and v.get("direction") not in (None, "NONE")]
            if any(v["direction"] != "INPUT" for v in args):
                self.no(f, "a function that gives back more than its result")
            self.funcs[f["addr"]] = name
            for v in args:
                self.name(v)
                dims, w, _ = self.shape(v["dtypep"], v)
                for d in dims:
                    w *= d
                self.extra.append(f"input [{w - 1}:0] {self.names[v['addr']]};")
            self.block([s for s in f.get("stmtsp", []) if s not in args])
            made = [f"function automatic [{self.width(back) - 1}:0] {name};", *self.extra, "begin", *self.pending, "end", "endfunction"]
            self.pending, self.env, self.extra, self.targets, self.clocked = keep
            self.helpers[f["addr"]] = "\n".join(made)
        given = [self.ex(a["exprp"][0])[0] for a in n.get("argsp", [])]
        return self.mark(n, f"{self.funcs[f['addr']]}({', '.join(given)})"), None


def plain(tree, meta) -> Plain:
    return Plain(json.loads(Path(tree).read_text()), json.loads(Path(meta).read_text()))
