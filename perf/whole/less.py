"""Doing less instead of doing it faster: what a slow line of Python shows by itself.

Only patterns that the source proves are named, and what it can't prove, such as whether a name holds a list, is said as an if. What to try has to
leave the program's results as they are: where the source shows that it wouldn't, nothing is said.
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
        said = instead(right, n, tree, above)
        if said:
            return said
    return None


# What a method does to a list. Anything else that is called on it, or that it is handed to, could change it in a way that can't be seen here.
ADDS = {"append", "extend", "insert"}
READS = {"index", "count", "copy", "startswith", "endswith", "split", "strip", "lower", "upper", "find", "join", "keys", "values", "items", "get", "format", "encode", "decode", "isdigit", "isalpha", "tobytes"}
PURE = {"len", "print", "sum", "min", "max", "sorted", "set", "frozenset", "list", "tuple", "dict", "any", "all", "enumerate", "zip", "range", "str", "repr", "int", "float", "abs", "isinstance",
        "reversed", "bool", "hash", "id", "type", "round", "ord", "chr", "Counter"}


def changes(target, around, but=None) -> set:
    """What the loop does to a name or an attribute: `add`, `sort`, `set` for a new value, `other` for what takes away or replaces, and `?` where it
    could change without showing. `but` is a call that doesn't count."""
    name, root = ast.unparse(target), next((x.id for x in ast.walk(target) if isinstance(x, ast.Name)), None)
    grown = {id(x.target) for x in ast.walk(around) if isinstance(x, ast.AugAssign)}
    out = set()
    for x in ast.walk(around):
        if x is but:
            continue
        if isinstance(x, ast.AugAssign) and ast.unparse(x.target) == name:
            out.add("add" if isinstance(x.op, ast.Add) else "other")
        elif isinstance(x, (ast.Name, ast.Attribute)) and not isinstance(x.ctx, ast.Load) and id(x) not in grown and (ast.unparse(x) == name or name.startswith(ast.unparse(x) + ".")):
            out.add("set")
        elif isinstance(x, (ast.Subscript, ast.Attribute)) and not isinstance(x.ctx, ast.Load) and (ast.unparse(x.value) == name or ast.unparse(x.value).startswith((name + ".", name + "["))):
            out.add("other")
        elif isinstance(x, ast.Call):
            f = x.func
            if isinstance(f, ast.Attribute):
                on = ast.unparse(f.value)
                if on == name:
                    out |= {"add"} if f.attr in ADDS else {"sort"} if f.attr in ("sort", "reverse") else set() if f.attr in READS else {"other"} if f.attr in ("pop", "remove", "clear") else {"?"}
                elif on == root or name.startswith(on + ".") or on.startswith((name + ".", name + "[")) and f.attr not in READS:
                    out.add("?")
            if not (isinstance(f, ast.Name) and f.id in PURE or isinstance(f, ast.Attribute) and f.attr in READS):
                if any(ast.unparse(v) in (name, root) for a in (*x.args, *(k.value for k in x.keywords)) for v in [a.value if isinstance(a, ast.Starred) else a]):
                    out.add("?")
    return out


def still(expression, around, params=()) -> bool:
    """Whether nothing in the loop shows that this could come out differently the next time round."""
    names = [x for x in ast.walk(expression) if isinstance(x, ast.Name) and x.id not in params]
    calls = [x.func for x in ast.walk(expression) if isinstance(x, ast.Call)]
    return all(isinstance(f, ast.Name) and f.id in PURE for f in calls) and not any(changes(x, around) for x in names if x not in calls)


def instead(right, n, tree, above):
    """What to search in place of a list, so that the answers stay the same."""
    around, b = loop(n, above), short(right)
    slow = f"Check what {b} is. If {b} is a list, `in` searches it from the start each time round the loop: "
    fits = "This needs items that a set can hold, such as numbers and text"
    if not isinstance(right, (ast.Name, ast.Attribute)):
        return f"{slow}make a set of it once, before the loop, if nothing in the loop changes it. {fits}" if still(right, around) else None
    does = changes(right, around) - {"sort"}
    if does & {"set", "other"}:                     # a new one each time, or one that loses items: a set beside it would go wrong
        return None
    if "add" in does:
        return f"{slow}it grows in there, so keep a set beside it, made from it before the loop, and add each new item to both. {fits}"
    return f"{slow}make a set of it once, before the loop. If something in the loop changes it, change the set in the same place. {fits}"


def grows(n, tree, above):
    around = loop(n, above)
    if not isinstance(n.op, ast.Add) or not around:
        return None
    kinds = kinds_of(n.target, tree, above) - {None} or {kind(n.value)}
    if not kinds <= TEXT:
        return None
    s, name = short(n.target), ast.unparse(n.target)
    if any(isinstance(x, (ast.Name, ast.Attribute)) and isinstance(x.ctx, ast.Load) and ast.unparse(x) == name for x in ast.walk(around)) or changes(n.target, around) & {"set", "other"}:
        return None                                 # it is read or begun again before the loop ends, so it has to be whole by then
    safe = f" This keeps the result if nothing reads {s} before the loop ends"
    if kinds == {"bytes"}:
        return f"Each += copies all of {s} again: add to a bytearray that starts with what {s} holds, and turn it into bytes once after the loop.{safe}"
    return f"Each += can copy all of {s} again: collect the pieces in a list that starts with what {s} holds, and join them once after the loop.{safe}"


def called(n, tree, above):
    f = n.func
    if isinstance(f, ast.Attribute) and not n.keywords and n.args and type(getattr(n.args[0], "value", None)) is int and n.args[0].value == 0 and (f.attr, len(n.args)) in (("pop", 1), ("insert", 2)):
        kinds = kinds_of(f.value, tree, above) - {None}
        if kinds and "list" not in kinds or ast.unparse(f.value) == "sys.path":
            return None
        q, quick = short(f.value), "popleft()" if f.attr == "pop" else "appendleft()"
        return (f"If {q} is a list, {f.attr}(0{', ...' if f.attr == 'insert' else ''}) moves every other item each time: use collections.deque and {quick}. A deque isn't equal to a list and "
                f"can't be sliced, so use list({q}) where one is needed")
    if isinstance(f, ast.Name) and f.id == "sorted" and len(n.args) == 1:
        return sorts(n, n.args[0], False, above)
    if isinstance(f, ast.Attribute) and f.attr == "sort" and not n.args:
        return sorts(n, f.value, True, above)
    return None


def sorts(n, what, in_place, above):
    """Sorting the same items again. Only where one sorted list can stand in for all of them."""
    around = loop(n, above)
    if not around or not any(isinstance(x, ast.Name) for x in ast.walk(what)):
        return None
    for k in n.keywords:                            # an order that depends on the loop is another one each time
        own = {a.arg for x in ast.walk(k.value) if isinstance(x, ast.Lambda) for a in x.args.args}
        if isinstance(k.value, ast.Lambda) and any(isinstance(x, ast.Call) and not (isinstance(x.func, ast.Name) and x.func.id in PURE) for x in ast.walk(k.value)) or not still(k.value, around, own):
            return None
    if any(isinstance(x, (ast.Attribute, ast.Subscript)) and not isinstance(x.ctx, ast.Load) for x in ast.walk(around)):
        return None                                 # it could be a part of one of the items that changes
    plain = isinstance(what, (ast.Name, ast.Attribute))
    does = changes(what, around, n) if plain else set() if still(what, around) else {"other"}
    if does - {"add"}:
        return None
    adds = [x for x in ast.walk(around) if isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and ast.unparse(x.func.value) == ast.unparse(what) and x.func.attr in ADDS]
    if does and (any(x.func.attr != "append" for x in adds) or not adds or any(k.arg == "reverse" for k in n.keywords)):
        return None
    if any(isinstance(x, ast.AugAssign) and ast.unparse(x.target) == ast.unparse(what) for x in ast.walk(around)):
        return None
    name, same = short(what), "if the items themselves don't change in the loop"
    begin = f"This sorts {name} again each time round the loop: "
    if in_place:
        step = above.get(n)
        body = getattr(around, "body", None)
        if not isinstance(body, list) or step not in body:      # sorted at some turns only
            return None
        inside = {id(x.func.value) for x in (*adds, n)}
        early = [x for x in ast.walk(around) if isinstance(x, type(what)) and ast.unparse(x) == ast.unparse(what) and id(x) not in inside and x.lineno <= n.lineno]
        leaves = [x for x in ast.walk(around) if isinstance(x, (ast.Break, ast.Continue, ast.Return, ast.Yield)) and x.lineno <= n.lineno]
        if early or leaves or any(x.lineno >= n.lineno for x in adds):      # somebody sees it before it is in order
            return None
        if does:
            return f"{begin}sort it once before the loop, and put each new item in its place with bisect.insort (with the same key, if there is one) instead of append, {same}"
        return f"{begin}sort it once before the loop, {same}"
    kept = above.get(n)
    if isinstance(kept, ast.Assign) and any(not isinstance(t, ast.Name) or changes(t, around) - {"set"} for t in kept.targets):
        return None                                 # what it made is changed afterwards, so each turn needs its own
    if does:
        return f"{begin}keep a sorted copy beside it, made before the loop, and put each new item into that with bisect.insort (with the same key, if there is one), {same} and nothing changes the sorted list"
    return f"{begin}sort once before the loop and use that list, {same} and nothing changes the sorted list"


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
