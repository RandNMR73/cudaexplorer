"""How to call any C or C++ function: its parameters from the compiler's own debug information, and inputs that are made up where the file gives none.

    target = {"command": [the compiler and every fixed flag], "key": anything hashable that says which target it is, "small": bytes a made-up size has to fit in, and if a loop should run long, "most": the largest n to try}
    p = plan(source, target, lang, function)          Refused, Choose or Broken say in words why not
    now = sized(p, n)                                 the lengths and numbers for one size, and `says`, the sentence to show first
    out = mac(p, packed(p, now), "target")            what the function leaves on this Mac; compare(p, out, other) holds two against each other

plan() picks the function, reads its types for one target, and gives every number and buffer a value. What a //@ line says is used as it is. A buffer's
length that nobody gave is found by running the function on this Mac with every load and store watched: it gets what the function touches, no more.
adapter() writes the C that fills the arguments, calls the function and writes down what it left behind; the same C runs in an emulator and
on this Mac, and both write every number in 64 bits, so that a `long` of 4 bytes and one of 8 can be compared.
"""
from __future__ import annotations

import collections
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE.parent / "cpu") not in sys.path:
    sys.path.append(str(HERE.parent / "cpu"))
import core  # noqa: E402

Refused = core.Refused
MOST = 48                           # numbers and buffers one call can be given
_CALLS = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
_NOT = {"if", "for", "while", "switch", "return", "sizeof", "do", "else", "defined", "alignof", "_Alignof", "decltype", "catch", "__attribute__", "__asm__", "asm", "__declspec", "alignas", "_Alignas", "noexcept", "requires"}


class Broken(Refused):
    """The file doesn't compile. `problems` has the compiler's own words, by line."""

    def __init__(self, problems):
        super().__init__(problems[0]["text"])
        self.problems = problems


# ---------------------------------------------------------------- which function

def functions(source):
    """The functions a file defines outside any class: name, line, whether it is a template, what it calls, and where `static` and `inline` stand."""
    code = re.sub(r"^[ \t]*#(?:[^\n\\]|\\.|\\\n)*", lambda m: re.sub(r"[^\n]", " ", m[0]), core.blank_comments(source), flags=re.M)
    out, i, start, scope = [], 0, 0, []
    while i < len(code):
        c = code[i]
        if c == ";" or c == "}":
            if c == "}" and scope:
                scope.pop()
            start = i + 1
        elif c == "{":
            head = code[start:i]
            space = re.search(r"\bnamespace\b\s*([\w:]*)\s*$", head)
            if space or re.search(r"\bextern\s+$", head) or re.fullmatch(r'\s*extern\s*', head):
                scope.append(space.group(1) if space else "")
                start = i + 1
                i += 1
                continue
            end = _close(code, i)
            got = _defined(head)
            if got:
                name, at = got
                out.append({"name": name, "path": "::".join([x for x in scope if x] + [name]), "line": code.count("\n", 0, start + at) + 1, "template": bool(re.search(r"\btemplate\s*<", head)), "member": "::" in head[max(0, at - 2):at],
                            "calls": set(_CALLS.findall(code[i:end])) - _NOT, "body": code[i:end], "drop": [(start + m.start(), start + m.end()) for m in re.finditer(r"\b(static|inline|__inline__|__inline)\b", head[:at])]})
                i, start = end - 1, end
            elif not re.search(r"=\s*$|\benum\b[^;]*$|\b(struct|class|union)\b[^()]*$", head):
                i, start = end - 1, end
            else:
                i = end - 1
        i += 1
    return out


def _close(code, i):
    depth = 0
    for j in range(i, len(code)):
        depth += (code[j] == "{") - (code[j] == "}")
        if not depth:
            return j + 1
    return len(code)


def _defined(head):
    """The name a definition's head gives, and where it stands: the word before the first bracket that isn't an attribute's."""
    for m in reversed(list(re.finditer(r"\b(?:__attribute__|__attribute|__declspec|alignas|_Alignas)\s*(?=\()|\[(?=\[)", head))):      # what stands in brackets there isn't a name
        end, pair = m.end(), "()" if head[m.end()] == "(" else "[]"
        depth = 0 if pair == "()" else 1
        while end < len(head):
            depth += (head[end] == pair[0]) - (head[end] == pair[1])
            end += 1
            if not depth:
                break
        head = head[:m.start()] + " " * (end - m.start()) + head[end:]
    if "=" in re.sub(r"\([^()]*\)|operator\s*\S+", "", head):
        return None
    m = re.search(r"\b\w+\(\s*([A-Za-z_]\w*)\s*\)\s*\(", head)                    # a macro around the name, as in void __not_in_flash_func(name)(int x)
    if m and m[1] not in _NOT and head[:m.start()].strip():
        return m[1], m.start(1)
    for m in _CALLS.finditer(head):
        if m[1] in _NOT or not head[:m.start()].strip():
            continue
        return m[1], m.start()
    return None


def pick(source, wanted=None):
    """The function to look at, and all of them. Without a name: `kernel`, the only one, or the only one that no other calls."""
    every = [f for f in functions(source) if f["name"] != "reference" or wanted == "reference"]
    if not every:
        raise Refused("This file defines no function, so there is nothing to build.")
    names = list(dict.fromkeys(f["name"] for f in every))
    if wanted:
        got = next((f for f in every if wanted in (f["name"], f["path"])), None)
        if not got:
            raise Refused(f"There is no function {wanted} here. There is {', '.join(names[:12])}{' and more' if len(names) > 12 else ''}.")
    else:
        rest = [f for f in every if f["name"] != "main"] or every
        called = set().union(*(f["calls"] - {f["name"]} for f in every if f["name"] != "main"))
        top = [f for f in rest if f["name"] not in called]
        got = next((f for f in rest if f["name"] == "kernel"), None) or (rest[0] if len({f["name"] for f in rest}) == 1 else top[0] if len({f["name"] for f in top}) == 1 else None)
        if not got:
            raise Choose(names)
    if got["template"]:
        raise Refused(f"{got['name']} is a template, which is no code until something uses it. Add a function that calls it with the types you want.")
    if got["member"]:
        raise Refused(f"{got['name']} belongs to a class, so it needs an object to work on. Add a plain function that makes one and calls it.")
    return got, every


class Choose(Refused):
    """Several functions could be meant."""

    def __init__(self, names):
        super().__init__(f"This file has several functions. Say which one, as FILE:FUNCTION: {', '.join(names[:12])}{' and more' if len(names) > 12 else ''}.")
        self.names = names


def plain(source, got, every):
    """The source with `static` and `inline` taken from the chosen function (and from reference), so that it can be built by itself. Every line and column stays."""
    text = list(source)
    for f in every if got else ():
        if f["name"] == got["name"]:
            for a, b in f["drop"]:
                text[a:b] = " " * (b - a)
    return "".join(text)


# ---------------------------------------------------------------- its types, from the debug information

def _dies(text):
    """llvm-dwarfdump's text as {offset: entry}, each with its children."""
    at, stack = {}, []
    for m in re.finditer(r"^0x([0-9a-f]+):( +)(DW_TAG_\w+|NULL)\n((?: +DW_AT_.*\n)*)", text, re.M):
        depth = len(m[2])
        while stack and stack[-1][0] >= depth:
            stack.pop()
        if m[3] == "NULL":
            continue
        die = {"tag": m[3][7:], "at": int(m[1], 16), "kids": [], "up": stack[-1][1] if stack else None}
        for a in re.finditer(r"DW_AT_(\w+)\t\((.*)\)$", m[4], re.M):
            v = a[2]
            die[a[1]] = int(v.split()[0].rstrip(")"), 16) if a[1] in ("type", "specification", "abstract_origin") else v[1:-1] if v[:1] == '"' else int(v, 0) if re.fullmatch(r"-?(0x[0-9a-f]+|\d+)", v) else v
        at[die["at"]] = die
        if stack:
            stack[-1][1]["kids"].append(die)
        stack.append((depth, die))
    return at


class _Types:
    def __init__(self, dies):
        self.dies = dies

    def scoped(self, die):
        """A type's name as code writes it, with its namespaces."""
        path, up = [die["name"]], die["up"]
        while up and up["tag"] in ("namespace", "structure_type", "class_type"):
            path.insert(0, up.get("name", ""))
            up = up["up"]
        return "::".join(x for x in path if x)

    def text(self, ref, inner="", cpp=False):
        """The type in C, around a name or nothing."""
        die = self.dies.get(ref)
        if die is None:
            return "void" + (" " + inner if inner else "")
        tag, sub = die["tag"], die.get("type")
        if tag in ("const_type", "volatile_type", "restrict_type"):
            word, under = {"const_type": "const", "volatile_type": "volatile", "restrict_type": ""}[tag], self.dies.get(sub)
            if under and under["tag"] in ("pointer_type", "restrict_type"):
                return self.text(sub, (word + " " + inner).strip(), cpp)
            return (word + " " + self.text(sub, inner, cpp)).strip()
        if tag in ("pointer_type", "reference_type", "rvalue_reference_type"):
            mark, under = {"pointer_type": "*", "reference_type": "&", "rvalue_reference_type": "&&"}[tag], self._under(sub)
            wrap = under and under["tag"] in ("array_type", "subroutine_type")
            return self.text(sub, f"({mark}{inner})" if wrap else mark + inner, cpp)
        if tag == "array_type" and "GNU_vector" not in die:
            return self.text(sub, inner + "".join(f"[{self.length(x)}]" if self.length(x) is not None else "[]" for x in die["kids"] if x["tag"] == "subrange_type"), cpp)
        if tag == "subroutine_type":
            return self.text(sub, inner + "(" + (", ".join(self.text(k.get("type"), "", cpp) for k in die["kids"] if k["tag"] == "formal_parameter") or "void") + ")", cpp)
        name = self.scoped(die) if die.get("name") else "?"
        word = "" if cpp or tag in ("base_type", "typedef") else {"structure_type": "struct ", "union_type": "union ", "enumeration_type": "enum "}.get(tag, "")
        return word + name + (" " + inner if inner else "")

    def _under(self, ref):
        die = self.dies.get(ref)
        while die and die["tag"] in ("const_type", "volatile_type", "restrict_type"):
            die = self.dies.get(die.get("type"))
        return die

    @staticmethod
    def length(sub):
        n = sub.get("count", sub["upper_bound"] + 1 if isinstance(sub.get("upper_bound"), int) else None)
        return n if isinstance(n, int) else None

    def shape(self, ref, cpp, seen=()):
        """What a type holds: {"k": int, float, bool, char, enum, ptr, ref, struct, array, func, void or bad, ...}."""
        die, const, name = self.dies.get(ref), False, None
        while die and die["tag"] in ("const_type", "volatile_type", "restrict_type", "typedef", "atomic_type"):
            const = const or die["tag"] == "const_type"
            if die["tag"] == "typedef" and name is None:
                name = self.scoped(die)
            ref = die.get("type")
            die = self.dies.get(ref)
        if die is None:
            return {"k": "void", "size": 1, "const": const, "type": "unsigned char"}
        tag, size = die["tag"], die.get("byte_size", 0)
        if name and tag == "structure_type" and not die.get("name"):
            text = name
        else:
            text = name if name and tag in ("structure_type", "union_type", "enumeration_type", "class_type", "base_type") else self.text(ref, "", cpp)
        out = {"size": size, "const": const, "type": text}
        if tag == "base_type":
            how, said = str(die.get("encoding", "")), die["name"]
            kind = "bool" if "boolean" in how else "complex" if "complex" in how else "float" if "float" in how else "char" if said == "char" else "int"
            if size > 8 and kind != "complex" or kind == "complex" and size > 16:
                return dict(out, k="bad", why=f"it uses {said}, a number of {size * 8} bits that not every chip here has")
            return dict(out, k=kind, signed="unsigned" not in how)
        if tag == "enumeration_type":
            return dict(out, k="enum", values=[x["const_value"] for x in die["kids"] if isinstance(x.get("const_value"), int)][:64] or [0])
        if tag == "pointer_type" or "reference" in tag:
            under = self._under(die.get("type"))
            goal = self.dies.get(die.get("type"))
            while goal and goal["tag"] in ("const_type", "volatile_type", "typedef", "restrict_type"):
                goal = self.dies.get(goal.get("type"))
            loop = goal is not None and goal["at"] in seen
            to = {"k": "loop", "at": goal["at"], "const": False} if loop else self.shape(die.get("type"), cpp, seen) if len(seen) < 6 else {"k": "void", "size": 1, "const": True, "type": "unsigned char"}
            return dict(out, k="ref" if "reference" in tag else "ptr", to=to, name=(under or {}).get("name", ""), points=self.text(die.get("type"), "", cpp))
        if tag in ("structure_type", "class_type", "union_type"):
            if die.get("declaration"):
                return dict(out, k="bad", why=f"{text} is only named in this file, not defined")
            fields = [{"name": x.get("name", ""), "bits": "bit_size" in x, "t": self.shape(x.get("type"), cpp, (*seen, die["at"]))} for x in die["kids"] if x["tag"] in ("member", "inheritance") and "external" not in x and x.get("tag") == "member" and not str(x.get("name", "")).startswith("_vptr")]
            if any("virtual" in str(x.get("virtuality", "")) for x in die["kids"]):
                return dict(out, k="bad", why=f"{text} has virtual functions, which need a real object")
            return dict(out, k="struct", at=die["at"], fields=fields[:1] if tag == "union_type" else fields, union=tag == "union_type")
        if tag == "array_type":
            dims = [self.length(x) for x in die["kids"] if x["tag"] == "subrange_type"]
            to = self.shape(die.get("type"), cpp, seen)
            for n in reversed(dims):
                to = {"k": "array", "n": n, "to": to, "const": to["const"], "size": (n or 0) * to.get("size", 0), "type": ""}
            return dict(to, type=name or f"__typeof__({self.text(die.get('type'), '', cpp)}) __attribute__((vector_size({size or 16})))" if "GNU_vector" in die else self.text(ref, "", cpp), vector="GNU_vector" in die)
        return dict(out, k="func" if tag == "subroutine_type" else "bad", why=f"it uses {text}, which can't be made up")


def types(source, got, target, lang):
    """The chosen function's parameters and result as this target's compiler sees them."""
    file, cpp = "kernel.cpp" if lang == "c++" else "kernel.c", lang == "c++"
    with tempfile.TemporaryDirectory(prefix="emb-") as tmp:
        Path(tmp, file).write_text(source, encoding="utf-8")
        code, _, err = core._call([*(x for x in target["command"] if not re.fullmatch(r"-O\w+", x)), "-O0", "-g", "-fstandalone-debug", "-c", file, "-o", "types.o"], tmp, 30)
        if code != 0:
            raise Broken([x for x in core._problems(err) if x["level"] == "error"] or [{"line": 1, "col": 1, "level": "error", "text": _reason(err)}])
        _, text, _ = core._call([str(core.LLVM / "llvm-dwarfdump"), "--debug-info", "types.o"], tmp, 30, 60_000_000)
    dies = _dies(text)
    t = _Types(dies)
    path = got["path"]
    subs = [d for d in dies.values() if d["tag"] == "subprogram" and "low_pc" in d]
    for d in subs:                                                        # a function in a namespace is declared there and defined outside
        d["said"] = dies.get(d.get("specification"), d)
    sub = next((d for d in subs if d["said"].get("name") == got["name"] and t.scoped(d["said"]) == path), None) or next((d for d in subs if d["said"].get("name") == got["name"]), None)
    if not sub:
        raise Refused(f"The compiler left out {got['name']}. An #if around it may be off for this target.")
    params = [dict(name=k.get("name") or f"argument {i + 1}", text=t.text(k.get("type"), "", cpp), t=t.shape(k.get("type"), cpp)) for i, k in enumerate(x for x in sub["kids"] if x["tag"] == "formal_parameter")]
    result = t.shape(sub["said"].get("type"), cpp) if sub["said"].get("type") else None
    return {"params": params, "result": result, "symbol": sub.get("linkage_name") or sub["said"].get("linkage_name") or got["name"], "result_text": t.text(sub["said"].get("type"), "", cpp) if result else "void"}


# ---------------------------------------------------------------- what to give it

_SIZES = re.compile(r"(?i)^_*(n\w{0,2}|num\w*|\w*_?(len|length|size|count|cnt|samples|elements|width|height|rows|cols|bytes)|blocksize|num_?\w+)$")
_INSIDE = re.compile(r"(?i)^_*([nwh]|stride|pitch|cap|capacity)$")                  # and in a struct, where no code says what a member is for
_STEP, _FIRST = re.compile(r"(?i)^_*(\w+_)?(stride|step|skip|inc|incr|pitch)\w?$"), re.compile(r"(?i)^_*(lo|low|left|start|begin|first|from|offset|off|\w+_(start|offset))$")
_ELEMENT = re.compile(r"(\]|(->|\.)\s*\w+|(^|[^\w\s)\]])\s*\*\s*(\+\+|--)?\s*\w+(\+\+|--)?)\s*$")          # what stands before `< key` when one number of a buffer is compared with it


def _is_size(name, body):
    x = re.escape(name)
    if _STEP.match(name) or _FIRST.match(name):
        return False
    if any(not _ELEMENT.search(body[max(0, m.start() - 80):m.start()]) for m in re.finditer(rf"(?<!-)[<>]=?\s*\(?\s*(\(\w+\)\s*)?{x}\b(?!\s*[\[(.]|->)", body)):
        return True
    return bool(re.search(rf"\b{x}\s*(--|>>=|[-]=)|--\s*{x}\b|\bwhile\s*\(\s*{x}\s*\)|\b{x}\s*(>|!=)\s*0", body))


def _walks(name, body):
    """Whether the function goes along this pointer, rather than using the one thing it points at."""
    x = re.escape(name)
    return bool(re.search(rf"\b{x}\s*(\[|\+)|(\+\+|--)\s*{x}\b|\b{x}\s*(--|-=)|\+\s*{x}\b", body))


def _bad(t):
    """Why nothing can be made up for this type, or None. A pointer to a function inside a struct is left empty instead."""
    if t["k"] in ("bad", "func"):
        return t["why"] if t["k"] == "bad" else "nothing here can make up a function for it to call"
    if t["k"] == "struct":
        return next((w for w in (_bad(x["t"]) for x in t["fields"] if x["t"]["k"] != "ptr") if w), None)
    return _bad(t["to"]) if t["k"] in ("array", "ptr", "ref") and t["to"]["k"] != "loop" else None


class _Writer:
    """Writes the C that fills each buffer, and the C that writes it down again, in the same order. Each buffer is a site with its own length."""

    def __init__(self):
        self.sites, self.sized, self.cursor = [], False, 0

    def buffer(self, var, name, t, depth, top, walks=True):
        """Statements that make a buffer of t, fill it and put its address in `var`."""
        t = _solid(t)
        chain = t["k"] == "struct" and any(_back(x["t"], t) for x in t["fields"])
        s, i, q = len(self.sites), f"i{depth}", f"q{depth}"
        self.sites.append({"name": name, "bytes": max(1, t.get("size") or 1), "top": top, "text": t["k"] == "char", "chain": chain, "walks": walks, "nested": _pointers(t)})
        declared, cast = _around(t, "*" + q), _around(t, "*")
        inside = self.value(f"{q}[{i}]", name, t, depth + 1, (t, q, i, f"c{depth}"))
        return (f"{{ em_u64 z{depth} = em_save(); __SIZE_TYPE__ c{depth} = em_arg({s}); {declared} = ({cast})em_alloc({s}, c{depth}, sizeof *{q}); "
                f"for (__SIZE_TYPE__ {i} = 0; {i} < c{depth}; {i}++) {{ {inside} }} {var} = (void *){q}; em_load(z{depth}); }}")

    def written(self, t, depth):
        """Statements that write a buffer down again, found by its place in the order they were made."""
        t = _solid(t)
        s, i, q = self.cursor, f"i{depth}", f"q{depth}"
        self.cursor += 1
        inside = self.write(f"{q}[{i}]", t, depth + 1, not t["const"])
        return f"{{ {_around(t, '*' + q)} = ({_around(t, '*')})em_again(); em_part({s}); " + (f"__SIZE_TYPE__ c{depth} = em_arg({s}); for (__SIZE_TYPE__ {i} = 0; {i} < c{depth}; {i}++) {{ {inside} }} " if inside else "") + "}"

    def value(self, at, name, t, depth, own=None):
        if "?" in t["type"]:                                              # a type without a name can only be asked for by where it stands
            t = dict(t, type=f"__typeof__({at})")
        k, put = t["k"], f"*({t['type']} *)&({at})"
        if k == "int" and "." in name and (_SIZES.match(name.split(".")[-1]) or _INSIDE.match(name.split(".")[-1])):
            self.sized = True
            return f"{put} = ({t['type']})em_arg({MOST - 1});"
        if k in ("int", "bool"):
            return f"{put} = ({t['type']})(em_int(){' & 1' if k == 'bool' else ''});"
        if k == "char":
            return f"{put} = ({t['type']})em_text({f'{own[2]} + 1 == {own[3]}' if own and own[0] is t else '0'});"
        if k == "enum":
            return f"{{ static const long long v[] = {{{', '.join(map(str, t['values']))}}}; {put} = ({t['type']})v[em_one({len(t['values'])})]; }}"
        if k == "float":
            return f"em_float((void *)&({at}), {t['size']});"
        if k == "complex":
            half = t["size"] // 2
            return f"em_float((char *)&({at}), {half}); em_float((char *)&({at}) + {half}, {half});"
        if k == "array":
            i = f"i{depth}"
            return f"for (__SIZE_TYPE__ {i} = 0; {i} < {t['n'] or 0}; {i}++) {{ {self.value(_item(at, t, i), name, t['to'], depth + 1)} }}"
        if k == "struct":
            return " ".join(filter(None, (self.field(at, name, x, depth, own) for x in t["fields"])))
        if k == "ptr":
            slot = f"*(void **)&({at})"
            if own and _back(t, own[0]):
                _, q, i, c = own
                word = name.split(".")[-1].lower()
                to = f"{i} ? (void *)&{q}[{i} - 1]" if re.search("prev|parent|back", word) else f"{' 2 *' if re.search('left|right', word) else ''} {i} + {2 if 'right' in word else 1} < {c} ? (void *)&{q}[{'2 * ' if re.search('left|right', word) else ''}{i} + {2 if 'right' in word else 1}]"
                return f"{slot} = {to.strip()} : (void *)0;"
            return self.buffer(slot, name if "." in name else name + "[]", t["to"], depth, False) if _followed(t, depth) else f"{slot} = (void *)0;"
        return ""

    def field(self, at, name, x, depth, own):
        if not x["name"]:
            return self.value(at, name, x["t"], depth, own) if x["t"]["k"] == "struct" else ""
        if x["bits"]:
            return f"{at}.{x['name']} = ({x['t']['type']})em_int();"
        return self.value(f"{at}.{x['name']}", f"{name}.{x['name']}", x["t"], depth, own)

    def write(self, at, t, depth, out):
        k = t["k"]
        if k in ("int", "bool", "char", "enum"):
            return f"em_put('i', (long long)({at}));" if out else ""
        if k == "float":
            return f"em_bits('{_LETTER[t['size']]}', (const void *)&({at}), {t['size']});" if out else ""
        if k == "complex":
            half = t["size"] // 2
            return "".join(f"em_bits('{_LETTER[half]}', (const char *)&({at}) + {x}, {half}); " for x in (0, half)) if out else ""
        if k == "array":
            i = f"i{depth}"
            inside = self.write(_item(at, t, i), t["to"], depth + 1, out)
            return f"for (__SIZE_TYPE__ {i} = 0; {i} < {t['n'] or 0}; {i}++) {{ {inside} }}" if inside else ""
        if k == "struct":
            return " ".join(filter(None, (self.write(f"{at}.{x['name']}" if x["name"] else at, x["t"], depth, out and not x["t"]["const"]) for x in t["fields"] if x["name"] or x["t"]["k"] == "struct")))
        if k == "ptr":
            mark = f"em_where((const void *)({at}));" if out and t["to"]["k"] != "func" else ""
            return mark + (" " + self.written(t["to"], depth) if _followed(t, depth) else "")
        return ""


_LETTER = {2: "h", 4: "f", 8: "d"}


def _item(at, t, i):
    """One element. A vector's can't have its address taken, so it is reached through a pointer."""
    return f"(({t['to']['type']} *)&({at}))[{i}]" if t.get("vector") else f"{at}[{i}]"


def _followed(t, depth):
    """Whether a pointer inside something gets a buffer of its own. One that isn't points nowhere."""
    return t["to"]["k"] not in ("loop", "func", "bad") and "?" not in t["to"].get("type", "") and depth <= 6


def _back(t, own):
    """A pointer from a struct to its own kind, as in a list or a tree."""
    return t["k"] == "ptr" and t["to"]["k"] == "loop" and t["to"]["at"] == own.get("at")


def _solid(t):
    """What a pointer walks over: rows whose length is itself an argument count as their numbers, one after another."""
    while t["k"] == "array" and t["n"] is None:
        t = t["to"]
    return t


def _pointers(t):
    return t["k"] in ("ptr", "ref") or any(_pointers(x["t"]) for x in t.get("fields", ())) or t["k"] == "array" and _pointers(t["to"])


def _around(t, name):
    """A declaration of `name` with type t: in C an array's length stands behind the name."""
    m = re.match(r"([^\[]*?)((?:\[\d*\])+)$", t["type"]) if t["k"] == "array" and not t.get("vector") else None
    return f"{m[1].strip()} ({name}){m[2]}" if m else f"{t['type']} {name}"


def adapter(p, lang):
    """The C or C++ around the function. It stands in one file with the source, so that it knows every type the source has."""
    cpp, w = lang == "c++", p["writer"]
    out = ['#include "kernel.' + ("cpp" if cpp else "c") + '"', '#include "em.h"', *w["declare"], "EM_C void em_setup(void) {", *("  " + x for x in w["fill"]), "}"]
    for name in ["target", *(["reference"] if p["reference"] else [])]:
        f = p["path"] if name == "target" else "reference"
        out.append(f"static __typeof__(&{f}) volatile em_{name}_ = &{f};")
        kept = "" if not p["result"] else "em_r = &" if p["result"]["k"] == "ref" else "em_r = "
        out.append(f"EM_C void em_{name}(void) {{ {kept}em_{name}_({', '.join(w['args'])}); }}")
    if not p["reference"]:
        out.append("EM_C void em_reference(void) {}")
    return "\n".join([*out, "EM_C void em_dump(void) {", *("  " + x for x in w["dump"]), "}", ""])


def _write(p, body):
    """The pieces adapter() puts together, and the list of buffers."""
    w, declare, args, fill, dump = _Writer(), [], [], [], []
    p["numbers"] = []
    for k, x in enumerate(p["params"]):
        t, var = x["t"], f"em_a{k}"
        w.cursor = len(w.sites)
        if t["k"] in ("ptr", "ref"):
            declare.append(f"static void *{var};")
            fill.append(w.buffer(var, x["name"], t["to"], 0, True, t["k"] == "ptr" and (_walks(x["name"], body) or t["to"]["k"] != "struct")))
            dump.append(w.written(t["to"], 0))
            args.append(f"*({t['points']} *){var}" if t["k"] == "ref" else f"({x['text']}){var}" if p["lang"] == "c++" else var)
        elif t["k"] in ("struct", "array", "complex"):
            declare.append(f"static {_around(t, var)};")
            fill.append(w.value(var, x["name"], t, 1))
            dump.append(w.write(var, t, 1, False))
            args.append(var)
        else:
            slot = MOST - 2 - len(p["numbers"])
            p["numbers"].append(dict(x, slot=slot))
            args.append(f"em_real{t['size'] * 8}({slot})" if t["k"] == "float" else f"({t['type']})em_arg({slot})")
    if p["result"]:
        t = p["result"]
        declare.append("static const void *em_r;" if t["k"] in ("ptr", "ref") else f"static {_around(t, 'em_r')};")
        dump.append("em_part(-1); " + ("em_where(em_r);" if t["k"] in ("ptr", "ref") else w.write("em_r", _flat(t), 1, True)))
    p.update(sites=w.sites, sized=w.sized, writer={"declare": declare, "args": args, "fill": fill, "dump": [x for x in dump if x]})


def _flat(t):
    """A returned struct without what its pointers point at: only where they point."""
    if t["k"] == "struct":
        return dict(t, fields=[dict(x, t=dict(x["t"], to={"k": "loop", "at": 0}) if x["t"]["k"] == "ptr" and x["t"]["to"]["k"] != "func" else x["t"]) for x in t["fields"]])
    return t


def public(p):
    """What a page or a report needs of a plan."""
    return dict({k: p[k] for k in ("function", "path", "line", "functions", "symbol", "n", "bytes", "made_up", "says", "checked", "buffers", "unknown", "returns", "reference")}, params=[{"name": x["name"], "type": x["text"]} for x in p["params"]])


_plans, _lock = collections.OrderedDict(), threading.Lock()


def plan(source, target, lang="c", function=None):
    """Everything about calling one function on one target. Raises Refused, Choose or Broken with the reason in words."""
    key = (source, target["key"], target["small"], target.get("most"), lang, function)
    with _lock:
        if key in _plans:
            _plans.move_to_end(key)
            return _plans[key]
    p = _plan(source, target, lang, function)
    with _lock:
        _plans[key] = p
        while len(_plans) > 60:
            _plans.popitem(last=False)
    return p


def _plan(source, target, lang, function):
    if len(source) > core.MAX_SOURCE:
        raise Refused("The source is over 200 KB.")
    got, every = pick(source, function)
    clean = plain(source, got, every)
    said = {m[1]: m[2] for m in re.finditer(r"^\s*//@\s*(\w+)\s*=\s*(.+?)\s*$", source, re.M)}
    t = types(clean, got, target, lang)
    p = {"function": got["name"], "path": got["path"], "line": got["line"], "functions": [{"name": f["name"], "line": f["line"]} for f in every], "source": clean, "lang": lang, "symbol": t["symbol"], "result": t["result"], "returns": t["result_text"],
         "params": t["params"], "reference": any(f["name"] == "reference" for f in functions(source)) and got["name"] != "reference", "flops": said.pop("flops", None), "tolerance": None}
    for x in p["params"]:
        why = _bad(x["t"])
        if why:
            raise Refused(f"{got['name']} can't be called here: {x['name']} is {x['text']}, and {why}.")
    if p["result"] and _bad(p["result"]) and p["result"]["k"] != "ptr":
        raise Refused(f"{got['name']} can't be called here: it returns {t['result_text']}, and {_bad(p['result'])}.")
    if "tolerance" in said:
        try:
            p["tolerance"] = float(said.pop("tolerance"))
        except ValueError as err:
            raise Refused("tolerance must be a number, such as 1e-5.") from err
    _write(p, got["body"])
    if len(p["sites"]) + len(p["numbers"]) > MOST - 2:
        raise Refused(f"{got['name']} takes more than {MOST - 2} numbers and buffers.")
    sizes = [x for x in p["numbers"] if x["t"]["k"] == "int" and (x["name"] == "n" or x["name"] not in said and _is_size(x["name"], got["body"]))]
    for x in p["numbers"]:
        x["is_size"] = any(x is y for y in sizes)
    n = said.pop("n", None)
    if n is not None and (not re.fullmatch(r"\d{1,9}", n) or int(n) < 1):
        raise Refused("n must be a whole number from 1 to 999999999.")
    p["free"] = n is None and bool(sizes or p["sized"] or any(s["text"] or s["chain"] for s in p["sites"]))
    p["n"] = int(n) if n else {0: 256, 1: 256, 2: 16}.get(len(sizes), 8)
    p["given"], p["said_n"] = said, n is not None
    names = {x["name"] for x in p["params"]}
    p["unknown"] = sorted(set(said) - names)
    for k, v in said.items():
        if k in names:
            core.evaluate(v, p["n"])
    p["key"] = json.dumps([clean, adapter(p, lang)])
    if p["free"]:                                                        # small enough for the target, whatever the function does with it
        while p["n"] > 4 and sized(p, p["n"])["bytes"] > target["small"]:
            p["n"] //= 2
        while len(sizes) < 2 and p["n"] * 2 <= target.get("most", 0):    # and as large as fits, if the target asks: short calls overlap, which hides what a loop costs
            at = time.monotonic()
            try:
                up = sized(p, p["n"] * 2)
            except Refused:
                break
            if not up["checked"] or up["bytes"] > target["small"] or time.monotonic() - at > 2:
                break
            p["n"] *= 2
    now = sized(p, p["n"])
    p.update(bytes=now["bytes"], made_up=now["made_up"], says=now["says"], checked=now["checked"], buffers=now["buffers"])
    return p


_probed = collections.OrderedDict()


def sized(p, n):
    """One size: the arguments' values, each buffer's length and the bytes they take on this target, and in words what was made up."""
    given, numbers, made = p["given"], [], []
    for x in p["numbers"]:
        t, most = x["t"], 127 if x["t"]["size"] == 1 else 32767 if x["t"]["size"] == 2 else 2 ** 31 - 1
        if x["name"] == "n" and t["k"] == "int":
            v, own = n, not p["said_n"]
        elif x["name"] in given:
            v, own = core.evaluate(given[x["name"]], n), False
        else:
            v, own = min(n, most) if x["is_size"] else 1.5 if t["k"] == "float" else ord("a") if t["k"] == "char" else t["values"][0] if t["k"] == "enum" else 1 if t["k"] == "bool" or _STEP.match(x["name"]) else 0 if _FIRST.match(x["name"]) else 3, True
        v = float(v) if t["k"] == "float" else int(v)
        numbers.append((x["slot"], v, t))
        if own:
            made.append(f"{x['name']} = {v:g}" if t["k"] == "float" else f"{x['name']} = '{chr(v)}'" if t["k"] == "char" else f"{x['name']} = {v}")
    counts, open_, why = [], [], ""
    for i, s in enumerate(p["sites"]):
        if s["top"] and s["name"] in given:
            c = int(core.evaluate(given[s["name"]], n))
            if c < 1:
                raise Refused(f"{s['name']} would hold {c} numbers.")
            counts.append(c)
        else:
            counts.append(None)
            open_.append(i)
    if open_:
        need = _probe(p, n, numbers, counts)
        why = need.get("why", "")
        for i in open_:
            s = p["sites"][i]
            c = max(1, need["need"][i]) if need.get("need") else 1 if not s["walks"] else n ** max(1, sum(x["is_size"] for x in p["numbers"]))
            counts[i] = max(c, n) if s["text"] or s["chain"] else c
    total, many = 0, 1
    for i, s in enumerate(p["sites"]):
        above = counts[i - 1] if not s["top"] and i else 1
        many = many * above if not s["top"] else 1
        s_total = counts[i] * s["bytes"] * many
        total += s_total
    if total > 512 << 20:
        raise Refused(f"The buffers would take {total >> 20:,} MB. The limit is 512 MB.")
    made += [f"*{p['sites'][i]['name']}" if counts[i] == 1 and p["sites"][i]["top"] else f"{p['sites'][i]['name']}[{counts[i]}]" for i in open_]
    size = f"{total:,} bytes" if total < 1024 else f"{total / 1024:.3g} KB" if total < 1 << 20 else f"{total / (1 << 20):.3g} MB"
    text = f"{p['function']}, line {p['line']}. " + (f"Made up: {', '.join(made)}. " if made else "") + (f"{size} of data{', with made-up values' if not open_ else ''}." if total else "It takes no buffers.")
    if why:
        text += f" The lengths are a guess: {why}"
    return {"n": n, "numbers": numbers, "counts": counts, "bytes": total, "made_up": made, "says": text, "checked": not why, "buffers": [{"name": s["name"], "count": c, "bytes": s["bytes"], "given": i not in open_} for i, (s, c) in enumerate(zip(p["sites"], counts))]}


def packed(p, now):
    """The numbers the adapter reads: a length for each buffer, then the arguments from the other end, as 64-bit words."""
    words = [0] * MOST
    words[:len(now["counts"])] = now["counts"]
    words[MOST - 1] = now["n"]
    for slot, v, t in now["numbers"]:
        words[slot] = struct.unpack("<q", struct.pack({2: "<e", 4: "<f", 8: "<d"}[t["size"]], v).ljust(8, b"\0"))[0] if t["k"] == "float" else (v + 2 ** 63) % 2 ** 64 - 2 ** 63
    return struct.pack(f"<{MOST}q", *words)


# ---------------------------------------------------------------- on this Mac

def _reason(err):
    lines = err.strip().splitlines() or ["the build failed"]
    return next((x.split("error: ", 1)[1] for x in lines if "error: " in x), lines[-1])[:300]


_built = collections.OrderedDict()


def mac(p, words, mode, timeout=5):
    """Run the function here, in the sandbox: `probe` watches every load and store, `target` and `reference` write down what it left."""
    with _lock:
        if p["key"] not in _built:
            _built[p["key"]] = None, _build_mac(p)
            while len(_built) > 12:
                _built.popitem(last=False)
        program = _built[p["key"]][1]
    if isinstance(program, str):
        raise Refused(program)
    with tempfile.TemporaryDirectory(prefix="emb-") as tmp:
        real = os.path.realpath(tmp)
        Path(tmp, "run").write_bytes(program)
        Path(tmp, "run").chmod(0o755)
        Path(tmp, "in.bin").write_bytes(words)
        code, out, err = core._call(["/usr/bin/sandbox-exec", "-p", core.SANDBOX.format(tmp=real), f"{real}/run", mode], real, timeout)
        if code is None:
            raise Refused(f"on this Mac it was still running after {timeout} seconds with these inputs.")
        if code != 0:
            said = (out.strip().splitlines() or [""])[-1]
            raise Refused(said if said.startswith("it ") else core.SIGNALS.get(-code, f"on this Mac it ended with code {code}."))
        return out if mode == "probe" else Path(tmp, "out.bin").read_bytes()


def _build_mac(p):
    """The program, or why there is none."""
    clang = "clang" if "clang" in core.tools()["compilers"] else "apple-clang"
    lang, ext = p["lang"], "cpp" if p["lang"] == "c++" else "c"
    cmd, tflags, _, _ = core._base(clang, "arm-native", lang)
    plain_ = [x for x in cmd if x not in ("-x", "c++", *core.EXTRA) and not x.startswith(("-D", "-std="))]
    watch = ["-fsanitize-coverage=trace-pc-guard,trace-loads,trace-stores"]
    with tempfile.TemporaryDirectory(prefix="emb-") as tmp:
        source = re.sub(r'section\s*\(\s*"[^"]*"\s*\)', "used", p["source"])          # a chip's RAM section has a name that a Mac program can't have
        Path(tmp, f"kernel.{ext}").write_text(source, encoding="utf-8")
        Path(tmp, f"call.{ext}").write_text(adapter(p, lang))
        for f in ("em.h", "mac.c", "shared.h", "watched.c"):
            shutil.copy(HERE / f, tmp)
        for args in ([*cmd, *tflags, "-O1", "-w", "-g0", "-Dmain=em_users_main", "-ffp-contract=off", "-fno-vectorize", "-fno-slp-vectorize", "-fno-access-control" if lang == "c++" else "-w", *(["-fno-exceptions"] if lang == "c++" else []), *watch, "-c", f"call.{ext}", "-o", "call.o"],
                     [*plain_, "-O1", "-w", "-fno-builtin", *watch, "-c", "watched.c", "-o", "watched.o"], [*plain_, "-O1", "-w", "-c", "mac.c", "-o", "mac.o"],
                     [*plain_, "call.o", "watched.o", "mac.o", *(["-lc++"] if lang == "c++" else []), "-o", "run"]):
            code, _, err = core._call(args, tmp, 30)
            if code != 0:
                lost = re.findall(r'"_(\w+)", referenced from', err)
                why = f"it needs {', '.join(lost[:3])}" if lost else _reason(err).rstrip(".")
                return f"it doesn't build for this Mac ({why})."
        return Path(tmp, "run").read_bytes()


def _probe(p, n, numbers, counts):
    """How much of each buffer the function touches, from one watched run on large ones."""
    key = (p["key"], n)
    with _lock:
        if key in _probed:
            return _probed[key]
    big = []
    for i, (s, c) in enumerate(zip(p["sites"], counts)):
        room = (4 << 20 if s["top"] else 64 << 10) // s["bytes"]
        big.append(c if c is not None else max(n, 1) if s["nested"] or s["text"] or s["chain"] else max(1, min(room, max(4096, 4 * n ** 3))) if s["top"] else max(1, min(room, 4 * max(n, 64) ** 2)))
    now = {"n": n, "counts": big, "numbers": numbers}
    try:
        need, before = [0] * len(big), []
        for t in mac(p, packed(p, now), "probe").splitlines():
            m = re.match(r"site (\d+) (-?\d+) (-?\d+)$", t)
            if m:
                i = int(m[1])
                need[i] = int(m[3])
                if int(m[2]) < 0:
                    before.append(p["sites"][i]["name"])
        got = {"need": need}
        if before:
            got["why"] = f"it also reads before the start of {' and '.join(before)}."
    except Refused as err:
        got = {"why": str(err)}
    with _lock:
        _probed[key] = got
        while len(_probed) > 400:
            _probed.popitem(last=False)
    return got


# ---------------------------------------------------------------- two results

def compare(p, a, b):
    """Two dumps, number by number: the same, or the largest relative difference and where it is."""
    if a == b:
        return {"same": True, "max": 0.0}
    u, v = list(struct.iter_unpack("<cq", a)), list(struct.iter_unpack("<cq", b))
    if len(u) != len(v):
        raise Refused(f"The two runs wrote down {len(u):,} and {len(v):,} numbers, so they can't be compared.")
    worst, where, index, part, i = 0.0, None, 0, None, 0
    real = lambda c, x: struct.unpack({b"f": "<f", b"d": "<d", b"h": "<e"}[c], struct.pack("<q", x)[:{b"f": 4, b"d": 8, b"h": 2}[c]])[0]  # noqa: E731
    for (c, x), (_, y) in zip(u, v):
        if c == b"P":
            part, i = x, 0
            continue
        i += 1
        if x == y:
            continue
        g, h = (real(c, x), real(c, y)) if c in b"fdh" else (x, y)
        if g == h or g != g and h != h:
            continue
        d = float("inf") if g != g or h != h or c == b"p" else abs(g - h) / max(abs(g), abs(h), 1e-300) if max(abs(g), abs(h)) != float("inf") else float("inf")
        if d > worst:
            worst, where, index = d, "what it returns" if part == -1 else p["sites"][part]["name"], i - 1
    return {"same": worst == 0.0, "max": worst if worst != float("inf") else None, "buffer": where, "index": index}
