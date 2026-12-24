"""Which C becomes which instruction, found by compiling it here: nothing in the result is from memory.

Three questions, each answered by Homebrew's clang and read back with llvm-mc, which names the exact form of every line:
  intrinsics   every function and macro in clang's own ARM and x86 headers, compiled alone
  plain C      the snippets below, for both architectures
  the other    an intrinsic whose meaning clang writes in LLVM's neutral terms is compiled again for the other architecture
"""
from __future__ import annotations

import concurrent.futures
import re
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

BIN = Path("/opt/homebrew/opt/llvm/bin")
ALSO = "fp8+fp8dot2+fp8dot4+fp8fma+lut+faminmax+sm4+rcpc3+f16f32dot+f8f16mm+f8f32mm+f16mm+f16f32mm"
TARGET = {"arm64": ["--target=aarch64-linux-gnu", f"-mcpu=apple-m3+{ALSO}"], "x86_64": ["--target=x86_64-linux-gnu", "-march=x86-64-v3"]}
LLC = {"arm64": ["-mtriple=aarch64-linux-gnu", "-mcpu=apple-m3"], "x86_64": ["-mtriple=x86_64-linux-gnu", "-mcpu=x86-64-v3", "--x86-asm-syntax=intel"]}
MC = {"arm64": ["-triple=aarch64-linux-gnu", "-mattr=+all"], "x86_64": ["-triple=x86_64-linux-gnu", "--output-asm-variant=1"]}


def sh(cmd, text=None):
    return subprocess.run([str(x) for x in cmd], input=text, capture_output=True, text=True, timeout=240)


def include():
    return Path(sh([BIN / "clang", "-print-resource-dir"]).stdout.strip()) / "include"


# ---------------------------------------------------------------- the headers

def neon():
    out = {}
    text = (include() / "arm_neon.h").read_text()
    for m in re.finditer(r'^__ai __attribute__\(\(target\("([^"]*)"\)\)\) (\w+(?: \*)?) (\w+)\(([^)]*)\) \{', text, re.M):
        if not m[3].startswith("__"):
            args = [re.sub(r"\s*__p\d+$", "", a.strip()) for a in m[4].split(",") if a.strip() and a.strip() != "void"]
            out.setdefault(m[3], {"ret": m[2], "args": args, "needs": m[1]})
    for m in re.finditer(r"^#define (v\w+)\(([^)]*)\) __extension__ \(\{ \\\n((?:.*\\\n)*?)\}\)", text, re.M):
        kinds = dict(re.findall(r"(?m)^\s*(\w+(?: \*)?) __s(\d+) = __p\d+;", m[3]))
        kinds = {int(n): t for t, n in re.findall(r"(\w+(?: \*)?) __s(\d+) = __p\d+;", m[3])}
        ret = re.search(r"^\s*(\w+) __ret;", m[3], re.M)
        args = []
        for n in range(len(m[2].split(","))):
            pointer = re.search(rf"_(lane|dup|x\d|v)\w*\(.*?\b__p{n}\b", m[3]) and re.match(r"v(ld|st|rld|cop)", m[1]) and n == 0
            args.append(kinds.get(n) or ("void *" if pointer else None))
        out.setdefault(m[1], {"ret": ret[1] if ret else "void", "args": args, "needs": "neon"})
    return out, "#include <arm_neon.h>\n"


def acle():
    out = {}
    text = (include() / "arm_acle.h").read_text()
    for m in re.finditer(r'^static __inline__ ([\w ]+?) __attribute__\(\(([^\n]*)\)\)\s*\n(\w+)\(([^)]*)\)\s*\{', text, re.M):
        needs = re.search(r'target\("([^"]*)"\)', m[2])
        args = [re.sub(r"\s*\b__\w+$", "", a.strip()) for a in m[4].split(",") if a.strip() and a.strip() != "void"]
        out.setdefault(m[3], {"ret": m[1], "args": args, "needs": needs[1] if needs else ""})
    return out, "#include <arm_acle.h>\n#include <arm_neon.h>\n"


def sve():
    out = {}
    text = (include() / "arm_sve.h").read_text()
    for m in re.finditer(r"^__ai __attribute__\(\(__clang_arm_builtin_alias\(\w+\)\)\)\n([\w ]+?\*?) ?(sv\w+)\(([^)]*)\);", text, re.M):
        out.setdefault(m[2], {"ret": m[1].strip(), "args": [a.strip() for a in m[3].split(",") if a.strip() not in ("", "void")], "needs": "sve"})
    return out, "#include <arm_sve.h>\n"


def x86():
    out = {}
    top = "#include <immintrin.h>\n#include <x86intrin.h>\n"
    text = sh([BIN / "clang", *TARGET["x86_64"], "-D__MM_MALLOC_H", "-E", "-x", "c", "-"], top).stdout
    header = ""
    for part in re.split(r"(?m)^(# \d+ \"[^\"]*\".*)$", text):
        m = re.match(r'# \d+ "([^"]*)"', part)
        if m:
            header = Path(m[1]).stem
            continue
        flat = re.sub(r"\s+", " ", part)
        for f in re.finditer(r"(?:static |extern )?(?:__inline__|__inline|inline) (.{0,400}?)\b(_\w+)\(([^(){};]*)\) \{", flat):
            before, name, args = f.groups()
            needs = re.search(r'__target__\("([^"]*)"\)', before)
            ret = re.sub(r"\b(constexpr|static|__inline__|extern)\b", "", re.sub(r"__attribute__ ?\(\((?:[^()]|\([^()]*(?:\([^()]*\))?[^()]*\))*\)\)", "", before)).strip()
            if not re.fullmatch(r"[\w ]+\*?", ret or "-"):
                continue
            kinds = [re.sub(r"\s*\b_*\w+$", "", a.strip()) if not a.strip().endswith("*") else a.strip() for a in args.split(",") if a.strip() not in ("", "void")]
            out.setdefault(name, {"ret": ret, "args": kinds, "needs": needs[1] if needs else "", "header": header})
    for file in sorted(include().glob("*intrin.h")):
        if re.match(r"(gpu|amdgpu|nvptx|spirv|s390|vec|vel|l[as]sx|larch|htm|velintrin)", file.name) or file.name in ("intrin.h",):
            continue
        said = file.read_text()
        needs = re.search(r'__target__\(\s*"([^"]*)"', said)
        for m in re.finditer(r"^#define (_mm\w+|_\w+)\(([^)]*)\)((?:.*\\\n)*.*)$", said, re.M):
            name, params, body = m.groups()
            if name.startswith("__") or not params.strip():
                continue
            args = []
            for p in (x.strip() for x in params.split(",")):
                cast = re.search(rf"\(((?:const )?(?:unsigned )?[\w ]+?(?: ?(?:const )?\*)?)\) ?\({re.escape(p)}\)", body)
                kind = cast[1].strip() if cast else None
                if kind and re.fullmatch(r"(const )?(unsigned )?(int|char|unsigned)", kind):
                    kind = None if not re.search(r"mask|^[UWK]$|^__[UWK]$", p, re.I) or p.lower() in ("imm", "mask") and "__mmask" not in body else kind
                args.append(kind)
            ret = re.search(r"^[\s\\(]*\(((?:unsigned )?[\w ]+)\)", body)
            out.setdefault(name, {"ret": ret[1] if ret and ret[1] != "void" else "void", "args": args, "needs": needs[1] if needs else "", "header": file.stem})
    return out, top


# ---------------------------------------------------------------- compile, repair, read back

def line(n, name, p):
    args, call = [], []
    for i, a in enumerate(p["args"]):
        if a is None:
            call.append(str(p["imm"].get(i, 1)))
        else:
            args.append(f"{a} a{i}")
            call.append(f"a{i}")
    body = f"{name}({', '.join(call)})"
    needs = ",".join(sorted(p["set"]))
    attr = f'__attribute__((target("{needs}"))) ' if needs else ""
    return f"{attr}{p['ret']} t{n}({', '.join(args) or 'void'}) {{ {'return ' if p['ret'] != 'void' else ''}{body}; }}"


def names(asm, arch):
    """{label: [(form, text), ...]} for compiler output, with llvm-mc naming each line's form."""
    got = sh([BIN / "llvm-mc", *MC[arch], "-show-inst"], ("" if arch == "arm64" else ".intel_syntax noprefix\n") + asm)
    out, now, last = {}, None, ""
    for s in got.stdout.splitlines():
        m = re.match(r"^([A-Za-z_]\w*):", s)
        if m:
            now = out.setdefault(m[1], [])
            continue
        m = re.search(r"<MCInst #\d+ (\w+)", s)
        text = re.split(r"\s*(?://|;|#+)\s*<MCInst|\s+//|\s+##? ", s)[0].strip()
        if m and now is not None:
            now.append((m[1], (text or last).replace("\t", " ")))
        elif text and not text.startswith((".", "<", "//", "#")):
            last = text
    return out


def useful(rows):
    """Without returns, plain register copies and frame work."""
    rows = [(op, t) for op, t in rows if not re.match(r"KMOV\wkr$", op) or len(rows) < 3]          # the mask, put where masks go
    return [(op, t) for op, t in rows if not re.match(r"(ret[qw]?|endbr64|vzeroupper|nop|hint)\b", t) and not re.match(r"(mov (v\d+\.16b, v|[xwz]\d+(\.\w)?, [xwz]\d|p\d+\.b, p)|v?mov(ap[sd]|dqa\d*|q) [xyz]mm\d+, [xyz]mm\d+$|mov (\w+), (?!.*\[)[a-z]\w+$|fmov (\w)\d+, \4\d+$)", t)]


def features(said):
    """The extensions one compiler message asks for: a,b means both, a|b either, and the first is taken."""
    parts = re.findall(r"[\w.+-]+|[(),|]", said)

    def either():
        got = both()
        while parts and parts[0] == "|":
            parts.pop(0)
            both()
        return got

    def both():
        got = one()
        while parts and parts[0] == ",":
            parts.pop(0)
            got |= one()
        return got

    def one():
        if not parts:
            return set()
        x = parts.pop(0)
        if x != "(":
            return {x}
        got = either()
        if parts:
            parts.pop(0)
        return got
    return either()


def compile_all(protos, top, arch, parts=4):
    """compile_part() on several parts at once: clang names one missing extension a run, so small parts settle sooner."""
    out = {}
    wide = lambda p: next((w for w in ("512", "256") if w in " ".join([p["ret"], *(a or "" for a in p["args"])])), "") if arch == "x86_64" else ""  # noqa: E731
    lots = []           # wide vectors arrive in registers only if the whole file may use them, so each width is a file of its own
    for w in ("", "256", "512"):
        mine = [k for k in protos if wide(protos[k]) == w]
        lots += [(w, mine[i::parts * 2 if not w else parts]) for i in range(parts * 2 if not w else parts)]
    free = {"functions": {}, "declares": set()}
    with concurrent.futures.ThreadPoolExecutor(parts) as pool:
        for got, more in pool.map(lambda lot: compile_part({k: protos[k] for k in lot[1]}, top, arch, lot[0]), [x for x in lots if x[1]]):
            out |= got
            free["functions"] |= more["functions"]
            free["declares"] |= more["declares"]
    return out, free


def compile_part(protos, top, arch, wide="", rounds=40):
    sve = "arm_sve.h" in top
    """{intrinsic: rows}, plus LLVM's neutral form of each. What the compiler refuses is changed as its message says, or dropped."""
    items = [(k, {**p, "set": {x for x in p["needs"].split(",") if x}, "imm": {}}) for k, p in protos.items()]
    flags = [*TARGET[arch], "-O2", "-w", "-ferror-limit=0", "-fno-asynchronous-unwind-tables", "-fno-stack-protector", "-D__MM_MALLOC_H", *(["-masm=intel"] if arch == "x86_64" else [])]
    if sve:
        flags[1] = "-march=armv9.4-a+sve2p1+sve2p2+sve-aes+sve-sha3+sve-sm4+sve-bitperm+sve-b16b16+sve-aes2+f32mm+f64mm+bf16+i8mm+fp8+fp8dot2+fp8dot4+fp8fma+lut+faminmax"
    if arch == "x86_64":
        flags[1] = "-march=x86-64"                  # each function then asks for just what its header says
        flags += {"256": ["-mavx"], "512": ["-mavx512f"]}.get(wide, [])
    with tempfile.TemporaryDirectory(prefix="isa-learn-") as tmp:
        c = Path(tmp, "t.c")
        lead = top.count("\n")
        for turn in range(rounds):
            c.write_text(top + "\n".join(line(n, k, p) for n, (k, p) in enumerate(items)) + "\n")
            r = sh([BIN / "clang", *flags, "-S", c, "-o", f"{tmp}/t.s"])
            if not r.returncode:
                break
            bad, fixed = set(), set()
            for m in re.finditer(r"^\S*?t\.c:(\d+):(\d+): error: (.*)$", r.stderr, re.M):
                at, col, why = int(m[1]) - lead - 1, int(m[2]), m[3]
                if not 0 <= at < len(items) or at in fixed:
                    continue
                name, p = items[at]
                need = re.search(r"(?:needs|requires) target features? '?([^'\s]+)", why)
                span = re.search(r"argument value (-?\d+) is outside the valid range \[(-?\d+), (-?\d+)\]", why)
                many = re.search(r"must be a (?:multiple|contiguous|power)", why)
                if need:
                    more = features(need[1].rstrip(",")) - p["set"]
                    if more:
                        p["set"] |= more
                        fixed.add(at)
                        continue
                if span or many or "constant" in why:
                    text = line(at, name, p)
                    start = text.index(name + "(", text.index("{")) + len(name) + 1
                    spot = text[start:col - 1].count(",") if col > start else 0
                    p["imm"][spot] = int(span[2]) if span else {1: 0, 0: 8, 8: 16}.get(p["imm"].get(spot, 1), 90)
                    if p["args"][spot:spot + 1] and p["args"][spot] is not None:
                        p["args"] = [*p["args"][:spot], None, *p["args"][spot + 1:]]
                    p["tries"] = p.get("tries", 0) + 1
                    if p["tries"] < 5:
                        fixed.add(at)
                        continue
                bad.add(at)
            items = [x for n, x in enumerate(items) if n not in (bad | fixed if turn == rounds - 2 else bad - fixed)]
            crash = re.search(r"on function '@t(\d+)'", r.stderr)
            if crash:                               # clang itself fell over on this one
                bad.add(int(crash[1]))
                items = [x for n, x in enumerate(items) if n != int(crash[1])]
            if not bad and not fixed:
                raise SystemExit(f"{arch}: the intrinsics don't compile:\n{r.stderr[:1500]}")
        else:
            raise SystemExit(f"{arch}: some intrinsics still don't compile after {rounds} rounds:\n{r.stderr[:1500]}")
        got = names(Path(tmp, "t.s").read_text(), arch)
        ir = sh([BIN / "clang", *flags, "-S", "-emit-llvm", c, "-o", "-"]).stdout
    out = {}
    for n, (k, p) in enumerate(items):
        rows = useful(got.get(f"t{n}", []))
        if rows:
            shown = [a or f"const int = {p['imm'].get(i, 1)}" for i, a in enumerate(p["args"])]
            out[k] = {"rows": rows, "proto": f"{p['ret']} {k}({', '.join(a or 'int constant' for a in p['args'])})", "needs": sorted(p["set"]), "header": p.get("header"), "shown": shown}
    return out, neutral(ir, [k for k, _ in items], arch)


def neutral(ir, order, arch):
    """The functions whose optimized LLVM code names no architecture, ready for the other one's compiler."""
    keep = {}
    for m in re.finditer(r"^define [^@]*@t(\d+)\((?:.*?)\{\n.*?^\}", ir, re.M | re.S):
        body = m[0]
        if re.search(r"@llvm\.(aarch64|x86|arm)|x86_|asm |vscale|<\d+ x i1>|splat \(ptr|amx|bfloat", body):
            continue
        keep[order[int(m[1])]] = re.sub(r"\) (?:[\w() ]*)#\d+ \{", ") {", re.sub(r" (?:#\d+|!\w+ !\d+)|, !\w+ !\d+|dso_local |local_unnamed_addr ", " ", body)).replace("{", "{", 1)
    declares = {re.sub(r" #\d+", "", d) for d in re.findall(r"^declare [^\n]*", ir, re.M) if not re.search(r"llvm\.(aarch64|x86)", d)}
    return {"functions": keep, "declares": declares}


def across(neutral, to):
    """{intrinsic: rows on the other architecture} by handing LLVM's code to its compiler. Functions it can't take are left out."""
    keys, out = list(neutral["functions"]), {}

    def some(part):
        text = "\n".join(sorted(neutral["declares"])) + "\n" + "\n".join(re.sub(r"@t\d+\(", f"@t{n}(", neutral["functions"][k], count=1) for n, k in part)
        r = sh([BIN / "llc", *LLC[to], "-O2", "-", "-o", "-"], text)
        if r.returncode:
            if len(part) == 1:
                return {}
            return some(part[:len(part) // 2]) | some(part[len(part) // 2:])
        got = names(r.stdout, to)
        return {k: useful(got.get(f"t{n}", [])) for n, k in part}
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        for got in pool.map(some, [list(enumerate(keys))[i:i + 400] for i in range(0, len(keys), 400)]):
            out |= got
    return {k: v for k, v in out.items() if v}


# ---------------------------------------------------------------- plain C

INT = {"int8_t": 1, "uint8_t": 1, "int16_t": 2, "uint16_t": 2, "int32_t": 4, "uint32_t": 4, "int64_t": 8, "uint64_t": 8}
WIDER = {"int8_t": "int16_t", "uint8_t": "uint16_t", "int16_t": "int32_t", "uint16_t": "uint32_t", "int32_t": "int64_t", "uint32_t": "uint64_t"}


def snippets():
    """[(what a person would write, the C of a function that does just that)]"""
    out = []

    def one(ret, args, body, say=None):
        out.append((say or body.removeprefix("return ").rstrip(";"), f"{ret} F({args}) {{ {body} }}"))

    def each(n, kinds, body, say=None):       # exactly one vector's worth, so that no loop is left
        args = ", ".join(f"{t} *restrict {v}" if v == "r" else f"const {t} *restrict {v}" for v, t in kinds.items())
        note = ", ".join(f"{t} {v}[]" for v, t in kinds.items())
        out.append((f"for (int i = 0; i < {n}; i++) {say or body}   // {note}", f"void F({args}) {{ for (int i = 0; i < {n}; i++) {body} }}"))
    for t in ("int32_t", "uint32_t", "int64_t", "uint64_t"):
        bits, u = INT[t] * 8, t.startswith("u")
        two = f"{t} a, {t} b"
        for op in "+-*/%&|^":
            one(t, two, f"return a {op} b;", f"a {op} b   // {t}")
        for body in ("a + b * c", "a - b * c", "a & ~b", "a | ~b", "a ^ ~b", "a + (b << 3)", "a < b ? c : a", "a == b ? c : a", "a == 0 ? b : c", "a < b ? b : a", "a < b ? a : b"):
            one(t, f"{two}, {t} c", f"return {body};", f"{body}   // {t}")
        for body in ("-a", "~a", "a << b", "a >> b", "a << 5", "a >> 5", "a + 1", "a - 1", "a * 5", "a * 8", "a & 255", "(a >> 7) & 31", "a == b", "a < b", "a != 0", "(a & b) == 0", "a / 8"):
            one(t, two, f"return {body};", f"{body}   // {t}")
        one(t, f"const {t} *p, size_t i", "return p[i];", f"p[i]   // {t} *p")
        one(t, f"const {t} *p", "return p[3];", f"p[3]   // {t} *p")
        one("void", f"{t} *p, size_t i, {t} a", "p[i] = a;", f"p[i] = a   // {t} *p")
        one("void", f"{t} *p, {t} a", "*p += a;", f"*p += a   // {t} *p")
        if u:
            l = "ll" if bits == 64 else ""
            one(t, two, f"return a << (b & {bits - 1}) | a >> (-b & {bits - 1});", f"rotate left: a << b | a >> ({bits} - b)   // {t}")
            one(t, two, f"return a << 7 | a >> {bits - 7};", f"a << 7 | a >> {bits - 7}   // {t}")
            for f, what in (("clz", "leading zeros"), ("ctz", "trailing zeros"), ("popcount", "bits set")):
                one("int", two, f"return __builtin_{f}{l}(a);", f"__builtin_{f}{l}(a)   // {what}, {t}")
            one(t, two, f"return __builtin_bswap{bits}(a);", f"__builtin_bswap{bits}(a)   // reverse the bytes")
            one(t, two, f"return __builtin_bitreverse{bits}(a);", f"__builtin_bitreverse{bits}(a)")
            one(t, f"{two}, {t} *hi", f"unsigned c; {t} x; c = __builtin_add_overflow(a, b, &x); *hi = c; return x;", f"__builtin_add_overflow(a, b, &x)   // {t}")
        else:
            one(t, two, f"return a < 0 ? -a : a;", f"a < 0 ? -a : a   // {t}")
    one("uint64_t", "uint64_t a, uint64_t b", "return (unsigned __int128)a * b >> 64;", "(unsigned __int128)a * b >> 64")
    one("int64_t", "int64_t a, int64_t b", "return (__int128)a * b >> 64;", "(__int128)a * b >> 64")
    one("unsigned __int128", "unsigned __int128 a, unsigned __int128 b", "return a + b;", "a + b   // unsigned __int128")
    one("unsigned __int128", "unsigned __int128 a, unsigned __int128 b", "return a - b;", "a - b   // unsigned __int128")
    one("int64_t", "int32_t a, int32_t b", "return (int64_t)a * b;", "(int64_t)a * b   // int32_t")
    one("uint64_t", "uint32_t a, uint32_t b", "return (uint64_t)a * b;", "(uint64_t)a * b   // uint32_t")
    one("int64_t", "int64_t s, int32_t a, int32_t b", "return s + (int64_t)a * b;", "s + (int64_t)a * b   // int32_t")
    for a, b in (("int8_t", "int32_t"), ("uint8_t", "uint32_t"), ("int16_t", "int32_t"), ("uint16_t", "uint32_t"), ("int32_t", "int64_t"), ("uint32_t", "uint64_t")):
        one(b, f"{a} a", "return a;", f"({b})a   // {a}")
        one(b, f"const {a} *p", "return *p;", f"({b})*p   // {a}")
    for t in ("float", "double"):
        f, i, u = ("f", "int32_t", "uint32_t") if t == "float" else ("", "int64_t", "uint64_t")
        for body in ("a + b", "a - b", "a * b", "a / b", "-a", "a < b ? a : b", "a < b ? c : a", f"__builtin_fma{f}(a, b, c)", f"__builtin_fma{f}(-a, b, c)", f"__builtin_fma{f}(a, b, -c)", "a + b * c",
                     f"__builtin_sqrt{f}(a)", f"__builtin_fabs{f}(a)", f"__builtin_fabs{f}(a - b)", f"__builtin_floor{f}(a)", f"__builtin_ceil{f}(a)", f"__builtin_trunc{f}(a)", f"__builtin_rint{f}(a)", f"__builtin_round{f}(a)",
                     f"__builtin_fmax{f}(a, b)", f"__builtin_fmin{f}(a, b)", f"__builtin_copysign{f}(a, b)"):
            one(t, f"{t} a, {t} b, {t} c", f"return {body};", f"{body}   // {t}")
        one("int", f"{t} a, {t} b", "return a < b;", f"a < b   // {t}")
        for k in (i, u):
            one(k, f"{t} a", f"return ({k})a;", f"({k})a   // {t}")
            one(t, f"{k} a", f"return ({t})a;", f"({t})a   // {k}")
        one(i, f"{t} a", f"{i} r; __builtin_memcpy(&r, &a, sizeof r); return r;", f"memcpy(&i, &a, sizeof i)   // the bits of a {t}")
        one(t, f"{i} a", f"{t} r; __builtin_memcpy(&r, &a, sizeof r); return r;", f"memcpy(&a, &i, sizeof a)   // bits into a {t}")
        one(t, f"const {t} *p, size_t i", "return p[i];", f"p[i]   // {t} *p")
        n = 16 // (4 if t == "float" else 8)
        for w in (n, 2 * n):
            for body in ("r[i] = a[i] + b[i];", "r[i] = a[i] - b[i];", "r[i] = a[i] * b[i];", "r[i] = a[i] / b[i];", "r[i] += a[i] * b[i];", "r[i] -= a[i] * b[i];", "r[i] = -a[i];", f"r[i] = __builtin_sqrt{f}(a[i]);",
                         f"r[i] = __builtin_fabs{f}(a[i]);", f"r[i] = __builtin_fabs{f}(a[i] - b[i]);", f"r[i] = __builtin_floor{f}(a[i]);", f"r[i] = __builtin_rint{f}(a[i]);", "r[i] = a[i] < b[i] ? a[i] : b[i];", f"r[i] = __builtin_fmax{f}(a[i], b[i]);"):
                each(w, {"r": t, "a": t, "b": t}, body)
            each(w, {"r": t, "a": i}, f"r[i] = ({t})a[i];")
            each(w, {"r": i, "a": t}, f"r[i] = ({i})a[i];")
            each(w, {"r": i, "a": t, "b": t}, "r[i] = a[i] < b[i] ? -1 : 0;")
        out.append((f"for (int i = 0; i < {n}; i++) r[i] += a[i] * k;   // {t}", f"void F({t} *restrict r, const {t} *restrict a, {t} k) {{ for (int i = 0; i < {n}; i++) r[i] += a[i] * k; }}"))
        out.append((f"for (int i = 0; i < {n}; i++) r[i] = k;   // {t}", f"void F({t} *restrict r, {t} k) {{ for (int i = 0; i < {n}; i++) r[i] = k; }}"))
    one("double", "float a", "return a;", "(double)a   // float")
    one("float", "double a", "return a;", "(float)a   // double")
    each(4, {"r": "float", "a": "_Float16"}, "r[i] = a[i];")
    each(4, {"r": "_Float16", "a": "float"}, "r[i] = a[i];")
    for t, size in INT.items():
        n, u = 16 // size, t.startswith("u")
        s = "u" if u else ""
        for w in (n, 2 * n):
            k = {"r": t, "a": t, "b": t}
            for body in ("a[i] + b[i]", "a[i] - b[i]", "a[i] * b[i]", "a[i] & b[i]", "a[i] | b[i]", "a[i] ^ b[i]", "a[i] & ~b[i]", "~a[i]", "-a[i]", "a[i] << 3", "a[i] >> 3", "a[i] >> (b[i] & 7)", "a[i] << (b[i] & 7)",
                         "a[i] < b[i] ? a[i] : b[i]", "a[i] > b[i] ? a[i] : b[i]", "a[i] == b[i] ? -1 : 0", "a[i] > b[i] ? -1 : 0", "a[i] > b[i] ? a[i] - b[i] : b[i] - a[i]", "__builtin_elementwise_add_sat(a[i], b[i])", "__builtin_elementwise_sub_sat(a[i], b[i])"):
                each(w, k, f"r[i] = {body};")
            each(w, k, "r[i] += a[i] * b[i];")
            if not u:
                each(w, {"r": t, "a": t}, "r[i] = a[i] < 0 ? -a[i] : a[i];")
            if size < 8:
                each(w // 2, {"r": WIDER[t], "a": t}, "r[i] = a[i];")
                each(w // 2, {"r": WIDER[t], "a": t, "b": t}, f"r[i] = ({WIDER[t]})a[i] * b[i];")
                each(w // 2, {"r": WIDER[t], "a": t, "b": t}, f"r[i] += ({WIDER[t]})a[i] * b[i];")
                each(w // 2, {"r": t, "a": WIDER[t]}, "r[i] = a[i];")
                each(w // 2, {"r": t, "a": WIDER[t]}, "r[i] = a[i] >> 4;")
            if u and size < 4:
                each(w, k, "r[i] = (a[i] + b[i] + 1) >> 1;")
            if u:
                each(w, {"r": t, "a": t}, f"r[i] = __builtin_popcountg(a[i]);")
            each(w, {"r": t, "a": t}, f"r[i] = a[{w - 1} - i];")
        out.append((f"for (int i = 0; i < {n}; i++) s += a[i];   // {t}", f"{t} F(const {t} *a) {{ {t} s = 0; for (int i = 0; i < {n}; i++) s += a[i]; return s; }}"))
        out.append((f"for (int i = 0; i < {n}; i++) s = max(s, a[i]);   // {t}", f"{t} F(const {t} *a) {{ {t} s = a[0]; for (int i = 1; i < {n}; i++) s = s < a[i] ? a[i] : s; return s; }}"))
    for a, b in (("int8_t", "int8_t"), ("uint8_t", "uint8_t"), ("uint8_t", "int8_t"), ("int16_t", "int16_t")):
        n = 16 // INT[a]
        out.append((f"for (int i = 0; i < {n}; i++) s += a[i] * b[i];   // {a} a[], {b} b[], int s", f"int F(int s, const {a} *restrict a, const {b} *restrict b) {{ for (int i = 0; i < {n}; i++) s += a[i] * b[i]; return s; }}"))
    for t in ("int32_t", "int64_t"):
        one(t, f"_Atomic {t} *p, {t} a", "return __c11_atomic_fetch_add(p, a, 0);", f"atomic_fetch_add_explicit(p, a, memory_order_relaxed)   // {t}")
        one(t, f"_Atomic {t} *p, {t} a", "return __c11_atomic_fetch_add(p, a, 5);", f"atomic_fetch_add(p, a)   // {t}")
        one(t, f"_Atomic {t} *p, {t} a", "return __c11_atomic_exchange(p, a, 5);", f"atomic_exchange(p, a)   // {t}")
        one("int", f"_Atomic {t} *p, {t} *e, {t} a", "return __c11_atomic_compare_exchange_strong(p, e, a, 5, 5);", f"atomic_compare_exchange_strong(p, &e, a)   // {t}")
        one(t, f"_Atomic {t} *p", "return __c11_atomic_load(p, 2);", f"atomic_load_explicit(p, memory_order_acquire)   // {t}")
        one("void", f"_Atomic {t} *p, {t} a", "__c11_atomic_store(p, a, 3);", f"atomic_store_explicit(p, a, memory_order_release)   // {t}")
    one("void", "void", "__c11_atomic_thread_fence(5);", "atomic_thread_fence(memory_order_seq_cst)")
    one("void", "const void *p", "__builtin_prefetch(p);", "__builtin_prefetch(p)")
    one("int", "int a, int (*f)(int)", "return f(a) + 1;", "f(a) + 1   // f is a function pointer")
    one("int", "int a, int b", "int g(int); if (a < b) g(a); return b;", "if (a < b) g(a)")
    return out


def plain():
    """{arch: [(what was written, rows)]} for every snippet."""
    all_, out = snippets(), {}
    top = "#include <stdint.h>\n#include <stddef.h>\n"
    text = top + "\n".join(re.sub(r"\bF\(", f"s{i}(", code, count=1) for i, (_, code) in enumerate(all_)) + "\n"
    for arch in TARGET:
        flags = [*TARGET[arch], "-O3", "-w", "-ffp-contract=fast", "-fno-math-errno", "-fno-asynchronous-unwind-tables", "-ffreestanding", *(["-masm=intel"] if arch == "x86_64" else [])]
        r = sh([BIN / "clang", *flags, "-S", "-x", "c", "-", "-o", "-"], text)
        if r.returncode:
            raise SystemExit("The C snippets don't compile:\n" + r.stderr[:2000])
        got = names(r.stdout, arch)
        out[arch] = [(say, useful(got.get(f"s{i}", []))) for i, (say, _) in enumerate(all_)]
    return out


if __name__ == "__main__":
    import sys
    import time
    for name, fn, arch in (("neon", neon, "arm64"), ("acle", acle, "arm64"), ("sve", sve, "arm64"), ("x86", x86, "x86_64")):
        if len(sys.argv) > 1 and name not in sys.argv[1:]:
            continue
        t = time.time()
        protos, top = fn()
        got, free = compile_all(protos, top, arch)
        other = across(free, "x86_64" if arch == "arm64" else "arm64")
        one = sum(len(v["rows"]) == 1 for v in got.values())
        print(name, "declared", len(protos), "compiled", len(got), "one instruction", one, "neutral", len(free["functions"]), "across", len(other), "one there", sum(len(v) == 1 for v in other.values()), round(time.time() - t, 1), "s")
        for k in list(got)[::max(1, len(got) // 6)]:
            print("  ", got[k]["proto"], got[k]["rows"][:3], "=>", other.get(k, [])[:3])
