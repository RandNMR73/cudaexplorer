"""Runs a Python script with every NumPy operation looked at: arrays_run.py OUT.json SCRIPT ARG... Used by layout_arrays.py, with whatever Python has NumPy.

The script's syntax tree is changed so that each operator, call and subscript goes through a function here, which does the same thing and, when an array is involved, notes its
strides and order, whether the result is a copy, and how long it took."""
import ast
import atexit
import json
import operator
import os
import sys
import time

import numpy as np

SITES = {}
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow, ast.MatMult: operator.matmul,
       ast.BitAnd: operator.and_, ast.BitOr: operator.or_, ast.BitXor: operator.xor, ast.LShift: operator.lshift, ast.RShift: operator.rshift}
SIGNS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//", ast.Mod: "%", ast.Pow: "**", ast.MatMult: "@", ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^", ast.LShift: "<<", ast.RShift: ">>"}
COMPARE = {ast.Lt: ("<", operator.lt), ast.LtE: ("<=", operator.le), ast.Gt: (">", operator.gt), ast.GtE: (">=", operator.ge), ast.Eq: ("==", operator.eq), ast.NotEq: ("!=", operator.ne)}
LEAVE = {"super", "locals", "globals", "eval", "exec", "vars", "dir", "breakpoint", "input", "__import__"}         # they look at who calls them
COPIES = {"copy", "astype", "array", "ravel", "flatten", "reshape", "ascontiguousarray", "asfortranarray", "asarray", "take", "repeat", "tile", "concatenate", "stack", "vstack", "hstack", "tolist", "tobytes"}
PURE = {"sum", "mean", "std", "var", "min", "max", "prod", "dot", "sqrt", "exp", "log", "sin", "cos", "abs", "absolute", "square", "add", "subtract", "multiply", "divide", "maximum", "minimum", "cumsum", "any", "all", "count_nonzero", "argmin", "argmax"}
BUDGET = [3.0]              # seconds in all for trying operations again on arrays laid out in order
clock = time.perf_counter


def shape_of(a):
    """What matters of how an array lies in memory."""
    walk = [(abs(s), n) for s, n in zip(a.strides, a.shape) if n > 1]
    step = min(walk)[0] if walk else a.itemsize
    return {"shape": list(a.shape), "dtype": str(a.dtype)[:60], "item": a.itemsize, "strides": list(a.strides), "order": "C and F" if a.flags.c_contiguous and a.flags.f_contiguous else "C" if a.flags.c_contiguous else "F" if a.flags.f_contiguous else "neither",
            "step": step, "bytes": int(a.nbytes), "line_use": round(1.0 if step <= a.itemsize else a.itemsize / min(step, 128) if step < 128 else a.itemsize / 128, 4), "owns": bool(a.flags.owndata)}


def note(at, kind, name, ins, out, took, op=None):
    s = SITES.get(at)
    if s is None:
        s = SITES[at] = {"line": at[0], "column": at[1], "end": at[2], "end_column": at[3], "kind": kind, "name": name, "times": 0, "seconds": 0.0, "in": [], "out": None, "copied": 0, "new": 0, "elements": 0, "bytes_in": 0, "tried": None, "orders": []}
    s["times"] += 1
    s["seconds"] += took
    arrays = [x for x in ins if isinstance(x, np.ndarray)]
    s["bytes_in"] += sum(int(x.nbytes) for x in arrays)
    if arrays and not s["in"] or arrays and sum(int(x.nbytes) for x in arrays) > sum(x["bytes"] for x in s["in"]):
        s["in"] = [shape_of(x) for x in arrays[:6]]
    if isinstance(out, np.ndarray):
        fresh = out.size > 0 and not any(x is out or np.may_share_memory(x, out) for x in arrays)
        if fresh:
            s["new"] += int(out.nbytes)
            if kind == "index" or name in COPIES and arrays:
                s["copied"] += int(out.nbytes)
        if s["out"] is None or out.nbytes > s["out"]["bytes"]:
            s["out"] = shape_of(out)
    elif kind == "index" and arrays:
        s["elements"] += 1
    if op and s["tried"] is None and BUDGET[0] > 0 and s["seconds"] > 1e-3 and any(x.size > 1 and shape_of(x)["line_use"] < 1 for x in arrays):
        s["tried"] = again(op, ins, max(1, min(200, int(2e-4 / max(took, 1e-7)))))


def again(op, ins, times):
    """The same operation on the same values lying side by side, in turns, five times each (a quick one `times` in a row): measured. The fastest of each, since other work on the computer only adds."""
    began = clock()
    try:
        t = clock()
        ours = [np.ascontiguousarray(x) if isinstance(x, np.ndarray) and shape_of(x)["line_use"] < 1 else x for x in ins]
        copy = clock() - t
        was, now = [], []
        for _ in range(5):
            t = clock()
            for _ in range(times):
                op(*ins)
            was.append((clock() - t) / times)
            t = clock()
            for _ in range(times):
                op(*ours)
            now.append((clock() - t) / times)
        return {"as_is": min(was), "in_order": min(now), "copy": copy}
    except Exception:                       # noqa: BLE001  the script's own run has already gone well
        return {}
    finally:
        BUDGET[0] -= clock() - began


def binary(at, sign, a, b):
    f = BY_SIGN[sign]
    t = clock()
    out = f(a, b)
    took = clock() - t
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        note(at, "operator", sign, (a, b), out, took, f)
    return out


def subscript(at, a, key):
    t = clock()
    out = a[key]
    took = clock() - t
    if isinstance(a, np.ndarray):
        note(at, "index", "[]", (a,), out, took)
    return out


def called(at, f, /, *args, **kw):
    t = clock()
    out = f(*args, **kw)
    took = clock() - t
    me = getattr(f, "__self__", None)
    owner = me if isinstance(me, np.ndarray) else None
    module = getattr(f, "__module__", None) or ""
    if owner is not None or isinstance(f, np.ufunc) or module.startswith("numpy"):
        ins = ([owner] if owner is not None else []) + [y for x in args for y in (x if isinstance(x, (list, tuple)) and len(x) < 20 else [x])]
        name = getattr(f, "__name__", str(f))
        op = None
        if name in PURE and not {"out", "where"} & set(kw) and len(ins) == len(args) + (owner is not None):
            op = (lambda x, *rest: getattr(x, name)(*rest, **kw)) if owner is not None else (lambda *x: f(*x, **kw))
        note(at, "call", name, ins, out, took, op)
    return out


BY_SIGN = {**{SIGNS[k]: v for k, v in OPS.items()}, **dict(COMPARE.values())}


class See(ast.NodeTransformer):
    def wrap(self, node, name, *args, keywords=()):
        place = ast.Tuple([ast.Constant(x) for x in (node.lineno, node.col_offset, node.end_lineno, node.end_col_offset)], ast.Load())
        new = ast.Call(ast.Name(name, ast.Load()), [place, *args], list(keywords))
        return ast.fix_missing_locations(ast.copy_location(new, node))

    def visit_BinOp(self, node):
        self.generic_visit(node)
        return self.wrap(node, "__layout_binary__", ast.Constant(SIGNS[type(node.op)]), node.left, node.right)

    def visit_Compare(self, node):
        self.generic_visit(node)
        if len(node.ops) > 1 or type(node.ops[0]) not in COMPARE:         # a < b < c stops early, so it is left as it is
            return node
        return self.wrap(node, "__layout_binary__", ast.Constant(COMPARE[type(node.ops[0])][0]), node.left, node.comparators[0])

    def visit_Subscript(self, node):
        self.generic_visit(node)
        if not isinstance(node.ctx, ast.Load):
            return node
        key = node.slice.value if type(node.slice).__name__ == "Index" else node.slice       # Python 3.8
        return self.wrap(node, "__layout_subscript__", node.value, self.key(key))

    def key(self, k):
        if isinstance(k, ast.Slice):
            none = lambda x: x if x is not None else ast.Constant(None)  # noqa: E731
            return ast.Call(ast.Name("__layout_slice__", ast.Load()), [none(k.lower), none(k.upper), none(k.step)], [])
        if isinstance(k, ast.Tuple):
            return ast.Tuple([self.key(x) for x in k.elts], ast.Load())
        return k

    def visit_Call(self, node):
        self.generic_visit(node)
        if isinstance(node.func, ast.Name) and node.func.id in LEAVE | {"__layout_binary__", "__layout_subscript__", "__layout_call__"}:
            return node
        return self.wrap(node, "__layout_call__", node.func, *node.args, keywords=node.keywords)

    def annotation(self, node):                             # int | None in a signature isn't work
        return node

    def visit_AnnAssign(self, node):
        node.target = self.visit(node.target)
        node.value = node.value and self.visit(node.value)
        return node

    def visit_arg(self, node):
        return node

    def visit_FunctionDef(self, node):
        node.body = [self.visit(x) for x in node.body]
        node.args.defaults = [self.visit(x) for x in node.args.defaults]
        return node

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_JoinedStr(self, node):
        return node

    def visit_Match(self, node):                            # patterns look like expressions and aren't
        node.subject = self.visit(node.subject)
        for c in node.cases:
            c.body = [self.visit(x) for x in c.body]
        return node


def main():
    out, script = sys.argv[1:3]
    text = open(script, encoding="utf-8").read()
    # which results only feed the next operator of the same expression
    inner = set()
    raw = ast.parse(text, script)
    for n in ast.walk(raw):
        if isinstance(n, ast.BinOp):
            for k in (n.left, n.right):
                if isinstance(k, ast.BinOp):
                    inner.add((k.lineno, k.col_offset, k.end_lineno, k.end_col_offset))
    code = compile(See().visit(ast.parse(text, script)), script, "exec", dont_inherit=True)
    space = {"__name__": "__main__", "__file__": script, "__builtins__": __builtins__, "__layout_binary__": binary, "__layout_subscript__": subscript, "__layout_call__": called, "__layout_slice__": slice}
    sys.argv = [script, *sys.argv[3:]]
    sys.path[0] = os.path.dirname(os.path.abspath(script))
    began = clock()

    def save():
        with open(out, "w") as f:
            json.dump({"seconds": clock() - began, "numpy": np.__version__, "python": sys.version.split()[0], "sites": [dict(s, temporary=k in inner and s["new"] > 0) for k, s in SITES.items()]}, f)
    atexit.register(save)
    exec(code, space)                       # noqa: S102  the person's own script, as they asked


if __name__ == "__main__":
    main()
