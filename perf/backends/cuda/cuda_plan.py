"""A launch for an ordinary .cu kernel: which function, how many blocks, and made-up arguments. Reads text only."""
from __future__ import annotations

import re
from pathlib import Path

ELEMENTS = 1 << 22          # what a count argument becomes when nobody says: 4 Mi elements, 16 MiB of floats
SIDE = 2048                 # one side of a two-dimensional problem
STEPS = 64                  # a number of repeats
BLOCK = 256
MOST_BYTES = 1 << 30        # one array; the studio itself refuses more than 2 GiB together
COUNT = re.compile(r"^(n|m|k|len|length|size|num|count|total|elements|elems|nnz|samples)$|^(n|num|len)_|_(n|len|length|size|count|num)$|^(num|n)[A-Z]|(Count|Size|Len|Length)$", re.I)
SIDES = re.compile(r"^(rows|cols|columns|width|height|w|h|nx|ny|nz|depth|stride|pitch|dim)$", re.I)
REPEAT = re.compile(r"iter|step|round|repeat|pass|loops|epoch", re.I)
OFFSETS = re.compile(r"offset|row_?ptr|indptr|row_?start", re.I)
SIZES = {"char": 1, "bool": 1, "short": 2, "int": 4, "unsigned": 4, "float": 4, "half": 2, "double": 8, "long": 8, "size_t": 8,
         "int8_t": 1, "uint8_t": 1, "int16_t": 2, "uint16_t": 2, "int32_t": 4, "uint32_t": 4, "int64_t": 8, "uint64_t": 8}
FLOATS = {"float", "double", "half"}


class CannotLaunch(ValueError):
    """What stops this kernel from being launched as it is, in words for the person."""


MEETS = re.compile(r"while\s*\([^{;]*gridDim|gridDim[^;{]*;[^}]*while\s*\(")      # a block spins until others arrive
RESIDENT = 58       # SMs on an L4


def plain(text):
    """The source without comments and strings, every line kept where it was."""
    def blank(m):
        return re.sub(r"[^\n]", " ", m.group(0))
    return re.sub(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"", blank, text, flags=re.S)


def closing(text, start, pair="()"):
    depth = 0
    for i in range(start, len(text)):
        depth += (text[i] == pair[0]) - (text[i] == pair[1])
        if depth == 0:
            return i
    raise CannotLaunch("The file has an unclosed bracket.")


def structs(text):
    """Bytes of each plain struct, so an array of them gets the right length. One this can't size is left out."""
    out = {}
    for m in re.finditer(r"\bstruct\s+(?:alignas\s*\(\s*\d+\s*\)\s*)?(\w+)\s*\{", text):
        body, size, widest = text[m.end():closing(text, m.end() - 1, "{}")], 0, 1
        for part in filter(None, (p.strip() for p in body.split(";"))):
            kind = re.match(r"(?:const\s+)?(unsigned\s+\w+(?=\s+\w)|[\w]+)\s+(.+)$", part, re.S)
            one = kind and size_of(kind[1], out)
            if not one or "(" in part or "*" in part:
                break
            align = min(one, 16) if re.search(r"[234]$", kind[1]) is None else 4
            for name in kind[2].split(","):
                count = 1
                for dim in re.findall(r"\[([^\]]*)\]", name):
                    if not dim.strip().isdigit():
                        break
                    count *= int(dim)
                size = (size + align - 1) // align * align + one * count
            widest = max(widest, align)
        else:
            out[m[1]] = (size + widest - 1) // widest * widest
    return out


def size_of(kind, known):
    kind = " ".join(w for w in kind.split() if w not in ("const", "volatile", "struct", "signed"))
    if kind in known:
        return known[kind]
    if kind in ("unsigned long long", "long long", "unsigned long"):
        return 8
    words = kind.split()
    lanes = re.fullmatch(r"u?(char|short|int|float|double|half|long|longlong)([1234])", kind)
    if lanes:
        return {"longlong": 8}.get(lanes[1], SIZES.get(lanes[1], 4)) * int(lanes[2])
    return SIZES.get(words[-1]) if words else None


def kernels(text):
    """Every __global__ function: {name, line, params, body, from, to}. Templates are named, and refused later."""
    code, known, out = plain(text), None, []
    for m in re.finditer(r"__global__\b", code):
        name = re.compile(r"(?:\s|__launch_bounds__\s*\([^)]*\)|void|static|inline|__\w+__)*(\w+)\s*\(").match(code, m.end())
        if not name:
            continue
        opening = name.end() - 1
        end = closing(code, opening)
        brace = re.compile(r"\s*\{").match(code, end + 1)
        if not brace:
            continue            # a declaration
        last = closing(code, brace.end() - 1, "{}")
        known = structs(code) if known is None else known
        before = code[max(0, m.start() - 200):m.start()]
        out.append({"name": name[1], "params": params(code[opening + 1:end], known), "body": code[brace.end():last],
                    "line": code.count("\n", 0, name.start(1)) + 1, "last": code.count("\n", 0, last) + 1,
                    "template": bool(re.search(r"template\s*<[^;{}]*>\s*(?:static\s+|inline\s+)*$", before))})
    return out


def params(text, known):
    out, depth, part = [], 0, ""
    for ch in text + ",":
        depth += (ch in "<([") - (ch in ">)]")
        if ch != "," or depth:
            part += ch
            continue
        part, one = "", part.split("=")[0].strip()
        if not one or one == "void":
            continue
        name = re.search(r"(\w+)\s*(\[\s*\d*\s*\])?$", one)
        kind = one[:name.start()].strip()
        star = kind.count("*") + bool(name[2])
        base = re.sub(r"\b(const|volatile|__restrict__|__restrict|restrict)\b|[*&]", " ", kind)
        base = " ".join(base.split())
        out.append({"name": name[1], "type": base, "pointer": star, "bytes": size_of(base, known),
                    "input": star == 1 and "const" in kind.split("*")[0].split(), "struct": base in known})
    return out


def pick(text, function=None):
    found = kernels(text)
    if not found:
        raise CannotLaunch("There is no __global__ function in this file.")
    if function is None:
        if len(found) > 1:
            raise CannotLaunch("Name one of its kernels: " + ", ".join(k["name"] for k in found) + ".")
        return found[0]
    for k in found:
        if k["name"] == function:
            if k["template"]:
                raise CannotLaunch(f"{function} is a template. Add a plain __global__ function that calls it with real types.")
            return k
    raise CannotLaunch(f"There is no kernel called {function}. There are: {', '.join(k['name'] for k in found)}.")


def number(v):
    return f'"{v}"' if isinstance(v, str) else str(v).lower() if isinstance(v, bool) else repr(v)


def launch(kernel, given=None, meets=False):
    """{toml, inputs, made_up, n, grid, block}. `given` holds what the person said: argument name -> value or length."""
    given = dict(given or {})
    body, made, scalars, lines = kernel["body"], [], {}, []
    names = {p["name"] for p in kernel["params"]} | {"grid", "block"}
    unknown = sorted(set(given) - names)
    if unknown:
        raise CannotLaunch(f"{kernel['name']} has no argument {', '.join(unknown)}. It has: {', '.join(p['name'] for p in kernel['params'])}, and grid and block can be set.")
    for p in kernel["params"]:
        if p["pointer"] > 1 or p["bytes"] is None:
            raise CannotLaunch(f"The argument {p['name']} ({p['type']}{'*' * p['pointer']}) can't be made up. Wrap the kernel in one that takes plain arrays and numbers.")
    counts = [p["name"] for p in kernel["params"] if not p["pointer"] and p["type"] not in FLOATS and COUNT.search(p["name"])]
    sides = [p["name"] for p in kernel["params"] if not p["pointer"] and p["type"] not in FLOATS and SIDES.search(p["name"])]
    for p in kernel["params"]:
        if p["pointer"]:
            continue
        name = p["name"]
        if name in given:
            scalars[name] = given[name]
            continue
        if p["type"] in FLOATS:
            v = 0.5
        elif name in counts and not sides:
            v = ELEMENTS if len(counts) == 1 else SIDE
        elif name in sides or name in counts:
            v = SIDE
        else:
            v = STEPS if REPEAT.search(name) else 7
        scalars[name] = v
        made.append(f"{name} = {v}")
    sized = [int(scalars[x]) for x in dict.fromkeys(sides + counts)]
    n = 1
    for v in sized:
        n *= max(1, v)
    if not sized:
        n = ELEMENTS
    for p in kernel["params"]:
        if not p["pointer"]:
            lines.append(f"{p['name']} = {number(scalars[p['name']])}")
            continue
        name, count = p["name"], int(given.get(p["name"], n))
        if name not in given:
            if OFFSETS.search(name) and p["type"] in ("int", "unsigned", "unsigned int"):
                count += 1
            count = min(count, MOST_BYTES // p["bytes"])
        whole = p["type"] not in FLOATS and not p["struct"] and not re.match(r"(float|double|half)\d", p["type"])
        subscript = re.search(r"\[[^\]]*\b" + re.escape(name) + r"\s*\[", body)
        masked = re.search(r"\[\s*" + re.escape(name) + r"\s*\[[^\]]*\]\s*&\s*\w+\s*\]", body)
        bound = any(re.search(r"\b" + re.escape(name) + r"\s*\[", part) for part in re.findall(r"\b(?:for|while)\s*\(([^{]*)", body)) \
            or re.search(r"=\s*[^;\n]*\b" + re.escape(name) + r"\s*\[", body) and re.search(r"\bfor\b|\[", body)
        if not p["input"]:
            fill, words = f'fill = "zero", n = {count}', "zeros"
        elif p["struct"]:
            fill, words = f'fill = "randn", dtype = "float32", n = {count * p["bytes"] // 4}', "random numbers"
        elif not whole:
            lanes = int(p["type"][-1]) if p["type"][-1] in "1234" and p["type"] not in FLOATS else 1
            fill, words = f'fill = "randn", n = {count * lanes}', "random numbers"
        elif OFFSETS.search(name) and p["bytes"] == 4:
            fill, words = f'fill = "offsets", n = {count}, total = {n}', "offsets of rows of equal length"
        elif masked or not subscript and not bound:
            fill, words = (f'fill = "randbytes", n = {count}' if p["bytes"] == 1 else f'fill = "randint", n = {count}, lo = 0, hi = {1 << 30}'), "random whole numbers"
        elif subscript and p["bytes"] == 4:
            fill, words = f'fill = "perm", n = {count}', "every index once, in random order"
        elif p["bytes"] == 4 and p["type"][-1] not in "1234":
            fill, words = f'fill = "randint", n = {count}, lo = 0, hi = {max(1, min(n, 1 << 30) - 1)}', "random whole numbers"
        else:
            fill, words = f'fill = "randbytes", n = {count}', "random bytes"
        lines.append(f"{name} = {{ {fill} }}")
        made.append(f"{name}: {count} {p['type']}, {words}" if name not in given else f"{name}: {words}")
    block, grid = given.get("block"), given.get("grid")
    if block is None:
        block = [16, 16, 1] if re.search(r"threadIdx\.y", body) else [BLOCK, 1, 1]
        made.append("block of " + " x ".join(map(str, block[:2] if block[1] > 1 else block[:1])) + " threads")
    block = block if isinstance(block, list) else [int(block), 1, 1]
    if grid is None and meets:          # more blocks than fit at once would wait for each other for ever
        grid = [min(RESIDENT, 1 << 16), 1, 1]
        made.append(f"grid of {RESIDENT} blocks, one for each SM of an L4, because the blocks wait for each other")
    if grid is None:
        flat = re.search(r"blockIdx\.x\s*\*\s*\(?\s*(\(int\)\s*)?(blockDim\.x|\w+)", body)
        if re.search(r"blockIdx\.y", body) and len(sized) > 1:
            grid = [-(-sized[1] // block[0]), -(-sized[0] // block[1]), 1]
        elif flat or not sized or "blockIdx" not in body:
            grid = [max(1, min(65535, -(-n // (block[0] * block[1])))), 1, 1]
        else:
            grid = [max(1, min(65535, sized[0])), 1, 1]         # a block for a row
        made.append("grid of " + " x ".join(map(str, grid[:2] if grid[1] > 1 else grid[:1])) + " blocks")
    grid = grid if isinstance(grid, list) else [int(grid), 1, 1]
    toml = f"grid = {grid}\nblock = {block}\n\n[args]\n" + "\n".join(lines) + "\n"
    return {"toml": toml, "made_up": made, "n": n, "grid": grid, "block": block,
            "inputs": {**scalars, **{p["name"]: int(given.get(p["name"], n)) for p in kernel["params"] if p["pointer"]},
                       "grid": grid, "block": block}}


def bindable(text, kernel):
    """(source, what was changed). The studio launches only arrays of numbers, so an array of structs is taken as floats and cast
    back in the kernel's first statement. No line moves, and a cast is no instruction."""
    casts, code = [], plain(text)
    start = [m.start() for m in re.finditer(r"__global__\b", code) if re.search(r"\b" + kernel["name"] + r"\s*\($", code[m.start():code.find("(", m.start()) + 1])]
    opening = code.index("(", start[0]) if start else None
    if opening is None or not any(p["struct"] and p["pointer"] == 1 for p in kernel["params"]):
        return text, []
    end = closing(code, opening)
    brace = code.index("{", end)
    head = text[opening:end]
    for p in (p for p in kernel["params"] if p["struct"] and p["pointer"] == 1):
        const = "const " if p["input"] else ""
        head, n = re.subn(r"(?:\bconst\s+|\bstruct\s+)*\b" + re.escape(p["type"].split()[-1]) + r"\b(?:\s+const\b)?(\s*\*[^,]*?)\b" + re.escape(p["name"]) + r"\b",
                          lambda m: f"{const}float{m[1]}{p['name']}_floats", head, count=1)
        if n:
            casts.append(f"{const}{p['type']}* {p['name']} = reinterpret_cast<{const}{p['type']}*>({p['name']}_floats);")
    return text[:opening] + head + text[end:brace + 1] + " " + " ".join(casts) + text[brace + 1:], casts


def read(path, function=None, given=None):
    """(source to build, kernel, launch plan)."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    kernel = pick(text, function)
    plan = launch(kernel, given, MEETS.search(plain(text)) is not None)
    text, casts = bindable(text, kernel)
    for p in kernel["params"] if casts else ():
        if p["struct"] and p["pointer"] == 1:
            plan["toml"] = re.sub(rf"^{re.escape(p['name'])} = ", f"{p['name']}_floats = ", plan["toml"], flags=re.M)
            plan["made_up"].append(f"{p['name']} is passed as an array of floats and cast back to {p['type']} in the kernel's first statement")
    return text, kernel, plan
