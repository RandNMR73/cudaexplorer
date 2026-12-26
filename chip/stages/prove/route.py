"""The other way into Yosys, for SystemVerilog that its own reader refuses: Verilator reads the design, and the Gates stage's reader.py writes what it understood as
plain Verilog. That way drops assertions, as they make no gates, so here each one goes along as something that Verilator must keep: a $display with a number of its
own, in the assertion's place. In the plain Verilog it becomes an assertion again. What went in is counted against what came out, so none can get lost unnoticed."""
from __future__ import annotations

import importlib
import json
import re
from pathlib import Path

from chipsuite import Refused, stages, verilator
from chipsuite.verilog import bare, closed

from . import sva

SENT = re.compile(r"kx_check(\d+) (%b|[01xz]+)")
CAME = re.compile(r"(?:^|[.\\])kx_check(\d+)_(\d+)$")
CHECKS = re.compile(r"\b(assert|assume|cover|restrict)\b\s*(?=\(|property\b|sequence\b|final\b|#)")
AT = re.compile(r"(\d+)\.(\d+)(?:-(\d+)\.(\d+))?$")


class Unread(Exception):
    """Verilator can't read it either, or Gates' reader has no plain Verilog for it. `found` are messages, in the copies' lines."""

    def __init__(self, found, said=""):
        super().__init__(found[0]["text"] if found else "Verilator stopped")
        self.found, self.said = found, said


def reader():
    """Gates' reader. Not while this file loads: the stages load each other in no fixed order."""
    s = stages.find("gates")
    if s.fault:
        raise Refused(s.fault)
    return importlib.import_module("chip_stage_gates.reader")


def sent(text, props) -> str:
    """A copy of a file with each of its assertions as a numbered $display. `props` is [(number, Prop)]."""
    rows, starts = text, [0]
    for m in re.finditer("\n", text):
        starts.append(m.end())
    for k, p in sorted(props, key=lambda x: x[1].at, reverse=True):
        if not p.at[0]:
            continue                                                    # it couldn't be read, and isn't in the copy
        i = starts[p.at[0] - 1] + p.at[1] - 1
        a = rows.index("(", i)
        b = closed(bare(rows), a)
        rows = f'{rows[:i]}$display("kx_check{k} %b", |({rows[a + 1:b - 1]})){rows[b:]}'
    return rows


def stray(files, headers) -> list:
    """The assertions that aren't in a file's own text once its macros are spelled out, as Props that say so: in a file that is included, or in a macro that wasn't spelled out."""
    out = []
    macro = {m[1] for t in [*headers.values(), *files.values()] for m in sva.DEFINE.finditer(t) if CHECKS.search(bare(m[3]))}
    for name, text in {**headers, **files}.items():
        t = bare(text)
        for m in sva.DEFINE.finditer(t):
            t = t[:m.start()] + re.sub(r"[^\n]", " ", m[0]) + t[m.end():]
        found = [(m.start(), m[1], "it is in an included file, and Verilator had to read this design. Put it in one of the design's files") for m in CHECKS.finditer(t)] if name in headers else []
        found += [(m.start(), "assert", f"the macro {m[1]} couldn't be spelled out, and Verilator had to read this design") for m in re.finditer(r"`(\w+)", t) if m[1] in macro]
        for i, kind, why in found:
            line = t.count("\n", 0, i) + 1
            out.append(sva.Prop(sva.KINDS[kind], name, line, sva.flat(text.split("\n")[line - 1]), why_not=why))
    return out


def plain(job, room, copies, top, parameters, defines, includes) -> tuple:
    """(plain Verilog as an object with `text`, `origin` and `lost`, the numbers of the assertions that it should have, warnings). `copies` are paths."""
    tool = next((t.path for t in job.stage.tools() if t.name == "verilator"), None)
    if not tool:
        raise Unread([])
    tree = room / "tree"
    tree.mkdir()
    text = lambda v: str(v) if isinstance(v, int) else f'"{v}"'         # noqa: E731
    code, said = job.call([tool, "--json-only", "--no-json-edit-nums", "--Mdir", tree, "--prefix", "V", "-Wno-fatal", "-Wno-lint", "-Wwarn-IMPLICIT", "--top-module", top, *(f"-I{p}" for p in includes),
                           *(f"-D{k}={v}" if str(v) else f"-D{k}" for k, v in (defines or {}).items()), *(f"-G{k}={text(v)}" for k, v in (parameters or {}).items()), *copies], 300, cwd=job.design.path)
    if code is None:
        raise Refused("Verilator took over 5 minutes to read the design and was stopped.")
    found = verilator.messages(said)
    if code or not (tree / "V.tree.json").is_file():
        raise Unread([m for m in found if m["level"] == "error"], said[-4000:])
    base = reader()

    class Checked(base.Plain):
        """Gates' plain Verilog, with the assertions in it."""

        def __init__(self, tree, meta):
            self.came, self.skipped, self.lost, self.deep = set(), set(), {}, 0                             # lost: number -> why
            super().__init__(tree, meta)

        def no(self, n, what=None):
            file, line = self.where(n)[:2]
            raise Unread([{"level": "error", "file": file, "line": line, "text": f"This stage can't take {what or base.WORDS.get(n['type'], n['type'].lower())}"}])

        def name(self, n, path=""):
            # the registers that Verilator makes for $past and its like aren't the design's own, and are named like this stage's others
            return super().name({**n, "name": "kx" + n["name"]} if n["name"].startswith("_V") else n, path)

        def call(self, n):
            self.deep += 1
            try:
                return super().call(n)
            finally:
                self.deep -= 1

        count = 0

        @staticmethod
        def bit(x):
            return f"1'b{x}"

        def stmt(self, s):
            if s["type"] == "DISPLAY":
                f = (s.get("fmtp") or [{}])[0]
                m = SENT.match(f.get("name") or s.get("name") or "")
                args = f.get("exprsp") or []
                if not m:
                    return None
                k = int(m[1])
                if self.deep:                                           # it would have to be checked for each call
                    self.lost[k] = "it is inside a function, and Verilator had to read this design. Put it in the block that calls the function"
                    return None
                try:                                                    # one that has something in it that isn't known is lost alone, not with the whole design
                    test = self.ex(args[0])[0] if args else self.bit(m[2][-1])
                except Unread as err:
                    self.lost[k] = err.found[0]["text"][0].lower() + err.found[0]["text"][1:]
                    return None
                self.count += 1
                self.put(f"kx_check{k}_{self.count} : assert ({test});", s)
                self.came.add(k)
                return None
            if s["type"] == "IF" and s["condp"][0]["type"] != "CEXPR" and (v := self.ex(s["condp"][0])[1]) is not None:      # known now: the other way is never taken
                self.skipped |= numbers(s.get("elsesp" if v else "thensp", []))
            return super().stmt(s)
    raw = (tree / "V.tree.json").read_text()
    try:
        got = Checked(unsampled(json.loads(raw)), json.loads((tree / "V.tree.meta.json").read_text()))
    except Refused as no:
        raise Unread([{"level": "error", "file": None, "line": None, "text": str(no)}]) from None
    return got, numbers(json.loads(raw)) - (got.skipped - got.came), [m for m in found if m["level"] == "warning"]


def unsampled(n):
    """The tree without $sampled: that is the value from before the clock edge, which is what a clocked block sees of a signal anyway."""
    if isinstance(n, list):
        return [unsampled(x) for x in n]
    if not isinstance(n, dict):
        return n
    while n.get("type") == "SAMPLED":
        n = n["exprp"][0]
    return {k: unsampled(v) if isinstance(v, (list, dict)) else v for k, v in n.items()}


def numbers(tree) -> set:
    return {int(m[1]) for m in re.finditer(r'"name": ?"' + SENT.pattern, json.dumps(tree))}


def lines_back(module, got, file):
    """Every place in the plain Verilog that a netlist speaks of, as the place it came from."""
    def one(src):
        head, _, at = src.rpartition(":")
        m = AT.match(at)
        if not m or Path(head).name != file:
            return src
        a, b, c, d = (int(x) if x else 0 for x in m.groups())
        o = got.origin(a, b, c or a, d or b)
        return f"{o[0]}:{o[1]}.{o[2]}-{o[3]}.{o[4]}" if o else ""
    for part in ("cells", "netnames"):
        for x in module[part].values():
            if x.get("attributes", {}).get("src"):
                x["attributes"]["src"] = "|".join(dict.fromkeys(s for p in x["attributes"]["src"].split("|") if (s := one(p))))
