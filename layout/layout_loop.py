"""May the turns of a loop run at the same time? Two kinds of evidence are joined:

  - memory: the loop is run with every load and store recorded, turn by turn. A turn that reads what an earlier one wrote depends on it. This is `recorded`, and it holds
    for the inputs that ran: other inputs may touch other places.
  - variables that live in registers: read from the compiler's own syntax tree, since no recording can see them. A sum, a counter and a value handed on look different there.

    loop(PATHS, LINE, args) -> dict       C and C++
"""
from __future__ import annotations

import bisect
import json
import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path

import layout_dwarf as dwarf
import layout_run as run
import layout_shapes as shapes
from layout_run import TEXT, Refused

LOOPS = ("ForStmt", "WhileStmt", "DoStmt", "CXXForRangeStmt")
PURE = {"sin", "cos", "tan", "exp", "exp2", "log", "log2", "log10", "log1p", "expm1", "pow", "sqrt", "cbrt", "fabs", "floor", "ceil", "round", "trunc", "fmin", "fmax", "fmod", "hypot", "atan", "atan2", "asin", "acos", "sinh", "cosh", "tanh",
        "abs", "labs", "strlen", "strcmp", "strncmp", "memcmp", "memchr", "strchr", "memcpy", "memmove", "memset", "malloc", "calloc", "realloc", "free", "aligned_alloc", "min", "max", "sinf", "cosf", "expf", "logf", "powf", "sqrtf", "fabsf", "floorf"}
ORDER = {"printf", "puts", "putchar", "fprintf", "fwrite", "fputs", "fputc", "write", "putc"}
STATE = {"rand", "random", "drand48", "strtok", "srand", "getchar", "fgets", "fread", "scanf", "fscanf", "read", "getline"}


# ---------------------------------------------------------------- the syntax tree

def tree(path, flags, function):
    """The syntax tree of one function, as clang prints it."""
    cpp = Path(path).suffix in shapes.CPP
    std = ["-std=c++20"] if cpp and not any(f.startswith("-std") for f in flags) else []
    r = shapes.sh(["clang++" if cpp else "clang", "-fsyntax-only", "-w", *std, *[f for f in flags if not f.startswith(("-l", "-L"))], "-Xclang", "-ast-dump=json", "-Xclang", f"-ast-dump-filter={function}", path], Path(path).parent)
    if r.returncode:
        raise Refused(f"{Path(path).name} doesn't compile: {next((x for x in r.stderr.splitlines() if 'error' in x), '?').strip()}")
    dec, i, out = json.JSONDecoder(), 0, []
    while (i := r.stdout.find("{", i)) >= 0:
        try:
            got, i = dec.raw_decode(r.stdout, i)
            out.append(got)
        except ValueError:
            i += 1
    return out


def spot(node, end=False):
    """Where in the file a node begins, or ends. None when it comes from a header."""
    at = (node.get("range") or {}).get("end" if end else "begin") or {}
    at = at.get("expansionLoc", at)
    if "offset" not in at or "includedFrom" in at:
        return None
    return at["offset"] + (at.get("tokLen", 1) if end else 0)


def kids(node):
    return [k for k in node.get("inner") or [] if isinstance(k, dict) and k.get("kind")]


def walk(node):
    yield node
    for k in kids(node):
        yield from walk(k)


def strip(node):
    while node.get("kind") in ("ParenExpr", "ImplicitCastExpr", "CStyleCastExpr", "ExprWithCleanups", "ConstantExpr") and kids(node):
        node = kids(node)[-1]
    return node


def variable(node):
    """(id, name) of the plain variable an expression is, or of the struct variable whose field it is."""
    node, tail = strip(node), ""
    while node.get("kind") == "MemberExpr" and not node.get("isArrow") and kids(node):
        tail = "." + str(node.get("name")) + tail
        node = strip(kids(node)[0])
    if node.get("kind") == "DeclRefExpr" and (node.get("referencedDecl") or {}).get("kind") in ("VarDecl", "ParmVarDecl"):
        d = node["referencedDecl"]
        return d["id"], d.get("name", "?") + tail
    return None


def find(paths, line, flags):
    """(path, function's name, its tree, the loop's node) of the loop at a line of the first file."""
    path = paths[0]
    text = Path(path).read_text(errors="replace")
    starts = [0, *(m.end() for m in re.finditer("\n", text))]
    line_of = lambda at: bisect.bisect_right(starts, at)  # noqa: E731
    with tempfile.TemporaryDirectory(prefix="layout-") as tmp:
        info = dwarf.read(shapes.build_for_shapes([path], [f for f in flags if not f.startswith(("-l", "-L"))], tmp)[0])
    here = sorted({(d.a["decl_line"], d.name) for d in info.every if d.tag == "subprogram" and d.name and d.a.get("decl_file") == path and isinstance(d.a.get("decl_line"), int) and d.a["decl_line"] <= line}, reverse=True)
    for _, name in here[:3]:
        for f in tree(path, flags, name.split("<")[0]):
            some = [(spot(n), spot(n, True), n) for n in walk(f) if n.get("kind") in LOOPS and spot(n) is not None and spot(n, True) is not None]
            on = [x for x in some if line_of(x[0]) == line] or [x for x in some if line_of(x[0]) <= line <= line_of(x[1])]
            if on:
                begin, end, node = min(on, key=lambda x: x[1] - x[0]) if line_of(on[0][0]) != line else min(on, key=lambda x: x[0])
                return {"path": path, "text": text, "function": f.get("name", name), "tree": f, "node": node, "begin": begin, "end": end, "line_of": line_of}
    raise Refused(f"There is no loop at line {line} of {Path(path).name}. Give the line where the for or while stands.")


# ---------------------------------------------------------------- what the registers hold

def variables(at):
    """[{name, kind, line, why}]: what the loop does to variables declared outside it. kind: counter, sum, own, carried."""
    node, line_of = at["node"], at["line_of"]
    body = kids(node)[-1] if node["kind"] != "DoStmt" else kids(node)[0]
    parts = node.get("inner") or []
    step = parts[3] if node["kind"] == "ForStmt" and len(parts) > 3 and isinstance(parts[3], dict) and parts[3].get("kind") else None
    declared = {n["id"] for n in walk(node) if n.get("kind") in ("VarDecl", "BindingDecl")}
    in_step = {id(n) for n in walk(step)} if step else set()
    static = {n["id"] for n in walk(at["tree"]) if n.get("kind") == "VarDecl" and n.get("storageClass") in ("static", "extern")}
    held = set(keep_in_memory(at))                          # in memory, so the recording has it
    for n in walk(at["tree"]):
        if n.get("kind") == "UnaryOperator" and n.get("opcode") == "&" and kids(n) and variable(kids(n)[0]):
            held.add(variable(kids(n)[0])[0])
    seen = {}

    def note(v, what, n, op=None, sure=True, inside=None):
        if v and v[0] not in declared and v[0] not in static:
            seen.setdefault(v[1], []).append({"what": what, "at": spot(n) or 0, "op": op, "sure": sure, "step": id(n) in in_step, "id": v[0], "inside": inside})

    def visit(n, sure, test):
        kind = n.get("kind")
        ks = kids(n)
        if kind == "UnaryOperator" and n.get("opcode") in ("++", "--") and variable(ks[0]):
            note(variable(ks[0]), "change", n, "+", sure)
            return
        if kind == "CompoundAssignOperator" and variable(ks[0]):
            visit(ks[1], sure, test)
            note(variable(ks[0]), "change", n, {"-=": "+", "+=": "+"}.get(n["opcode"], n["opcode"][:-1]), sure)
            return
        if kind == "BinaryOperator" and n.get("opcode") == "=" and variable(ks[0]):
            v, right = variable(ks[0]), strip(ks[1])
            mine = [m for m in walk(ks[1]) if m.get("kind") == "DeclRefExpr" and (m.get("referencedDecl") or {}).get("id") == v[0]]
            if right.get("kind") == "BinaryOperator" and right.get("opcode") in ("+", "*", "|", "&", "^") and len(mine) == 1 and any(variable(k) == v for k in kids(right)):
                for k in kids(right):
                    if variable(k) != v:
                        visit(k, sure, test)
                note(v, "change", n, right["opcode"], sure)
                return
            if right.get("kind") == "CallExpr" and len(mine) == 1 and re.search(r"min|max", str((strip(kids(right)[0]).get("referencedDecl") or {}).get("name"))):
                note(v, "change", n, "max", sure)
                return
            visit(ks[1], sure, test)
            note(v, "write", n, None, sure)
            return
        if kind == "IfStmt" and len(ks) >= 2:
            visit(ks[0], sure, True)
            for k in ks[1:]:
                visit(k, False, False)
            return
        if kind in ("ForStmt", "WhileStmt", "CXXForRangeStmt", "SwitchStmt", "ConditionalOperator") or kind == "BinaryOperator" and n.get("opcode") in ("&&", "||"):
            for k in ks:
                visit(k, sure and k is ks[0], test)
            return
        if kind in ("DeclRefExpr", "MemberExpr") and variable(n):
            note(variable(n), "read", n, "test" if test else None, sure)
            return
        for k in ks:
            visit(k, sure, test)
    for k in parts[1:] if node["kind"] == "ForStmt" else parts:
        if isinstance(k, dict) and k.get("kind"):
            visit(k, True, False)
    after = {m["referencedDecl"]["id"] for m in walk(at["tree"]) if m.get("kind") == "DeclRefExpr" and (spot(m) or 0) > at["end"] and m.get("referencedDecl")}
    out = []
    for name, uses in seen.items():
        wrote = [u for u in uses if u["what"] != "read"]
        if not wrote or uses[0]["id"] in held:
            continue
        here = {"name": name, "line": line_of(wrote[0]["at"])}
        reads = [u for u in uses if u["what"] == "read"]
        first = min(uses, key=lambda u: (u["at"], u["what"] == "read"))
        used_after = uses[0]["id"] in after
        ops = {u["op"] for u in wrote}
        if all(u["what"] == "change" for u in wrote) and (all(u["step"] for u in wrote) or node["kind"] != "ForStmt" and len(wrote) == 1 and wrote[0]["sure"] and ops == {"+"} and reads and _steady(at, wrote[0])):
            out.append({**here, "kind": "counter", "why": "It counts the turns, so each thread can work out its own."})
        elif all(u["what"] == "change" for u in wrote) and len(ops) == 1 and not reads:
            out.append({**here, "kind": "sum", "op": ops.pop(), "why": "Every turn adds to it and none looks at it: each thread can keep its own and they are put together at the end (a reduction)."})
        elif all(u["what"] == "write" and not u["sure"] for u in wrote) and reads and all(u["op"] == "test" for u in reads):
            out.append({**here, "kind": "sum", "op": "max or min", "why": "It looks like the largest or smallest so far: each thread can keep its own and the best of them is taken at the end (a reduction)."})
        elif first["what"] == "write" and first["sure"]:
            out.append({**here, "kind": "own", "why": "Every turn writes it before reading it: give each thread its own." + (" The last turn's value is used after the loop." if used_after else "")})
        elif not reads and all(u["what"] == "write" for u in wrote):
            out.append({**here, "kind": "own" if not used_after else "carried", "why": "Only the last turn to write it counts after the loop, so the order of the turns matters." if used_after else "Nobody reads it."})
        else:
            out.append({**here, "kind": "carried", "why": "A turn uses the value an earlier turn left in it."})
    return out


def _steady(at, use):
    """x++ or x += number."""
    s = at["text"][use["at"]:use["at"] + 60]
    return bool(re.match(r"\s*(\+\+|--)?\s*[\w.]+\s*(\+\+|--|[+-]=\s*[\w.]+\s*[;,)])?", s) and re.match(r"\s*((\+\+|--)\s*[\w.]+|[\w.]+\s*(\+\+|--|[+-]=\s*\d+))", s))


def keep_in_memory(at):
    """Names of what the loop uses from outside it that isn't a plain local number or pointer: arrays, structs, globals and statics. The marked source hands their addresses to a function the
    compiler can't see into, so they are in memory whenever a turn begins, and the recording has them."""
    inside = {n["id"] for n in walk(at["node"]) if n.get("kind") in ("VarDecl", "BindingDecl")}
    local = {n["id"]: n for n in walk(at["tree"]) if n.get("kind") in ("VarDecl", "ParmVarDecl")}
    out = {}
    for n in walk(at["node"]):
        d = n.get("referencedDecl") or {}
        if n.get("kind") != "DeclRefExpr" or d.get("kind") != "VarDecl" or d["id"] in inside:
            continue
        kind = d.get("type") or {}
        said = kind.get("desugaredQualType") or kind.get("qualType") or ""
        plain = d["id"] in local and local[d["id"]].get("storageClass") not in ("static", "extern")
        if "&" in said or "register" in said or plain and not ("[" in said or not re.fullmatch(r"(const |volatile |unsigned |signed |long |short |enum [\w:]+|[\w:]+_t|_?[Bb]ool|int|char|float|double|short|long|unsigned|\s)+", said) and "*" not in said):
            continue
        out[d["id"]] = d.get("name")
    return out


ASSIGN = r"(\+=|-=|\*=|\|=|&=|\^=|\+\+|--)"
FAMILY = {"+=": "+", "-=": "+", "++": "+", "--": "+", "*=": "*", "|=": "|", "&=": "&", "^=": "^"}


def adds(row, col):
    """The operator, when the statement at a column of a line does nothing but add to a place: `x[k] += …;`, `x++;`. None when its result is used, as in `y[n++] = …`, or in doubt."""
    row, start, i, depth = shapes.bare_text(row), 0, 0, 0
    while i < len(row):
        head = re.match(r"\s*(?:(?:for|if|while|switch)\s*(?=\()|else\b|do\b|[{}])", row[i:]) if i == start else None
        if head:
            i += head.end()
            if row[i:i + 1] == "(":
                while i < len(row):
                    depth += {"(": 1, ")": -1}.get(row[i], 0)
                    i += 1
                    if not depth:
                        break
            if col - 1 < i:
                return None                                 # in the head of a loop or a condition
            start = i
            continue
        if row[i] in ";{}":
            if start <= col - 1 <= i:
                break
            start = i + 1
        i += 1
    s = row[start:i].strip()
    place = r"[A-Za-z_]\w*(?:\s*(?:\.|->)\s*\w+|\[(?:[^\[\]]|\[[^\[\]]*\])*\])*"
    m = re.fullmatch(rf"(\+\+|--)\s*({place})()()", s) or re.fullmatch(rf"()({place})\s*{ASSIGN}(.*)", s, re.S) or re.fullmatch(rf"()\(?\*\s*({place})\)?\s*{ASSIGN}(.*)", s, re.S)
    if not m:
        return None
    op, name = m[1] or m[3], re.match(r"\w+", m[2])[0]
    if op in ("++", "--") and m[4].strip() or re.search(rf"\b{re.escape(name)}\b", m[4]):
        return None
    return FAMILY[op]


def leaves_early(at):
    """Where the loop may be left before its last turn: [(what, line)]."""
    out = []

    def go(n, inner):
        kind = n.get("kind")
        if kind in ("ReturnStmt", "GotoStmt", "CXXThrowExpr") or kind == "BreakStmt" and not inner:
            out.append(({"ReturnStmt": "return", "GotoStmt": "goto", "CXXThrowExpr": "throw"}.get(kind, "break"), at["line_of"](spot(n) or 0)))
        for k in kids(n):
            if kind != "LambdaExpr":
                go(k, inner or kind in (*LOOPS, "SwitchStmt") and n is not at["node"])
    go(at["node"], False)
    return out


def calls(at):
    out = {}
    for n in walk(at["node"]):
        if n.get("kind") in ("CallExpr", "CXXMemberCallExpr") and kids(n):
            f = strip(kids(n)[0])
            name = (f.get("referencedDecl") or {}).get("name") or f.get("name")
            if name:
                out.setdefault(name, at["line_of"](spot(n) or 0))
    return out


def marked(at):
    """The source with the marks around the loop. Everything stays on its line."""
    node, text = at["node"], at["text"].encode()
    body = kids(node)[-1] if node["kind"] != "DoStmt" else kids(node)[0]
    b0, b1, end = spot(body), spot(body, True), at["end"]
    if b0 is None or b1 is None:
        raise Refused("The loop's body comes from a macro, so it can't be marked.")

    def close(i):                                           # a statement that isn't a block ends with its semicolon, which the tree leaves out
        if text[i - 1:i] in (b"}", b";"):
            return i
        j = text.find(b";", i)
        return j + 1 if j >= 0 else i
    puts = []
    if text[b0:b0 + 1] == b"{":
        puts.append((b0 + 1, " layout_mark(2); "))
    else:
        puts += [(b0, "{ layout_mark(2); "), (close(b1), " }")]
    last = max(end, b1)
    last = close(last) if text[b0:b0 + 1] != b"{" or node["kind"] == "DoStmt" else last
    for n in walk(node):
        if n.get("kind") == "ReturnStmt" and spot(n) is not None:
            puts += [(spot(n), "{ layout_mark(3); "), (close(spot(n, True)), " }")]
    keeps = "".join(f"layout_keep((const volatile void *)&{n}); " for n in dict.fromkeys(keep_in_memory(at).values()))
    puts += [(at["begin"], "{ " + keeps + "layout_mark(1); "), (last, " layout_mark(3); }")]
    out, was = [], 0
    for i, x in sorted(puts, key=lambda p: (p[0], p[1].startswith(" "), )):
        out += [text[was:i], x.encode()]
        was = i
    return b"".join([*out, text[was:]]).decode(errors="replace")


# ---------------------------------------------------------------- all of it

def loop(paths, line, args=(), flags=(), room=32, seconds=run.SECONDS):
    paths = [str(Path(p).resolve()) for p in paths]
    if any(Path(p).suffix not in (*shapes.C, *shapes.CPP) for p in paths):
        raise Refused("Whether a loop's turns depend on each other can be asked for C and C++.")
    if os.uname().sysname != "Darwin" or os.uname().machine != "arm64":
        raise Refused("Recording works on a Mac with an Apple chip.")
    for p in paths:
        if not Path(p).exists():
            raise Refused(f"There is no file {p}.")
    at = find(paths, line, list(flags))
    named, early, called = variables(at), leaves_early(at), calls(at)
    lib = run.tools()
    folder = Path(at["path"]).parent
    with tempfile.TemporaryDirectory(prefix="layout-") as tmp:
        src, hood = Path(tmp) / Path(at["path"]).name, Path(tmp) / "mark.h"
        hood.write_text('#ifdef __cplusplus\nextern "C"\n#endif\nvoid layout_mark(int);\n#ifdef __cplusplus\nextern "C"\n#endif\nvoid layout_keep(const volatile void *);\n')
        text = marked(at)
        src.write_text(f'#line 1 "{at["path"]}"\n' + text)
        os.mkdir(f"{tmp}/build")
        prog = run.build([str(src), *paths[1:]], [*flags, f"-I{folder}", "-include", str(hood)], f"{tmp}/build/program", True, lib)
        info = dwarf.read(f"{prog}.dSYM/Contents/Resources/DWARF/program")
        out = f"{tmp}/recording"
        os.mkdir(out)
        code, _, err, took = run.run_it([*run.fence(paths, args, tmp), prog, *args], str(folder), {"LAYOUT_OUT": out, "LAYOUT_ROOM": str(room), "LAYOUT_SECONDS": str(seconds * 4)}, seconds * 20)
        if not Path(out, "about.txt").exists():
            raise Refused("The recording has no end: the program " + (f"stopped with {code}. {err.strip()[-300:]}" if code is not None else "didn't finish."))
        about = {**run._about(Path(out, "about.txt").read_text()), "program": prog}
        if about["stride"] > 1:
            raise Refused(f"The program makes {about['total']:,} loads and stores, more than can be kept whole, and a loop can't be judged from pieces. Give it less to do, or --room {min(256, room * 4)} (16 MB of memory each).")
        names = run.Names(info, paths)
        names.texts[at["path"]] = text.splitlines()         # columns in the debug information are those of the marked source
        groups, plan = run.naming(names, lib, out, about)
        got = run.play(lib, out, [*plan, "L 1"])
    if not got["loop"] or not got["loop"][0][0]:
        raise Refused(f"The loop at line {line} never ran with these arguments.")
    return judged(at, line, names, groups, got, named, early, called, about, code, args, paths)


KINDS = {1: "needs", 2: "overwritten", 3: "written twice"}


def judged(at, line, names, groups, got, named, early, called, about, code, args, paths):
    entries, turns, least, most, n = got["loop"][0]
    first, last = at["line_of"](at["begin"]), at["line_of"](at["end"])
    texts, per = names.texts, {}
    for kind, g, f, a, b, times, lo, hi, x, y, elem in got["dep"]:
        o = groups[g]
        if o["kind"] == "stack" and o["file"] == at["path"] and o["line"] and first <= o["line"] <= last:
            continue                                        # declared in the loop, so each turn has its own
        place = lambda pc: next((q for _, q in names.info.chain(TEXT + pc - 4) if q[0] in names.ours and q[1]), (None, None, 0))  # noqa: E731
        name = o["name"] + (f".{o['fields'][f]['name']}" if f < len(o["fields"]) else "")
        d = per.setdefault((name, o["id_"]), {"name": name, "type": o["type"], "needs": None, "copies": 0, "changes_only": True, "ops": []})
        if kind == 1:
            _, la, _ = place(a)
            fb, lb, col = place(b)
            row = (texts.get(str(fb)) or [""] * ((lb or 1)))[(lb or 1) - 1] if lb else ""
            op = adds(row, col) if la == lb else None
            e = {"times": times, "nearest": lo, "farthest": hi, "from_turn": x, "to_turn": y, "wrote_line": la, "read_line": lb, "file": fb and Path(fb).name, "element": elem if o["elements"] > 1 else None}
            d["ops"] = sorted({*d["ops"], op or "?"})
            d["changes_only"] = len(d["ops"]) == 1 and op is not None
            if not d["needs"] or times > d["needs"]["times"]:
                d["needs"] = {**e, "times": times + (d["needs"] or {"times": 0})["times"], "nearest": min(lo, (d["needs"] or e)["nearest"]), "farthest": max(hi, (d["needs"] or e)["farthest"])}
            else:
                d["needs"]["times"] += times
                d["needs"]["nearest"], d["needs"]["farthest"] = min(lo, d["needs"]["nearest"]), max(hi, d["needs"]["farthest"])
        else:
            d["copies"] += times
    memory = list(per.values())
    stops = [{"what": d["name"], "why": f"turn {d['needs']['to_turn']} reads at line {d['needs']['read_line']} what turn {d['needs']['from_turn']} wrote at line {d['needs']['wrote_line']}; {d['needs']['times']:,} times, {_far(d['needs'])}", "source": "recorded"} for d in memory if d["needs"] and not d["changes_only"]]
    stops += [{"what": v["name"], "why": v["why"], "source": "read from the source"} for v in named if v["kind"] == "carried"]
    stops += [{"what": w, "why": f"line {l} leaves the loop early, so whether a turn runs depends on those before it", "source": "read from the source"} for w, l in early]
    own_functions = {names.info.called(f).name for _, _, f in names.info.functions if names.info.called(f) is not None}
    stops += [{"what": c, "why": f"line {l}: it keeps something from one call to the next, or reads in order", "source": "read from the source"} for c, l in called.items() if c in STATE]
    needs = [{"what": d["name"], "how": "atomic or a copy for each thread, added up at the end", "why": f"different turns only change the same place with {d['ops'][0]}, {d['needs']['times']:,} times", "source": "recorded"} for d in memory if d["needs"] and d["changes_only"]]
    needs += [{"what": v["name"], "how": f"reduction ({v['op']})", "why": v["why"], "source": "read from the source"} for v in named if v["kind"] == "sum"]
    needs += [{"what": d["name"], "how": "a copy for each thread", "why": f"later turns write over it, {d['copies']:,} times, but none reads what an earlier one left", "source": "recorded"} for d in memory if not d["needs"]]
    needs += [{"what": v["name"], "how": "a copy for each thread", "why": v["why"], "source": "read from the source"} for v in named if v["kind"] == "own"]
    needs += [{"what": c, "how": "keep the order of what it prints", "why": f"line {l} prints", "source": "read from the source"} for c, l in called.items() if c in ORDER]
    unseen = sorted(c for c in called if c not in PURE | ORDER | STATE and c not in own_functions and not c.startswith(("operator", "__builtin", "atomic", "__c11")))
    verdict = "no" if stops else "with changes" if needs else "nothing against it"
    where = f"the loop at {Path(at['path']).name}:{first}"
    if stops:
        answer = f"No: the turns of {where} depend on each other. {stops[0]['what']}: {stops[0]['why']}."
    elif needs:
        answer = f"With changes: in this run no turn of {where} needed an earlier one's result, once {_list([x['what'] for x in needs])} {'is' if len(needs) == 1 else 'are'} taken care of."
    else:
        answer = f"Nothing against it in this run: no turn of {where} touched what another one wrote."
    if turns < 2 * entries:
        answer = f"Not known: {where} ran {turns:,} turns in {entries:,} times, too few to see one turn meet another."
        verdict = "not known"
    notes = ["This holds for the inputs that ran, not for every input: other data may make two turns meet.", "Memory is recorded. Variables in registers can't be, so those are read from the source's syntax tree.",
             "Whether it would be faster isn't said: that takes enough work in each turn to be worth starting threads for."]
    if unseen:
        notes.append(f"What these functions keep to themselves isn't seen: {', '.join(unseen[:8])}. Look up whether they may be called from several threads.")
    if len(about["threads"]) > 1:
        notes.append("Only the thread that runs the loop is looked at; the program has others.")
    if code:
        notes.insert(0, f"The program ended with {'signal ' + str(-code) if code < 0 else 'exit code ' + str(code)}, so this may be about a run that failed.")
    nxt = []
    if verdict in ("with changes", "nothing against it") and turns // max(entries, 1) > 1:
        clause = "".join(f" reduction({_op(x['how'])}:{x['what']})" for x in needs if x["how"].startswith("reduction") and "." not in x["what"])
        nxt = [f"Try it: `#pragma omp parallel for{clause}` above line {first}, or a thread for each part of the turns. Then measure it, and compare the results."]
    elif verdict == "no":
        nxt = ["Split the loop: what doesn't depend on earlier turns goes into a loop of its own, which can run in parallel." if len(memory) + len(named) > 1 else "Look for another way to compute it, such as a prefix sum for a running total."]
    return {"kind": "loop", "source": "recorded", "file": Path(at["path"]).name, "paths": paths, "args": list(args), "line": first, "last_line": last, "function": at["function"], "verdict": verdict, "answer": answer, "entries": entries, "turns": turns, "turns_least": least,
            "turns_most": most, "accesses": n, "share": round(n / max(about["total"], 1), 4), "stops": stops, "needs": needs, "variables": named, "memory": memory, "next": nxt, "notes": notes, "failed": {"code": code} if code else None}


def _op(how):
    return "max" if "max" in how else how[how.find("(") + 1:how.find(")")]


def _far(d):
    return f"{d['nearest']} turn{'s' if d['nearest'] > 1 else ''} apart" if d["nearest"] == d["farthest"] else f"{d['nearest']:,} to {d['farthest']:,} turns apart"


def _list(x):
    x = list(dict.fromkeys(x))
    return x[0] if len(x) == 1 else ", ".join(x[:-1]) + " and " + x[-1] if len(x) < 5 else ", ".join(x[:4]) + f" and {len(x) - 4} more"
