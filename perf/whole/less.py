"""Doing less instead of doing it faster: what a slow line of Python shows by itself.

Only patterns that the source proves are named, and what it can't prove, such as whether a name holds a list, is said as an if.
"""
from __future__ import annotations

import ast
from pathlib import Path

LOOPS = (ast.For, ast.AsyncFor, ast.While, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
MADE = {"set": "set", "frozenset": "set", "dict": "dict", "defaultdict": "dict", "Counter": "dict", "OrderedDict": "dict", "range": "range", "list": "list", "sorted": "list",
        "deque": "deque", "str": "str", "repr": "str", "bytes": "bytes", "bytearray": "bytearray"}
NAMED = {**MADE, "Set": "set", "FrozenSet": "set", "AbstractSet": "set", "Dict": "dict", "Mapping": "dict", "List": "list", "Deque": "deque"}      # in an annotation
QUICK = {"set", "dict", "range"}                # `in` takes one step
TEXT = {"str", "bytes"}


def hint(file, line) -> str | None:
    """What to try at this line, or None when nothing in it is recognised."""
    f = Path(file)
    try:
        if f.suffix != ".py" or f.stat().st_size > 2_000_000:
            return None
        return look(f.read_bytes(), line)
    except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def look(source, line) -> str | None:
    tree = ast.parse(source)
    above = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    here = [n for n in ast.walk(tree) if isinstance(n, (ast.Compare, ast.AugAssign, ast.Call)) and n.lineno <= line <= n.end_lineno]
    for n in sorted(here, key=lambda n: (n.end_lineno - n.lineno, n.col_offset)):
        said = {ast.Compare: member, ast.AugAssign: grows, ast.Call: called}[type(n)](n, tree, above)
        if said:
            return said
    return None


def member(n, tree, above):
    if not loop(n, above):
        return None
    for op, right in zip(n.ops, n.comparators):
        if not isinstance(op, (ast.In, ast.NotIn)) or isinstance(right, (ast.Constant, ast.Tuple, ast.List)):      # one written out is short
            continue
        if isinstance(right, ast.Call) and isinstance(right.func, ast.Attribute) and right.func.attr in ("keys", "items"):
            continue
        kinds = kinds_of(right, tree, above)
        if kinds and kinds <= QUICK | {"str", "bytes", "bytearray"}:
            continue
        b = short(right)
        return f"Check what {b} is. If {b} is a list, `in` searches it from the start each time round the loop: make a set or a dict of it once, before the loop"
    return None


def grows(n, tree, above):
    if not isinstance(n.op, ast.Add) or not loop(n, above):
        return None
    kinds = kinds_of(n.target, tree, above) - {None} or {kind(n.value)}
    if not kinds <= TEXT:
        return None
    s = short(n.target)
    if kinds == {"bytes"}:
        return f"Each += copies all of {s} again: add to a bytearray, or collect the pieces in a list and join them once after the loop"
    return f"Each += can copy all of {s} again: collect the pieces in a list and join them once after the loop"


def called(n, tree, above):
    f = n.func
    if isinstance(f, ast.Attribute) and not n.keywords and n.args and type(getattr(n.args[0], "value", None)) is int and n.args[0].value == 0 and (f.attr, len(n.args)) in (("pop", 1), ("insert", 2)):
        kinds = kinds_of(f.value, tree, above) - {None}
        if kinds and "list" not in kinds or ast.unparse(f.value) == "sys.path":
            return None
        q, quick = short(f.value), "popleft()" if f.attr == "pop" else "appendleft()"
        return f"If {q} is a list, {f.attr}(0{', ...' if f.attr == 'insert' else ''}) moves every other item each time: use collections.deque and {quick}"
    if isinstance(f, ast.Name) and f.id == "sorted" and n.args:
        what = n.args[0]
    elif isinstance(f, ast.Attribute) and f.attr == "sort" and not n.args:
        what = f.value
    else:
        return None
    around = loop(n, above)
    if not around:
        return None
    used = {x.id for x in ast.walk(what) if isinstance(x, ast.Name)}
    if not used or used & {x.id for x in ast.walk(around) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)}:       # something else each time round
        return None
    return f"This sorts {short(what)} again each time round the loop: sort once outside it, or keep it in order with bisect.insort or heapq while it grows"


def loop(n, above):
    """The innermost loop that runs n again each time round, in the same function. What a `for` goes over is worked out once."""
    child, node = n, above.get(n)
    while node is not None and not isinstance(node, SCOPES):
        if isinstance(node, (ast.For, ast.AsyncFor)) and child in node.body or isinstance(node, ast.While) and child not in node.orelse:
            return node
        if isinstance(node, LOOPS[3:]) and child is not node.generators[0]:
            return node
        if isinstance(node, ast.comprehension) and child is not node.iter:
            return above[node]
        child, node = node, above.get(node)
    return None


def kind(value):
    """What an expression makes, when that can be read off it."""
    if isinstance(value, ast.Constant):
        return type(value.value).__name__
    if isinstance(value, ast.BinOp):
        sides = {kind(value.left), kind(value.right)}
        return next((k for k in ("str", "bytes") if k in sides and (isinstance(value.op, ast.Add) or isinstance(value.op, ast.Mod) and kind(value.left) == k)), None)
    for node, name in ((ast.JoinedStr, "str"), ((ast.Set, ast.SetComp), "set"), ((ast.Dict, ast.DictComp), "dict"), ((ast.List, ast.ListComp), "list")):
        if isinstance(value, node):
            return name
    if isinstance(value, ast.Call):
        f = value.func
        if isinstance(f, ast.Attribute) and f.attr == "encode":
            return "bytes"
        return MADE.get(f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None)
    return None


def kinds_of(target, tree, above) -> set:
    """What the code gives a name, or something like self.seen: every kind, with None for one that can't be told. Empty when nothing here sets it."""
    if not isinstance(target, (ast.Name, ast.Attribute)):
        return {k} if (k := kind(target)) else set()
    name, scope = ast.unparse(target), tree
    if isinstance(target, ast.Name):
        node = target
        while (node := above.get(node)) is not None:
            if isinstance(node, SCOPES[:3]) and (found := given(name, node, above)):
                return found
        return given(name, tree, above)
    return given(name, scope, above, everywhere=True)


def given(name, scope, above, everywhere=False) -> set:
    out = set()
    for n in ast.walk(scope):
        if isinstance(n, ast.arg) and n.arg == name and above[above[n]] is scope:
            out |= {annotated(n.annotation)} - {None}              # a plain argument says nothing
            continue
        pairs = [(t, n.value) for t in n.targets] if isinstance(n, ast.Assign) else [(n.target, n.value)] if isinstance(n, (ast.AnnAssign, ast.NamedExpr)) else \
            [(n.target, None)] if isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)) else [(n.optional_vars, None)] if isinstance(n, ast.withitem) and n.optional_vars else []
        for t, value in pairs:
            if any(isinstance(x, (ast.Name, ast.Attribute)) and ast.unparse(x) == name for x in ast.walk(t)) and (everywhere or home(n, above) is scope):
                whole = ast.unparse(t) == name
                out.add((annotated(n.annotation) if isinstance(n, ast.AnnAssign) else None) or (kind(value) if whole and value is not None else None))
    return out


def home(n, above):
    while (up := above.get(n)) is not None:
        n = up
        if isinstance(n, SCOPES):
            break
    return n


def annotated(a):
    a = a.value if isinstance(a, ast.Subscript) else a
    return NAMED.get(a.id if isinstance(a, ast.Name) else a.attr if isinstance(a, ast.Attribute) else None)


def short(n) -> str:
    s = " ".join(ast.unparse(n).split())
    return s if len(s) <= 40 else "it"
