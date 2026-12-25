"""Design descriptions: designs/NAME/design.py says how to build a hardware design, how to start a program, and what its signals mean.
This loads one, says in words what is wrong or missing, and turns its expressions into code. docs/PERF_RTL.md has the reference."""
from __future__ import annotations

import ast
import difflib
import importlib.util
import itertools
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DESIGNS = HERE / "designs"
MUST = {"TITLE": str, "ABOUT": str, "SOURCE": dict, "TOP": str, "CLOCK": str, "RESET": str, "DONE": str, "READABLE": list, "TARGETS": dict, "CLOCK_HZ": (int, float),
        "INDEX": dict, "SIGNALS": dict, "ISSUE": dict, "STAGES": list}
MAY = {"SUFFIXES": tuple, "RESET_LOW": bool, "RESET_CYCLES": int, "DRAIN_CYCLES": int, "VERILATOR": list, "WINDOW": dict, "PARTS": list, "MOVES": list, "LIMITS": list,
       "ADVICE": dict, "MAX_CYCLES": int, "NOTES": list, "NEEDS": str, "ROOT": Path, "PARAMS": dict, "SET": dict,
       "LANGUAGE": str, "ASSEMBLY": str, "ROW": str}
CALLS = {"bit": lambda x, i: x >> i & 1, "bits": lambda x, hi, lo: x >> lo & (1 << hi - lo + 1) - 1, "ones": lambda x: bin(x).count("1")}


class Wrong(ValueError):
    """A description that can't be used. The text lists every fault found."""


def names() -> list[str]:
    return sorted(p.parent.name for p in DESIGNS.glob("*/design.py"))


class Design:
    """A loaded description. `get` gives a field or its default; `sites` are the expanded signals, by id."""

    def __init__(self, name, module, base=None, values=None):
        """`name` finds it again: base, the name or folder of the description, and `values`, the parameters that differ from it."""
        self.name, self.module, self.folder = name, module, Path(module.__file__).resolve().parent
        self.base, self.values, self.other = base or name, dict(values or {}), {}
        if self.values:
            self.settle()
        self.index = dict(self.get("INDEX", {}) or {})
        self.sites, self.ids = [], {}                                   # [{name, path, window}], name with its numbers -> id

    def settle(self):
        """Give the description its parameters: each becomes a Verilog parameter of the top module, and `configure` says what else follows from them."""
        known = getattr(self.module, "PARAMS", {})
        for k, v in self.values.items():
            if k not in known:
                raise Wrong(f"{self.base} has no parameter {k}. It has: {', '.join(known) or 'none'}.")
            allowed = known[k].get("values")
            if isinstance(v, bool) or not isinstance(v, int) or allowed and v not in allowed:
                raise Wrong(f"{k} can't be {v!r}." + (f" It can be: {', '.join(map(str, allowed))}." if allowed else " It is a whole number."))
        if hasattr(self.module, "configure"):
            self.other = dict(self.module.configure(self.settings()))
        words, more = ", ".join(f"{k} {v}" for k, v in self.values.items()), [f"-G{k}={v}" for k, v in self.values.items()]
        self.other["TARGETS"] = {t + tail(self.values): {"name": f"{x['name']}, with {words}", "flags": [*(f for f in x["flags"] if not any(f.startswith(f"-G{k}=") for k in self.values)), *more]}
                                 for t, x in self.module.TARGETS.items()}

    def settings(self) -> dict:
        """Every parameter's value in this version."""
        return {**{k: p["default"] for k, p in (getattr(self.module, "PARAMS", {}) or {}).items()}, **self.values}

    def ready(self):
        """The description's module, told which version it is about to be used for."""
        self.module.SET = self.settings()
        return self.module

    def get(self, field, default=None):
        return self.other[field] if field in self.other else getattr(self.module, field, default)

    def places(self, *texts):
        """Every setting of the index letters that any of these texts uses: [{"c": 0}, {"c": 1}], or [{}] when none."""
        used = [k for k in self.index if any(re.search(rf"\[{k}\]|\{{{k}\}}", str(t)) for t in texts)]
        return [dict(zip(used, v)) for v in itertools.product(*(range(self.index[k]) for k in used))]

    def expand(self):
        for window, table in ((False, self.get("SIGNALS", {})), (True, self.get("WINDOW", {}))):
            for name, path in table.items():
                for at in self.places(name):
                    full = fill(name, at)
                    self.ids[full] = len(self.sites)
                    self.sites.append({"name": full, "path": path.format(**at), "window": window})

    def code(self, text, at=None) -> str:
        """A description's expression as Python over the list `v` of signal values."""
        return translate(text, self.ids, at or {}, {s["name"] for s in self.sites if s["window"]})

    def source_files(self) -> list[Path]:
        return [self.folder / f for f in self.get("SOURCE", {}).get("files", [])]


def fill(name, at) -> str:
    """lq_n[c] -> lq_n[1], and "core {c}" -> "core 1"."""
    for k, n in at.items():
        name = name.replace(f"[{k}]", f"[{n}]").replace("{" + k + "}", str(n))
    return name


def translate(text, ids, at, late=()) -> str:
    if not isinstance(text, str):
        raise ValueError(f"{text!r} should be text")
    tree = ast.parse(re.sub(r"!(?!=)", " not ", text).replace("&&", " and ").replace("||", " or ").strip(), mode="eval").body

    def signal(node):
        """The signal's name with its numbers, for a name or a name with [..] after it."""
        tail = ""
        while isinstance(node, ast.Subscript):
            i = node.slice
            if isinstance(i, ast.Name) and i.id in at:
                tail = f"[{at[i.id]}]" + tail
            elif isinstance(i, ast.Constant) and isinstance(i.value, int):
                tail = f"[{i.value}]" + tail
            else:
                raise ValueError(f"[{ast.unparse(i)}] is not a number or an index letter here")
            node = node.value
        if not isinstance(node, ast.Name):
            raise ValueError(f"{ast.unparse(node)} is not a signal")
        name = node.id + tail
        if name in late:
            raise ValueError(f"{name} is only recorded in the window, so nothing can be worked out from it. Move it to SIGNALS")
        if name not in ids:
            near = difflib.get_close_matches(name, ids, 1)
            raise ValueError(f"there is no signal {name} in SIGNALS" + (f". Did you mean {near[0]}?" if near else ""))
        return f"v[{ids[name]}]"

    def go(n):
        if isinstance(n, (ast.Name, ast.Subscript)):
            return signal(n)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, bool)):
            return repr(int(n.value))
        if isinstance(n, ast.BoolOp):
            return "(" + (" and " if isinstance(n.op, ast.And) else " or ").join(map(go, n.values)) + ")"
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.Not, ast.USub, ast.Invert)):
            return "(" + {ast.Not: "not ", ast.USub: "-", ast.Invert: "~"}[type(n.op)] + go(n.operand) + ")"
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub, ast.Mult, ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift, ast.FloorDiv, ast.Mod)):
            return f"({go(n.left)} {ast.unparse(ast.BinOp(ast.Name('a'), n.op, ast.Name('b'))).split()[1]} {go(n.right)})"
        if isinstance(n, ast.Compare):
            ops = [ast.unparse(ast.Compare(ast.Name("a"), [o], [ast.Name("b")])).split()[1] for o in n.ops]
            if any(o not in ("==", "!=", "<", "<=", ">", ">=") for o in ops):
                raise ValueError("only ==, !=, <, <=, > and >= compare")
            return "(" + go(n.left) + "".join(f" {o} {go(c)}" for o, c in zip(ops, n.comparators)) + ")"
        if isinstance(n, ast.IfExp):
            return f"({go(n.body)} if {go(n.test)} else {go(n.orelse)})"
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in CALLS and not n.keywords:
            return f"{n.func.id}({', '.join(map(go, n.args))})"
        raise ValueError(f"{ast.unparse(n)!r} is not allowed: use signals, numbers, and or not, comparisons, arithmetic, bit(), bits() and ones()")
    return go(tree)


def faults(d: Design, causes) -> list[str]:
    """Everything wrong with a description, in words. Nothing is built."""
    out, m = [], d.module
    for table, needed in ((MUST, True), (MAY, False)):
        for k, t in table.items():
            v = d.get(k)
            if v is None:
                if needed:
                    out.append(f"{k} is missing")
            elif not isinstance(v, t):
                out.append(f"{k} should be {' or '.join(x.__name__ for x in (t if isinstance(t, tuple) else (t,)))}, not {type(v).__name__}")
            elif needed and not v and k != "INDEX":
                out.append(f"{k} is empty")
    known = set(MUST) | set(MAY)
    for k in vars(m):
        if k.isupper() and k not in known and (near := difflib.get_close_matches(k, known, 1, 0.8)):
            out.append(f"{k} is not a field. Did you mean {near[0]}?")
    if not callable(getattr(m, "load", None)):
        out.append("load(path, function, inputs, threads) is missing: it says what goes in the memories and which line each program counter is")
    if out:
        return out
    if d.get("SOURCE").get("files") is None:
        out.append("SOURCE.files is missing: the design's source files, inside its folder")
    for f in d.source_files():
        if not f.exists():
            out.append(f"SOURCE.files: {f.name} doesn't exist in {d.folder}")
    if not d.get("SOURCE").get("licence"):
        out.append("SOURCE.licence is missing: say what the design's licence is")
    for k, n in d.index.items():
        if not (isinstance(k, str) and k.isidentifier() and isinstance(n, int) and n > 0):
            out.append(f"INDEX: {k!r}: {n!r} should be a letter and how many there are")
    for t, v in d.get("TARGETS").items():
        if not isinstance(v, dict) or not v.get("name") or not isinstance(v.get("flags"), list):
            out.append(f"TARGETS.{t} needs a name and flags, a list for Verilator")
    for k, p in d.get("PARAMS", {}).items():
        if not isinstance(p, dict) or not p.get("about") or not isinstance(p.get("default"), int) or not isinstance(p.get("values", []), list):
            out.append(f"PARAMS.{k} needs a default, a whole number, and about, what it changes; values is the list of those it can have")
    for table in ("SIGNALS", "WINDOW"):
        for name, path in (d.get(table) or {}).items():
            if not re.fullmatch(r"[A-Za-z_]\w*(\[[a-z]\w*\])*", name) or any(i not in d.index for i in re.findall(r"\[(\w+)\]", name)):
                out.append(f"{table}: {name!r} should be a name, with index letters from INDEX after it")
            elif not isinstance(path, str) or not path.startswith(d.get("TOP") + "."):
                out.append(f"{table}.{name}: {path!r} should be a path that starts with {d.get('TOP')}.")
            elif set(re.findall(r"\{(\w+)\}", path)) - set(re.findall(r"\[(\w+)\]", name)):
                out.append(f"{table}.{name}: its path uses an index letter that is not in its name")
    if out:
        return out
    d.expand()

    def expression(where, text, at):
        if text is None:
            return out.append(f"{where} is missing")
        try:
            return compile(d.code(text, at), where, "eval")
        except (ValueError, SyntaxError) as err:
            said = f"{where}: {err.msg if isinstance(err, SyntaxError) else err}"
            return None if said in out else out.append(said)

    def rules(where, table, at, cause=True):
        if not isinstance(table, list) or not table:
            return out.append(f"{where} is missing or empty")
        for i, r in enumerate(table):
            w = f"{where}[{i}]"
            expression(f"{w}.when", r.get("when"), at)
            if r.get("cause") not in causes:
                near = difflib.get_close_matches(str(r.get("cause")), causes, 1)
                said = f"{w}.cause {r.get('cause')!r} is not a cause in perf/FORMAT.md" + (f". Did you mean {near[0]}?" if near else "")
                out.extend([said] if said not in out else [])
            if not r.get("detail"):
                out.append(f"{w}.detail is missing: the design's own words for this")
            if r.get("by") is not None:
                expression(f"{w}.by", r["by"], at)
            for s in r.get("signals", []):
                if fill(s, at) not in d.ids:
                    out.append(f"{w}.signals: there is no signal {fill(s, at)} in SIGNALS or WINDOW")
            if where in ("ISSUE.waits", "ISSUE.idle") and not r.get("signals"):
                out.append(f"{w}.signals is missing: name the signals that show this wait")
    s = d.get("ISSUE")
    for at in d.places(s.get("unit", ""), s.get("fires", "")):
        for k in ("alive", "fires", "pc", "tag"):
            expression(f"ISSUE.{k}", s.get(k), at)
        if ("lanes" in s) != ("active" in s):
            out.append("ISSUE.lanes and ISSUE.active go together: how many lanes there are, and how many work")
        elif "active" in s:
            expression("ISSUE.active", s["active"], at)
        rules("ISSUE.waits", s.get("waits"), at)
        rules("ISSUE.work", s.get("work"), at)
        rules("ISSUE.idle", s.get("idle"), at)
    for k in ("unit", "kind", "slot"):
        if not s.get(k):
            out.append(f"ISSUE.{k} is missing")
    for i, t in enumerate(d.get("STAGES")):
        for at in d.places(t.get("at", ""), t.get("tag", "")):
            expression(f"STAGES[{i}].at", t.get("at"), at)
            expression(f"STAGES[{i}].tag", t.get("tag"), at)
            if "pc" in t:
                expression(f"STAGES[{i}].pc", t["pc"], at)
        if not t.get("name"):
            out.append(f"STAGES[{i}].name is missing")
    if not any(t.get("end") for t in d.get("STAGES")):
        out.append("STAGES: none has end, so no instruction ever finishes")
    if not any(t.get("pc") for t in d.get("STAGES")):
        out.append("STAGES: none has pc, so no instruction has a line")
    parts = {fill(p.get("unit", ""), at) for p in d.get("PARTS", []) for at in d.places(p.get("unit", ""))} | {"chip"}
    parts |= {fill(s.get(k, ""), at) for k in ("unit", "slot") for at in d.places(s.get("unit", ""))}
    for i, p in enumerate(d.get("PARTS", [])):
        for at in d.places(p.get("unit", ""), p.get("busy", "")):
            expression(f"PARTS[{i}].busy", p.get("busy"), at)
            if "waits" in p:
                rules(f"PARTS[{i}].waits", p["waits"], at)
            if fill(p.get("parent") or "", at) not in parts:
                out.append(f"PARTS[{i}].parent {p.get('parent')!r} is not a unit")
    for i, p in enumerate(d.get("MOVES", [])):
        for at in d.places(p.get("from", ""), p.get("to", ""), p.get("bytes", "")):
            expression(f"MOVES[{i}].bytes", p.get("bytes"), at)
            for k in ("from", "to"):
                if fill(p.get(k, ""), at) not in parts:
                    out.append(f"MOVES[{i}].{k} {p.get(k)!r} is not a unit")
    for i, p in enumerate(d.get("LIMITS", [])):
        for at in d.places(p.get("each", p.get("all", ""))):
            expression(f"LIMITS[{i}]", p.get("each", p.get("all")), at)
    for c in d.get("ADVICE", {}):
        if c not in causes:
            out.append(f"ADVICE.{c} is not a cause in perf/FORMAT.md")
    for c, tip in d.get("ADVICE", {}).items():
        if not isinstance(tip, dict) or not tip.get("try") or set(tip.get("also", ())) - set(causes):
            out.append(f"ADVICE.{c} needs a try, and causes in also if it has one")
    return list(dict.fromkeys(out))


_loaded: dict = {}


def tail(values) -> str:
    """How a version with other parameters is written after a design's or a target's name: +LANES=4,MEM_LATENCY=100."""
    return "+" + ",".join(f"{k}={v}" for k, v in sorted(values.items())) if values else ""


def split(name) -> tuple:
    """("tiny", {"LANES": 4}) from "tiny+LANES=4"."""
    m = re.fullmatch(r"(.*?)(?:\+(\w+=-?\d+(?:,\w+=-?\d+)*))?", str(name), re.S)
    return m[1], {k: int(v) for k, _, v in (x.partition("=") for x in m[2].split(","))} if m[2] else {}


def load(name, folder=None) -> Design:
    """The checked description, or Wrong with every fault in it. The name is one in designs/, or the path of any folder with a design.py;
    +NAME=VALUE,... after it gives its parameters other values."""
    import record
    if str(name).startswith("waves:"):                                  # a testbench's recording, which carries its own signals
        from . import waves
        return waves.described(name)
    full, (name, values) = name, split(name)
    if folder is None and "/" in name:
        folder = Path(name).resolve()
        full = f"{folder}{tail(values)}"
        name = str(folder)
    folder = Path(folder or DESIGNS / name)
    file = folder / "design.py"
    if not file.exists():
        raise LookupError(f"There is no design called {name}. There are: {', '.join(names()) or 'none'}.")
    key = (str(file), file.stat().st_mtime_ns, tail(values))
    if key in _loaded:
        return _loaded[key]
    if values:
        plain = load(name, folder)
        d = Design(full, plain.module, name, values)
        found = faults(d, record.CAUSES)
        if found:
            raise Wrong(f"{full} needs work:\n  - " + "\n  - ".join(found))
        _loaded[key] = d
        return d
    module_name = "rtl_design_" + re.sub(r"\W", "_", name)
    for k in [k for k in sys.modules if k == module_name or k.startswith(module_name + ".")]:
        del sys.modules[k]
    spec = importlib.util.spec_from_file_location(module_name, file, submodule_search_locations=[str(folder)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as err:
        raise Wrong(f"designs/{name}/design.py doesn't load: {type(err).__name__}: {err}") from err
    d = Design(name, module)
    found = faults(d, record.CAUSES)
    if found:
        raise Wrong(f"designs/{name}/design.py needs work:\n  - " + "\n  - ".join(found))
    _loaded[key] = d
    return d
