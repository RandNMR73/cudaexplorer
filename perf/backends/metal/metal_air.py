"""Reads and rewrites AIR, the LLVM IR that Apple's `metal` compiler makes of a kernel, as text.

Metal gives this Mac no hardware counter but a timestamp. So the counts here come from a second build of the same kernel that counts itself, and the causes
from builds in which one thing can be switched off. `Kernel` reads one kernel; `counting()` and `switches()` give the text of those builds.
"""
from __future__ import annotations

import re

COUNTS, LIMITS, GROUPS = 30, 29, 28            # the buffer places the extra arguments take; a kernel that uses them itself can't be rewritten
DEVICE, CONSTANT, GROUP = 1, 2, 3               # address spaces
FREE = {"getelementptr", "bitcast", "zext", "phi", "br", "ret", "insertelement", "extractelement", "shufflevector", "extractvalue", "insertvalue", "alloca",
        "switch", "unreachable", "ptrtoint", "inttoptr", "addrspacecast", "freeze", "call_free"}
LONG_INT = {"udiv", "sdiv", "urem", "srem"}
SIZES = {"i1": 1, "i8": 1, "i16": 2, "i32": 4, "i64": 8, "half": 2, "bfloat": 2, "float": 4}


class Cant(Exception):
    """This kernel can't be read or rewritten, and the text says why."""


def type_of(text):
    """(element, lanes) of a type such as `<4 x float>`; a pointer or a struct is one of itself."""
    m = re.match(r"<(\d+) x ([\w.]+)>$", text)
    return (m[2], int(m[1])) if m else (text, 1)


def split(text):
    """The parts between the top-level commas."""
    out, depth, start, quoted = [], 0, 0, False
    for i, ch in enumerate(text):
        if ch == '"':
            quoted = not quoted
        elif quoted:
            continue
        elif ch in "([{<":
            depth += 1
        elif ch in ")]}>":
            depth -= 1
        elif ch == "," and not depth:
            out.append(text[start:i].strip())
            start = i + 1
    last = text[start:].strip()
    return out + [last] if last else out


def value(text):
    """The type and the name of an operand such as `i32 addrspace(1)* nocapture %v3`."""
    text = text.strip()
    m = re.search(r"(%[\w.$-]+|@[\w.$-]+|[-\w.+]+)$", text)
    name = m[1] if m else ""
    kind = text[:m.start()].strip() if m else text
    kind = re.sub(r"\s+(nocapture|noundef|readonly|writeonly|readnone|nonnull|align \d+|dereferenceable\(\d+\)|\"[^\"]*\")", "", kind)
    return kind.strip(), name


class Op:
    """One instruction. `kind` is its opcode, or for a call the name of what it calls."""
    __slots__ = ("text", "name", "kind", "type", "args", "line", "file", "space", "bytes", "pointer", "ptype", "cost", "site")

    def __init__(self, text):
        self.text, self.line, self.file, self.space, self.bytes, self.pointer, self.ptype, self.site = text, None, None, None, 0, None, None, None
        body = re.split(r", ![a-z]", text.strip(), maxsplit=1)[0]
        body = re.sub(r", align \d+$", "", body)
        m = re.match(r"(%[\w.$-]+) = (.*)$", body)
        self.name, body = (m[1], m[2]) if m else (None, body)
        body = re.sub(r"^(tail |musttail |notail )", "", body)
        self.kind = body.split(None, 1)[0] if body else ""
        rest = body[len(self.kind):].strip()
        self.type, self.args, self.cost = "", re.findall(r"%[\w.$-]+", rest), None
        if self.kind == "call":
            m = re.match(r"(?:[a-z]+ )*?([^@]*?)@([\w.$\"-]+)\((.*)\)", rest)
            if not m:
                self.kind = "call_other"
                return
            kind = m[1].split()
            self.kind, self.type = m[2], " ".join(x for x in kind if x not in ("fast", "nnan", "ninf", "nsz", "arcp", "contract", "afn", "reassoc"))
            if ".atomic." in self.kind:
                self.ptype, self.pointer = value(split(m[3])[0])
                self.space = GROUP if ".local." in self.kind else DEVICE
                self.bytes = 8 if self.kind.endswith("64") else 4
        elif self.kind in ("load", "store"):
            rest = re.sub(r"^(volatile |atomic )+", "", rest)
            parts = split(rest)
            what = parts[0] if self.kind == "load" else value(parts[0])[0]
            self.type = what
            self.ptype, self.pointer = value(parts[1])
            m = re.search(r"addrspace\((\d)\)\*$", self.ptype)
            self.space = int(m[1]) if m else 0
            element, lanes = type_of(what)
            self.bytes = SIZES.get(element, 8) * lanes
        else:
            words = re.sub(r"^((fast|nnan|ninf|nsz|arcp|contract|afn|reassoc|nuw|nsw|exact|inbounds) )+", "", rest)
            if self.kind in ("icmp", "fcmp"):
                words = words.split(None, 1)[1]
            m = re.match(r"(<\d+ x [\w.]+>|[\w.]+)", words)
            self.type = m[1] if m else ""

    @property
    def memory(self):
        return self.pointer is not None and self.space in (DEVICE, CONSTANT, GROUP)

    @property
    def atomic(self):
        return ".atomic." in self.kind


class Block:
    def __init__(self, name):
        self.name, self.ops, self.next = name, [], []


class Kernel:
    def __init__(self, text, function=None, toolchain="/usr/metal/"):
        self.text, self.lines = text, text.splitlines()
        self.meta = {m[1]: m[2] for m in re.finditer(r"^(!\d+) = (?:distinct )?(.*)$", text, re.M)}
        m = re.search(r"^!air\.kernel = !\{(.*)\}", text, re.M)
        rows = [self.meta[x.strip()] for x in m[1].split(",")] if m else []
        self.kernels = [re.search(r"@([\w.$]+)", r)[1] for r in rows]
        if not self.kernels:
            raise Cant("There is no compute kernel in this file.")
        if function is None and len(self.kernels) > 1:
            raise Cant("This file has several kernels. Choose one: " + ", ".join(self.kernels) + ".")
        self.function = function or self.kernels[0]
        if self.function not in self.kernels:
            raise Cant(f"There is no kernel called {self.function}. There are: {', '.join(self.kernels)}.")
        self.row = next(k for k, v in self.meta.items() if v in rows and re.search(rf"@{re.escape(self.function)}\b", v))
        self.toolchain = toolchain
        start = next(i for i, x in enumerate(self.lines) if x.startswith("define ") and re.search(rf"@{re.escape(self.function)}\(", x))
        end = next(i for i in range(start, len(self.lines)) if self.lines[i] == "}")
        self.range = start, end
        head = self.lines[start]
        a = head.index("(", head.index("@" + self.function))
        depth = 0
        for b in range(a, len(head)):
            depth += {"(": 1, ")": -1}.get(head[b], 0)
            if not depth:
                break
        self.before, self.after = head[:a], head[b + 1:]
        self.params = [value(p) for p in split(head[a + 1:b])]
        self.head = [self._rename(p) for p in split(head[a + 1:b])]
        self.params = [(t, self._rename(n)) for t, n in self.params]
        self._blocks(self.lines[start + 1:end])
        self.uses = {}
        for o in self.ops():
            for x in o.args:
                self.uses[x] = self.uses.get(x, 0) + 1
        self.made = {o.name: o for o in self.ops() if o.name}
        self.arguments = self._arguments()
        self.sites = [o for o in self.ops() if o.memory and o.space == DEVICE]
        for i, o in enumerate(self.sites):
            o.site = i
        for b in self.blocks:
            for o in b.ops:
                o.file, o.line = self.where(o.text)
        self._borrow()
        self._loops()

    def _borrow(self):
        """An instruction that the compiler moved out of a loop has lost its line: it gets the line of the first one that uses it."""
        for _ in range(4):
            for o in self.ops():
                if o.line is None and o.name:
                    user = next((x for x in self.ops() if x.line and o.name in x.args), None)
                    if user:
                        o.file, o.line = user.file, user.line

    @staticmethod
    def _rename(text):
        """Numbered values must be numbered in order, so nothing could be put between them. Names have no such rule."""
        return re.sub(r"%(\d+)\b", r"%v\1", text)

    def _blocks(self, body):
        numbered = sum(1 for _, n in self.params if re.fullmatch(r"%v\d+", n))
        self.blocks, now = [], None
        for line in body:
            m = re.match(r"([\w.$-]+):", line)
            if m:
                now = Block("v" + m[1] if m[1].isdigit() else m[1])
                self.blocks.append(now)
                continue
            if not line.strip():
                continue
            if now is None:
                now = Block(f"v{numbered}")
                self.blocks.append(now)
            if now.ops and now.ops[-1].kind == "switch" and "]" not in now.ops[-1].text:
                now.ops[-1] = Op(now.ops[-1].text + " " + self._rename(line.strip()))      # a switch is printed over several lines
                continue
            now.ops.append(Op(self._rename(line)))
        for b in self.blocks:
            b.next = re.findall(r"label %([\w.$-]+)", b.ops[-1].text)
        self.at = {b.name: b for b in self.blocks}

    def ops(self):
        return [o for b in self.blocks for o in b.ops]

    def _file(self, ref, seen=8):
        while ref and seen:
            row, seen = self.meta.get(ref, ""), seen - 1
            m = re.search(r"file: (!\d+)", row)
            if m:
                f = re.search(r'filename: "([^"]*)", directory: "([^"]*)"', self.meta.get(m[1], ""))
                return (f[1] if f[1].startswith("/") or not f[2] else f"{f[2]}/{f[1]}") if f else None
            m = re.search(r"scope: (!\d+)", row)
            ref = m[1] if m else None
        return None

    def where(self, text):
        """The line of the person's own file that an instruction came from: out of Apple's headers, to whoever called them."""
        m = re.search(r"!dbg (!\d+)", text)
        ref = m[1] if m else None
        for _ in range(64):
            row = self.meta.get(ref or "", "")
            m = re.search(r"DILocation\(line: (\d+)", row)
            if not m:
                return None, None
            scope, up = re.search(r"scope: (!\d+)", row), re.search(r"inlinedAt: (!\d+)", row)
            file = self._file(scope[1]) if scope else None
            if file and self.toolchain not in file and int(m[1]):
                return file, int(m[1])
            if not up:
                return None, None
            ref = up[1]
        return None, None

    def _arguments(self):
        rows = [x.strip() for x in re.search(r"\{(.*)\}", self.meta[split(self.meta[self.row].strip("!{}"))[2]])[1].split(",") if x.strip()]
        out = []
        for ref, (kind, name) in zip(rows, self.params):
            row = self.meta[ref]
            what = re.search(r'i32 \d+, !"air\.([\w.]+)"', row)

            def of(key, row=row):
                m = re.search(rf'!"air\.{key}", (?:i32 (\d+)|!"([^"]*)")', row)
                return None if not m else int(m[1]) if m[1] else m[2]
            space = re.search(r"addrspace\((\d)\)\*$", kind)
            info = re.search(r'!"air\.struct_type_info", (!\d+)', row)
            fields = re.findall(r'i32 (\d+), i32 (\d+), i32 (\d+), !"([^"]*)", !"([^"]*)"', self.meta.get(info[1], "")) if info else []
            out.append({"what": what[1] if what else "?", "index": of("location_index"), "name": of("arg_name") or name, "type": of("arg_type_name"), "size": of("arg_type_size"),
                        "align": of("arg_type_align_size"), "fixed": of("buffer_size"), "space": int(space[1]) if space else None, "value": name, "ir": kind,
                        "fields": [(int(a), int(b), int(c), t, n) for a, b, c, t, n in fields], "writes": '"air.read_write"' in row or '"air.write"' in row, "row": ref})
        return out

    def base(self, pointer, seen=None):
        """The argument that an address was worked out from, or None when that isn't one buffer for sure."""
        seen = set() if seen is None else seen
        found = set()
        todo = [pointer]
        buffers = {a["value"]: a for a in self.arguments if a["space"] in (DEVICE, CONSTANT)}
        while todo:
            p = todo.pop()
            if p in seen:
                continue
            seen.add(p)
            if p in buffers:
                found.add(p)
                continue
            o = self.made.get(p)
            if o is None:
                return None
            if o.kind == "getelementptr":
                parts = split(re.split(r", !", re.sub(r"^.*?getelementptr (inbounds )?", "", o.text.strip()))[0])
                todo.append(value(parts[1])[1])
            elif o.kind == "bitcast":
                todo.append(o.args[0])
            elif o.kind == "phi":
                todo += re.findall(r"\[ (%[\w.$-]+),", o.text)
                if len(re.findall(r"\[ ", o.text)) != len(re.findall(r"\[ %", o.text)):
                    return None
            elif o.kind == "select":
                todo += o.args[-2:]
            else:
                return None
        return buffers[found.pop()] if len(found) == 1 else None

    def _loops(self):
        """Loop headers, the blocks in each loop, and whether what ends a loop came out of memory."""
        names, back, state = [b.name for b in self.blocks], [], {}
        stack = [(names[0], iter(self.at[names[0]].next))]
        state[names[0]] = 1
        while stack:
            name, it = stack[-1]
            for n in it:
                if state.get(n) == 1:
                    back.append((name, n))
                elif n not in state:
                    state[n] = 1
                    stack.append((n, iter(self.at[n].next)))
                    break
            else:
                state[name] = 2
                stack.pop()
        before = {}
        for b in self.blocks:
            for n in b.next:
                before.setdefault(n, []).append(b.name)
        self.loops = {}
        for tail, head in back:
            inside, todo = {head}, [tail]
            while todo:
                x = todo.pop()
                if x not in inside:
                    inside.add(x)
                    todo += before.get(x, [])
            self.loops.setdefault(head, set()).update(inside)
        loaded = {o.name for o in self.ops() if o.name and (o.memory and o.space != CONSTANT or o.space == 0 and o.pointer)}
        while True:
            more = {o.name for o in self.ops() if o.name and o.name not in loaded and loaded.intersection(o.args)}
            if not more:
                break
            loaded |= more
        self.loaded = loaded
        self.tainted = set()
        for head, inside in self.loops.items():
            for name in inside:
                b = self.at[name]
                if any(n not in inside for n in b.next) and loaded.intersection(b.ops[-1].args):
                    self.tainted.add(head)
        self.barrier_in = {h for h, inside in self.loops.items() for n in inside for o in self.at[n].ops if o.kind.startswith("air.wg.barrier")}

    def depth(self, block):
        return sum(block in inside for inside in self.loops.values())

    # --- the other builds ---

    def _room(self):
        for a in self.arguments:
            if a["what"] == "buffer" and a["space"] in (DEVICE, CONSTANT) and a["index"] in (COUNTS, LIMITS, GROUPS):
                raise Cant(f"The kernel uses buffer {a['index']}, which the counting build needs for itself.")
            if a["what"] not in ("buffer",) and a["ir"].endswith("*") and a["space"] in (DEVICE, CONSTANT) or "texture" in a["what"]:
                raise Cant("The kernel reads textures or other objects, which the counting build doesn't follow.")

    def _write(self, params, blocks, extra=(), declares=()):
        """The whole module with this kernel's arguments and blocks replaced. `extra` is [(parameter, its type, its air metadata)]."""
        lines, (start, end) = list(self.lines), self.range
        top = max(int(k[1:]) for k in self.meta)
        row = self.meta[self.row]
        m = re.match(r"(!\{void \()(.*)(\)\* @[\w.$]+, )(!\d+), (!\d+)(.*)\}$", row)
        if not m:
            raise Cant("The compiler wrote this kernel's description in a form this tool doesn't know.")
        args = [x.strip() for x in re.search(r"\{(.*)\}", self.meta[m[5]])[1].split(",") if x.strip()]
        types, more = [x for x in split(m[2])], []
        for i, (param, kind, meta) in enumerate(extra):
            params = params + [param]
            types.append(kind)
            more.append(f"!{top + 1 + i} = !{{i32 {len(args)}, {meta}}}")
            args.append(f"!{top + 1 + i}")
        n = top + 1 + len(extra)
        more.append(f"!{n} = !{{{', '.join(args)}}}")
        lines = [f"{self.row} = {m[1]}{', '.join(types)}{m[3]}{m[4]}, !{n}{m[6]}}}" if x.startswith(self.row + " = ") else x for x in lines]
        body = [f"{self.before}({', '.join(params)}){self.after}"]
        for name, ops in blocks:
            body.append(f"{name}:")
            body += [x if x.startswith(" ") else "  " + x for x in ops]
        body.append("}")
        have = set(re.findall(r"^declare .*?@([\w.$]+)\(", self.text, re.M))
        body += [d for d in declares if re.search(r"@([\w.$]+)\(", d)[1] not in have]
        return "\n".join(lines[:start] + body + lines[end + 1:] + more) + "\n"

    @staticmethod
    def _buffer(name, place, space=DEVICE, element="i32", size=4, bytes_=None):
        kind = f"{element} addrspace({space})*"
        fixed = f'!"air.buffer_size", i32 {bytes_}, ' if bytes_ else ""
        meta = (f'!"air.buffer", {fixed}!"air.location_index", i32 {place}, i32 1, !"{"air.read" if space == CONSTANT else "air.read_write"}", !"air.address_space", i32 {space}, '
                f'!"air.arg_type_size", i32 {size}, !"air.arg_type_align_size", i32 {size}, !"air.arg_type_name", !"{"ulong" if size == 8 else "uint"}", !"air.arg_name", !"{name}"')
        return f'{kind} noundef "air-buffer-no-alias" %{name}', kind, meta

    def _limits(self, n):
        """The constant buffer the switches read: 64-bit numbers, a mask for each access, then 1 and 1 (see `counting`)."""
        return self._buffer("kx_limits", LIMITS, CONSTANT, "i64", 8, 8 * (n + 2))

    def _masked(self, o, k, out):
        """The same access with its distance from the start of its buffer cut by a mask that the caller sets. Returns the new line, or None when the buffer isn't known."""
        a = self.base(o.pointer)
        if a is None:
            return None
        t = f"%kx{k}"
        out.append(f"  {t}p = ptrtoint {o.ptype} {o.pointer} to i64")
        out.append(f"  {t}b = ptrtoint {a['ir']} {a['value']} to i64")
        out.append(f"  {t}o = sub i64 {t}p, {t}b")
        out.append(f"  {t}m = and i64 {t}o, %kx_mask{o.site}")
        out.append(f"  {t}c = bitcast {a['ir']} {a['value']} to i8 addrspace({a['space']})*")
        out.append(f"  {t}g = getelementptr i8, i8 addrspace({a['space']})* {t}c, i64 {t}m")
        out.append(f"  {t}q = bitcast i8 addrspace({a['space']})* {t}g to {o.ptype}")
        return re.sub(rf"(\* (?:[a-z]+ )*){re.escape(o.pointer)}\b", rf"\g<1>{t}q", o.text, count=1)

    def _masks(self, out):
        for o in self.sites:
            out.append(f"  %kx_at{o.site} = getelementptr inbounds i64, i64 addrspace(2)* %kx_limits, i64 {o.site}")
            out.append(f"  %kx_mask{o.site} = load i64, i64 addrspace(2)* %kx_at{o.site}, align 8")

    @staticmethod
    def _phis(ops):
        n = 0
        while n < len(ops) and ops[n].kind == "phi":
            n += 1
        return n

    def _assemble(self, make, fuse, limit, flush):
        """Blocks with `make(block, ops after the phis) -> lines` for each, a fuse in the loops of `fuse`, and `flush(out)` before every return."""
        new, moved = [], {}
        for i, b in enumerate(self.blocks):
            n = self._phis(b.ops)
            top, rest = [o.text for o in b.ops[:n]], []
            if i == 0:
                rest += ["  %kx_blown = alloca i32, align 4", "  store i32 0, i32* %kx_blown, align 4"]
                for h in fuse:
                    rest += [f"  %kx_f_{h} = alloca i32, align 4", f"  store i32 0, i32* %kx_f_{h}, align 4"]
            body = make(b, b.ops[n:], i == 0)
            if body and b.ops[-1].kind == "ret":
                last = body.pop()
                flush(body, b.name)
                body.append(last)
            if b.name in fuse:                      # a counter that no loop condition can escape
                h = b.name
                top += [f"  %kx_f1_{h} = load i32, i32* %kx_f_{h}, align 4", f"  %kx_f2_{h} = add i32 %kx_f1_{h}, 1", f"  store i32 %kx_f2_{h}, i32* %kx_f_{h}, align 4",
                        f"  %kx_f3_{h} = icmp ugt i32 %kx_f2_{h}, {limit}", f"  br i1 %kx_f3_{h}, label %kx_out, label %kx_in_{h}"]
                new += [(h, top), (f"kx_in_{h}", rest + body)]
                moved[h] = f"kx_in_{h}"
            else:
                new.append((b.name, top + rest + body))
        if fuse:
            out = ["  store i32 1, i32* %kx_blown, align 4"]
            flush(out, "kx_out")
            new.append(("kx_out", out + ["  ret void"]))
        for name, lines in new:                     # a value that came from a split block now comes from its second half
            for j, x in enumerate(lines):
                if re.match(r"\s*%[\w.$-]+ = phi ", x):
                    lines[j] = re.sub(r", %([\w.$-]+) \]", lambda m: f", %{moved.get(m[1], m[1])} ]", x)
        return new

    def counting(self, limit=1 << 20):
        """The text of a build that counts: how often each block ran, for how many SIMD groups, how far into each buffer it reached, and each group's share.

        The counts go to buffer COUNTS as pairs of 32-bit halves: 4 words a block, then one word `blown`, one the most turns of a block in a thread, then one
        for each argument with the farthest byte it reached, over 16. GROUPS holds each threadgroup's operations.
        """
        self._room()
        blocks = [b.name for b in self.blocks]
        far = [a["value"] for a in self.arguments if a["what"] == "buffer" and a["space"] in (DEVICE, CONSTANT) and not a["fixed"]]
        bump = "call i32 @air.atomic.global.add.u.i32(i32 addrspace(1)* nocapture {p}, i32 {v}, i32 0, i32 2, i1 true)"
        weight = {b.name: sum(work(o) for o in b.ops) for b in self.blocks}

        def make(b, ops, first):
            out = []
            if first:
                for x in blocks:
                    for p in ("n", "s"):
                        out += [f"  %kx_{p}_{x} = alloca i32, align 4", f"  store i32 0, i32* %kx_{p}_{x}, align 4"]
                for j in range(len(far)):
                    out += [f"  %kx_far{j} = alloca i64, align 8", f"  store i64 0, i64* %kx_far{j}, align 8"]
                self._masks(out)
                # Every lane adds 1, but the compiler mustn't know that it is the same for all. Where two branches meet it took "200 here, 0 there" for one number of the
                # whole SIMD group and counted all lanes on one side (Metal 32023.368, planted/checker.metal). So a lane reads its 1 from a place that depends on the lane.
                out += ["  %kx_f = call i1 @air.simd_is_first()", "  %kx_fz = zext i1 %kx_f to i64", f"  %kx_fi = add i64 %kx_fz, {len(self.sites)}",
                        "  %kx_fp = getelementptr inbounds i64, i64 addrspace(2)* %kx_limits, i64 %kx_fi", "  %kx_fl = load i64, i64 addrspace(2)* %kx_fp, align 8", "  %kx_one = trunc i64 %kx_fl to i32"]
            x = b.name
            out += [f"  %kx_1_{x} = load i32, i32* %kx_n_{x}, align 4", f"  %kx_2_{x} = add i32 %kx_1_{x}, %kx_one", f"  store i32 %kx_2_{x}, i32* %kx_n_{x}, align 4",
                    f"  %kx_3_{x} = call i1 @air.simd_is_first()", f"  %kx_4_{x} = zext i1 %kx_3_{x} to i32", f"  %kx_5_{x} = load i32, i32* %kx_s_{x}, align 4",
                    f"  %kx_6_{x} = add i32 %kx_5_{x}, %kx_4_{x}", f"  store i32 %kx_6_{x}, i32* %kx_s_{x}, align 4"]
            for o in ops:
                if o.site is None:
                    out.append(o.text)
                    continue
                line = self._masked(o, o.site, out)
                if line is None:
                    out.append(o.text)
                    continue
                j, t = far.index(self.base(o.pointer)["value"]), f"%kx{o.site}"
                out += [f"  {t}1 = add i64 {t}o, {o.bytes}", f"  {t}2 = load i64, i64* %kx_far{j}, align 8", f"  {t}3 = icmp ugt i64 {t}1, {t}2",
                        f"  {t}4 = select i1 {t}3, i64 {t}1, i64 {t}2", f"  store i64 {t}4, i64* %kx_far{j}, align 8"]
                out.append(line)
            return out

        def flush(out, at):
            t = f"%kx_e_{at}_"

            def place(name, index):
                out.append(f"  {name} = getelementptr inbounds i32, i32 addrspace(1)* %kx_counts, i64 {index}")

            out.append(f"  {t}m0 = add i32 0, 0")
            most, sums = f"{t}m0", f"{t}m0"
            for i, x in enumerate(blocks):
                for w, p in enumerate(("n", "s")):
                    v = f"{t}{p}{i}"
                    out.append(f"  {v} = load i32, i32* %kx_{p}_{x}, align 4")
                    place(f"{v}l", 4 * i + 2 * w)
                    out.append(f"  {v}o = " + bump.format(p=f"{v}l", v=v))
                    out += [f"  {v}t = add i32 {v}o, {v}", f"  {v}c = icmp ult i32 {v}t, {v}o", f"  {v}h = zext i1 {v}c to i32"]
                    place(f"{v}u", 4 * i + 2 * w + 1)
                    out.append(f"  {v}x = " + bump.format(p=f"{v}u", v=f"{v}h"))
                v = f"{t}n{i}"
                out += [f"  {v}g = icmp ugt i32 {v}, {most}", f"  {v}a = select i1 {v}g, i32 {v}, i32 {most}", f"  {v}w = mul i32 {v}, {weight[x]}", f"  {v}k = add i32 {sums}, {v}w"]
                most, sums = f"{v}a", f"{v}k"
            n = 4 * len(blocks)
            out.append(f"  {t}b = load i32, i32* %kx_blown, align 4")
            place(f"{t}bp", n)
            out.append(f"  {t}bx = " + bump.format(p=f"{t}bp", v=f"{t}b"))
            top = "call i32 @air.atomic.global.max.u.i32(i32 addrspace(1)* nocapture {p}, i32 {v}, i32 0, i32 2, i1 true)"
            place(f"{t}mp", n + 1)
            out.append(f"  {t}mx = " + top.format(p=f"{t}mp", v=most))
            for j in range(len(far)):
                out += [f"  {t}f{j} = load i64, i64* %kx_far{j}, align 8", f"  {t}r{j} = add i64 {t}f{j}, 15", f"  {t}q{j} = lshr i64 {t}r{j}, 4",
                        f"  {t}z{j} = icmp ugt i64 {t}q{j}, 4294967295", f"  {t}y{j} = select i1 {t}z{j}, i64 4294967295, i64 {t}q{j}", f"  {t}w{j} = trunc i64 {t}y{j} to i32"]
                place(f"{t}p{j}", n + 2 + j)
                out.append(f"  {t}x{j} = " + top.format(p=f"{t}p{j}", v=f"{t}w{j}"))
            for j, c in enumerate("xyz"):
                out += [f"  {t}g{c} = extractelement <3 x i32> %kx_group, i32 {j}", f"  {t}l{c} = extractelement <3 x i32> %kx_all, i32 {j}"]
            out += [f"  {t}i1 = mul i32 {t}gz, {t}ly", f"  {t}i2 = add i32 {t}i1, {t}gy", f"  {t}i3 = mul i32 {t}i2, {t}lx", f"  {t}i4 = add i32 {t}i3, {t}gx",
                    f"  {t}i5 = zext i32 {t}i4 to i64", f"  {t}i6 = getelementptr inbounds i32, i32 addrspace(1)* %kx_groups, i64 {t}i5",
                    f"  {t}i7 = " + bump.format(p=f"{t}i6", v=sums)]
        extra = [self._buffer("kx_counts", COUNTS), self._limits(len(self.sites)), self._buffer("kx_groups", GROUPS),
                 ("<3 x i32> noundef %kx_group", "<3 x i32>", '!"air.threadgroup_position_in_grid", !"air.arg_type_name", !"uint3", !"air.arg_name", !"kx_group"'),
                 ("<3 x i32> noundef %kx_all", "<3 x i32>", '!"air.threadgroups_per_grid", !"air.arg_type_name", !"uint3", !"air.arg_name", !"kx_all"')]
        atomic = "(i32 addrspace(1)* nocapture, i32, i32, i32, i1)"
        text = self._write(list(self.head), self._assemble(make, list(self.loops), limit, flush), extra,
                           ["declare i1 @air.simd_is_first() convergent", f"declare i32 @air.atomic.global.add.u.i32{atomic}", f"declare i32 @air.atomic.global.max.u.i32{atomic}"])
        return text, {"blocks": blocks, "far": far, "words": 4 * len(blocks) + 2 + len(far)}

    def switches(self, atomics=True, barriers=True, uniform=False, limit=1 << 20):
        """The text of a build whose memory accesses each go through a mask, so that a cause can be switched off without another build.

        `atomics=False` makes each atomic operation a plain load, operation and store; `barriers=False` leaves barriers out; `uniform=True` gives all lanes of
        a SIMD group the position of one of them, so that they all go the same way. Which lane that is changes from group to group, so every kind of lane is met as often as before.
        """
        self._room()
        fuse = sorted(self.tainted)
        if fuse and self.barrier_in.intersection(fuse):
            raise Cant("How long a loop with a barrier in it runs depends on memory, so changing what it reads could stop the GPU.")
        if not atomics and any(o.name in self.loaded for h in self.tainted for n in self.loops[h] for o in self.at[n].ops if o.atomic):
            raise Cant("A loop waits for the value of an atomic operation, so it can't be taken out.")
        positions = [a for a in self.arguments if a["what"] in ("thread_position_in_grid", "thread_position_in_threadgroup", "thread_index_in_threadgroup", "thread_index_in_simdgroup")]
        if uniform and not positions:
            raise Cant("The threads of this kernel have no position to make alike.")
        names = {}

        def turn(new, kind):
            return [f"  {new}2 = lshr {kind} {new}1, 5", f"  {new}3 = mul {kind} {new}2, 13", f"  {new}4 = and {kind} {new}3, 31", f"  {new}5 = add {kind} {new}1, {new}4"]

        def swap(text):
            return re.sub(r"%[\w.$-]+", lambda m: names.get(m[0], m[0]), text) if names else text

        def make(b, ops, first):
            out = []
            if first:
                self._masks(out)
                if uniform:
                    for a in positions:
                        v, new = a["value"], f"%kx_same_{a['value'][1:]}"
                        if a["ir"].startswith("<"):
                            element, _ = type_of(a["ir"])
                            out += [f"  {new}0 = extractelement {a['ir']} {v}, i32 0", f"  {new}1 = and {element} {new}0, -32", *turn(new, element), f"  {new} = insertelement {a['ir']} {v}, {element} {new}5, i32 0"]
                        elif a["what"] == "thread_index_in_simdgroup":
                            out.append(f"  {new} = and {a['ir']} {v}, 0")
                        else:
                            out += [f"  {new}1 = and {a['ir']} {v}, -32", *turn(new, a["ir"]), f"  {new} = add {a['ir']} {new}5, 0"]
                        names[v] = new
            for o in ops:
                if o.kind.startswith("air.wg.barrier") and not barriers:
                    continue
                line = o.text
                if o.site is not None:
                    line = self._masked(o, o.site, out) or line
                if o.atomic and not atomics:
                    line = self._plain(o, line, out)
                    if line is None:
                        continue
                out.append(line)
            return [x if "%kx_same" in x and " = and " in x or "kx_same" in x else swap(x) for x in out] if first else [swap(x) for x in out]
        blocks = self._assemble(make, fuse, limit, lambda out, at: None)
        if names:
            blocks = [(n, [swap(x) if " = phi " in x else x for x in lines]) for n, lines in blocks]
        return self._write(list(self.head), blocks, [self._limits(len(self.sites))])

    def _plain(self, o, line, out):
        """An atomic operation without the atomic: load, do it, store."""
        m = re.search(r"@air\.atomic\.(?:global|local)\.([\w.]+)\((.*?)\)(?:,| #|$)", line)
        what, args = m[1].split("."), [value(x) for x in split(m[2])]
        kind, (ptype, p) = args[1][0] if len(args) > 1 and what[0] != "load" else o.type, args[0]
        name = o.name or f"%kx_r{id(o)}"
        if what[0] == "store":
            return f"  store {kind} {args[1][1]}, {ptype} {p}, align {o.bytes}"
        if what[0] == "load":
            return f"  {name} = load {o.type}, {ptype} {p}, align {o.bytes}"
        does = {"add": "fadd" if kind == "float" else "add", "sub": "fsub" if kind == "float" else "sub", "and": "and", "or": "or", "xor": "xor"}.get(what[0])
        if what[0] in ("max", "min", "xchg") or does:
            out.append(f"  {name} = load {kind}, {ptype} {p}, align {o.bytes}")
            t, v = f"%kx_t{len(out)}_{abs(hash(o.text)) % 10**9}", args[1][1]
            if does:
                out.append(f"  {t} = {does} {kind} {name}, {v}")
            elif what[0] == "xchg":
                t = v
            else:
                sign = "s" if "s" in what[1:] else "u"
                out += [f"  {t}c = icmp {sign}{'gt' if what[0] == 'max' else 'lt'} {kind} {name}, {v}", f"  {t} = select i1 {t}c, {kind} {name}, {kind} {v}"]
            return f"  store {kind} {t}, {ptype} {p}, align {o.bytes}"
        raise Cant(f"The atomic operation {what[0]} can't be taken out.")


# --- what an instruction asks of the machine ---

def price(o) -> str | None:
    """The kind of work an instruction is, as named in the chip's measured costs, or None when it costs nothing by itself."""
    k = o.kind
    element, _ = type_of(o.type)
    if k in FREE or k.startswith("llvm.") or not k:
        return None
    if o.memory:
        return "atomic" if o.atomic else {DEVICE: "device", CONSTANT: None, GROUP: "group"}[o.space]
    if o.space == 0 and o.pointer:
        return "private"
    if k.startswith("air."):
        name = k[4:]
        if name.startswith("wg.barrier"):
            return "barrier"
        if re.match(r"(simd|quad)_", name):
            return "simd"
        if name.startswith("convert"):
            return "convert"
        m = re.match(r"(?:fast_)?([a-z0-9_]+)", name)
        what = m[1] if m else name
        if what in ("sqrt", "rsqrt", "sin", "cos", "tan", "exp", "exp2", "exp10", "log", "log2", "log10", "pow", "powr", "atan", "atan2", "asin", "acos", "sincos", "sinh", "cosh", "tanh",
                    "fmod", "divide", "recip"):
            return {"rsqrt": "rsqrt", "sqrt": "sqrt", "exp2": "exp2", "log2": "log2"}.get(what, "sin" if what in ("sin", "cos", "tan", "sincos") else "exp")
        if what in ("fma", "mad"):
            return "half" if name.endswith("f16") else "float"
        if name.endswith(("f32", "f16")):
            return "half" if name.endswith("f16") else "float"
        return "int"
    if k in LONG_INT:
        # dividing by a number known when compiling becomes a multiplication and shifts
        last = re.split(r", ![a-z]", o.text)[0].rsplit(",", 1)[1].strip()
        if re.fullmatch(r"-?\d+", last):
            n = abs(int(last))
            return "int" if n and not n & (n - 1) else "mul"
        return "idiv64" if element == "i64" else "idiv"
    if k in ("fdiv", "frem"):
        return "fdiv"
    if k in ("fadd", "fsub", "fmul", "fneg", "fcmp"):
        return "half" if element == "half" else "float"
    if k == "mul":
        return "mul"
    if k in ("sitofp", "uitofp", "fptosi", "fptoui", "fpext", "fptrunc"):
        return "convert"
    if k in ("add", "sub", "and", "or", "xor", "shl", "lshr", "ashr", "icmp", "select", "trunc", "sext"):
        return None if k in ("trunc", "sext") else "int"
    return "int"


def lanes(o) -> int:
    return type_of(o.type)[1]


def work(o) -> int:
    """How many simple operations an instruction stands for, only to compare one threadgroup with another."""
    p = price(o)
    return 0 if p is None else lanes(o) * {"idiv": 8, "idiv64": 16, "fdiv": 4, "sin": 8, "exp": 8, "sqrt": 4, "rsqrt": 4}.get(p, 1)


def merged(block) -> set:
    """Additions that the GPU does together with the multiplication before them: the names of those multiplications."""
    made = {o.name: o for o in block.ops if o.name}
    uses = {}
    for o in block.ops:
        for a in o.args:
            uses[a] = uses.get(a, 0) + 1
    out = set()
    for o in block.ops:
        if o.kind in ("fadd", "fsub") and " fast " in o.text:
            for a in o.args:
                if a in made and made[a].kind == "fmul" and uses[a] == 1 and a not in out:
                    out.add(a)
                    break
    return out
