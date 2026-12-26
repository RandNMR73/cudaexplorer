"""Which data is slow: runs a program with every load and store recorded, gives each address the name of its array, struct and field, and plays them through this
chip's caches. Then it lays the data out in other ways, plays the same accesses again, and says which would help and which wouldn't.

    use(PATHS, args=[...]) -> dict

What the program touched is measured (`recorded`: an extra build of it, same source and flags). What the caches would do, and every "what if", is modelled.
"""
from __future__ import annotations

import collections
import functools
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import layout_dwarf as dwarf
import layout_shapes as shapes
from layout_shapes import C, CPP, RUST, SOURCES, SWIFT, Refused, sh, up

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STORE = Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer"))
TEXT = 0x100000000                          # where a Mac program's code begins before it is moved
WIDE = "-enable-interleaved-mem-accesses=false"      # a load of several fields at once is wider than 16 bytes, and the compiler's hooks leave those out without a word
HOOKS = ["-fsanitize=thread", "-mllvm", "-tsan-instrument-read-before-write=1", "-mllvm", WIDE, "-fsanitize-coverage=func,trace-loads,trace-stores", "-fno-omit-frame-pointer"]      # why both: watch.c
COVER = ["-sanitizer-coverage-trace-loads", "-sanitizer-coverage-trace-stores"]
SECONDS = 60
PADDING, HEADER, POINTER, MOST = 63, 255, 254, 62
KEYS = ("n", "writes", "bytes", "l1", "l2", "follow1", "follow2", "tlb", "walk", "unsure", "taken", "apart", "atomics")
LIBRARY = re.compile(r"^(std|core|alloc|__gnu_cxx|Swift|hashbrown)(::|$)|^(operator new|operator delete)|^__")


# ---------------------------------------------------------------- the chip

@functools.lru_cache(1)
def chip():
    """The first way into this chip's memory: {sets, ways, l2, tlb1, tlb2, costs}. From cache/chips, whose file says where each number is from."""
    name = subprocess.run(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
    f = ROOT / "cache/chips" / (name.lower().replace(" ", "_") + ".json")
    own = f.exists()
    got = json.loads((f if own else ROOT / "cache/chips/apple_m3.json").read_text())
    at = next(iter(got["start"].values()))
    m = {x["id"]: x for x in got["memory"]}
    v = lambda x, k, d=None: (x.get(k) or {}).get("value") if (x.get(k) or {}).get("value") is not None else d  # noqa: E731
    l1, l2 = m[at], m[m[at]["next"]]
    tlb = next((x for x in got["memory"] if x["kind"] == "tlb" and x.get("for") == at), {})
    tlb2 = m.get(tlb.get("next"), {})
    main = next((x for x in got["memory"] if x["kind"] == "main"), {})
    return {"name": name or got["name"], "own": own, "model": got["name"], "sets": int(v(l1, "sets")), "ways": int(v(l1, "ways")), "line": int(v(l1, "line")), "l1": int(v(l1, "size")), "l2": int(v(l2, "size")),
            "tlb1": int(v(tlb, "size", 160)), "tlb2": int(v(tlb2, "size", 3136)), "costs": {"l2": v(l2, "latency", 17.5), "memory": v(main, "latency", 364), "l2_follow": v(l2, "line") / v(l2, "bandwidth", 29.1),
            "memory_follow": 25.6, "tlb": v(tlb, "latency", 6.0), "taken": 55.0}}


COSTS = ("What the waiting is counted with, in cycles: a line from the second cache {l2:g}, from memory {memory:g}, when nothing could fetch it ahead of time; {l2_follow:.1f} and {memory_follow:g} when it follows "
         "a step the chip fetches ahead; {tlb:g} for a page the first TLB lacks; {taken:g} for a line another core took. The first two and the fifth are measured on an M3 (cache/chips), the third from its measured "
         "bandwidth, the fourth from 32 MB read in order (docs/CACHES.md), the last is half of a measured round trip.")


def waiting(t):
    """Modelled cycles, one wait after another. In a real core they overlap, so this is a weight to rank by, not a time."""
    c = chip()["costs"]
    near, far = t["l1"] - t["l2"] - t["taken"], t["l2"]
    f1 = min(max(0, t["follow1"] - t["follow2"]), max(0, near))
    return max(0, near - f1) * c["l2"] + f1 * c["l2_follow"] + (far - t["follow2"]) * c["memory"] + t["follow2"] * c["memory_follow"] + t["tlb"] * c["tlb"] + t["taken"] * c["taken"]


# ---------------------------------------------------------------- build and run

def tools():
    """The recorder and the player, built once for each version of their source."""
    key = hashlib.sha256(b"".join((HERE / f).read_bytes() for f in ("watch.c", "replay.c", "loop.h", "trace.h", "cycles.c"))).hexdigest()[:16]
    out = STORE / "layout" / key
    if not (out / "replay").exists():
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            for cmd, name in ((["-dynamiclib", "-fno-omit-frame-pointer", HERE / "watch.c", "-install_name", "@rpath/watch.dylib"], "watch.dylib"),
                              (["-dynamiclib", "-fno-omit-frame-pointer", "-DCOVERAGE", HERE / "watch.c", "-install_name", "@rpath/watch_all.dylib"], "watch_all.dylib"),
                              (["-dynamiclib", HERE / "cycles.c", "-install_name", "@rpath/cycles.dylib"], "cycles.dylib"), ([HERE / "replay.c"], "replay")):
                r = sh(["clang", "-O2", "-w", *cmd, "-o", f"{tmp}/{name}"])
                if r.returncode:
                    raise Refused("The recorder didn't build: " + (r.stderr.strip().splitlines() or ["?"])[0])
                os.replace(f"{tmp}/{name}", out / name)
    return out


def build(paths, flags, out, watched, lib):
    """The program, with the recorder or plain. Both get the same flags."""
    ext = {Path(p).suffix for p in paths}
    link = [str(lib / (("watch.dylib" if ext <= {*C, *CPP} else "watch_all.dylib") if watched else "cycles.dylib")), f"-Wl,-rpath,{lib}"]
    flags = list(flags)
    run = lambda cmd, name: _built(sh([str(x) for x in cmd], Path(paths[0]).parent), name)  # noqa: E731
    if ext <= {*C, *CPP}:
        level = [] if any(f.startswith("-O") for f in flags) else ["-O2"]
        objects, plus = [], bool(ext & {*CPP})
        compile_, linkf = [f for f in flags if not f.startswith(("-l", "-L", "-framework"))], [f for f in flags if f.startswith(("-l", "-L"))]
        for i, p in enumerate(paths):
            o = f"{out}.{i}.o"
            std = ["-std=c++20"] if Path(p).suffix in CPP and not any(f.startswith("-std") for f in flags) else []
            run(["clang++" if Path(p).suffix in CPP else "clang", "-g", *level, *std, "-w", "-fno-omit-frame-pointer", *(HOOKS if watched else []), *compile_, "-c", p, "-o", o], Path(p).name)
            objects.append(o)
        run(["clang++" if plus else "clang", *objects, *link, *linkf, "-o", out], Path(paths[0]).name)
    elif ext <= {*RUST}:
        env = dict(os.environ, RUSTC_BOOTSTRAP="1")
        cmd = ["rustc", "-O", "-g", "--edition", "2021", "-Awarnings", "-Csplit-debuginfo=packed", "-Cforce-frame-pointers=yes", *(["-Zsanitizer=thread", "-Zexternal-clangrt", "-Cunsafe-allow-abi-mismatch=sanitizer", f"-Cllvm-args={WIDE}", "-Cpasses=sancov-module", "-Cllvm-args=-sanitizer-coverage-level=1", *[f"-Cllvm-args={x}" for x in COVER]] if watched else []),
               *[x for a in link for x in ("-C", f"link-arg={a}")], *flags, "-o", out, paths[0]]
        _built(sh(cmd, Path(paths[0]).parent, env=env), Path(paths[0]).name)
    elif ext <= {*SWIFT}:
        run(["swiftc", "-O", "-g", "-gdwarf-types", "-suppress-warnings", *(["-sanitize=thread", "-sanitize-coverage=func", *[y for x in (WIDE, *COVER) for y in ("-Xllvm", x)]] if watched else []), "-wmo", "-module-name", "program", *flags, "-c", *paths, "-o", f"{out}.o"], Path(paths[0]).name)
        run(["swiftc", f"{out}.o", link[0], "-Xlinker", "-rpath", "-Xlinker", str(lib), "-o", out], Path(paths[0]).name)
    else:
        raise Refused("Give C and C++ files, or a Rust file, or Swift files, not a mix.")
    if watched and not ext <= {*RUST}:                      # rustc has done it: it takes its object files away
        r = sh(["dsymutil", out])
        if r.returncode:
            raise Refused("dsymutil couldn't collect the debug information: " + r.stderr.strip()[:200])
    return out


def _built(r, name):
    if r.returncode:
        said = next((x for x in r.stderr.splitlines() if "error" in x or "Undefined" in x), r.stderr.strip()[:300] or "no reason given")
        if "_main" in r.stderr and "Undefined" in r.stderr:
            said = "it has no main. This view runs a whole program: give a file with a main that calls the function."
        raise Refused(f"{name} doesn't build: {said.strip()}")


def fence(paths, args, tmp, more=()):
    """No network, nothing written outside a temporary folder; of the person's own files only the program's folder and what its arguments name can be read."""
    may = {str(Path(p).resolve().parent) for p in paths} | {str(Path(a).resolve()) for a in args if Path(a).exists()} | {str(Path(m).resolve()) for m in more}
    quote = lambda p: json.dumps(str(p))  # noqa: E731
    reads = "".join(f"(allow file-read-data (subpath {quote(p)}))" for p in sorted(may))
    # a folder's own entry must be readable for the sandbox to let a path through it
    rule = (f'(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (subpath {quote(Path(tmp).resolve())}))(allow file-write-data (literal "/dev/null"))'
            f'(deny file-read-data (subpath "/Users")){reads}(allow file-read-data (subpath {quote(Path(tmp).resolve())}) (subpath {quote((STORE / "layout").resolve())}))')
    return ["/usr/bin/sandbox-exec", "-p", rule]


def run_it(cmd, cwd, env, seconds):
    t = time.time()
    try:
        r = subprocess.run([str(x) for x in cmd], cwd=cwd, env=dict(os.environ, **env), capture_output=True, stdin=subprocess.DEVNULL, timeout=seconds)
    except subprocess.TimeoutExpired:
        return None, "", "", seconds
    return r.returncode, r.stdout, r.stderr.decode(errors="replace"), time.time() - t


# ---------------------------------------------------------------- naming

def token(texts, place):
    """The name that stands at a place of the source: for p[i].x that is x, for `&p.x` from Rust, where the place is the beginning, also x. Also all names of that expression."""
    file, line, col = place
    text = texts.get(str(file))
    if not text or not line:
        return []
    row = text[line - 1] if line <= len(text) else ""
    m = re.match(r"[&*(\s]*([A-Za-z_][\w]*(?:\s*(?:\.|->|::)\s*\w+|\[[^\]]*\]|\([^()]*\))*)", row[max(0, col - 1):])
    if not m:
        return []
    before = re.search(r"[A-Za-z_]\w*$", row[:max(0, col - 1)])
    whole = (before[0] if before and row[col - 1:col] and re.match(r"\w", row[col - 1]) else "") + m[1]
    return [x for x in re.findall(r"[A-Za-z_]\w*", re.sub(r"\[[^\]]*\]|\([^()]*\)", "", whole))]


def inner(name):
    """What stands in the outermost <…> of a name, up to the first comma."""
    i = name.find("<")
    if i < 0:
        return None
    depth, j = 0, i
    while j < len(name):
        depth += {"<": 1, ">": -1}.get(name[j], 0)
        if not depth or depth == 1 and name[j] == ",":
            break
        j += 1
    return name[i + 1:j].strip()


PLAIN = {"char": 1, "signed char": 1, "unsigned char": 1, "bool": 1, "_Bool": 1, "short": 2, "unsigned short": 2, "int": 4, "unsigned": 4, "unsigned int": 4, "long": 8, "unsigned long": 8, "long long": 8, "size_t": 8,
         "float": 4, "double": 8, "int8_t": 1, "uint8_t": 1, "int16_t": 2, "uint16_t": 2, "int32_t": 4, "uint32_t": 4, "int64_t": 8, "uint64_t": 8, "u8": 1, "i8": 1, "u16": 2, "i16": 2, "u32": 4, "i32": 4, "u64": 8,
         "i64": 8, "f32": 4, "f64": 8, "usize": 8, "isize": 8, "Double": 8, "Float": 4, "Int": 8, "Int32": 4, "UInt8": 1, "ptrdiff_t": 8, "uintptr_t": 8, "std::byte": 1}


class Names:
    """What the debug information and the source say about the program's data."""

    def __init__(self, info, paths):
        self.info = info
        self.whole = shapes.read_texts(paths, info)
        self.texts = {k: v.splitlines() for k, v in self.whole.items()}
        self.ours = set(self.texts)
        chain, whole = info.chain, functools.lru_cache(None)(lambda f: next((o for o in self.ours if f and not f.startswith("/") and o.endswith("/" + f)), f))     # rustc writes some paths short
        info.chain = functools.lru_cache(None)(lambda pc: [(n, (whole(f), line, col)) for n, (f, line, col) in chain(pc)])
        self.structs = {}
        for d in info.every:
            if d.tag in ("structure_type", "class_type") and not d.a.get("declaration") and info.size(d):
                for n in {info.path_of(d), d.name, info.typedefs.get(d.at)} - {None}:
                    self.structs.setdefault(self.plain(n), d)
        self.leaf = {}

    @staticmethod
    def plain(name):
        return re.sub(r"\b(struct|class|const|std::__1::|__1::)\b|\s|__1::", "", name)

    def struct(self, name):
        n = self.plain(name or "")
        return self.structs.get(n) or self.structs.get(n.split("::")[-1]) if n else None

    def leaves(self, die):
        if die.at not in self.leaf:
            self.leaf[die.at] = shapes.leaves(self.info, die)
        return self.leaf[die.at]

    def chain(self, stack):
        """Every function on the way to a place, inlined ones too: [(name, place)]."""
        return [x for pc in stack for x in self.info.chain(TEXT + pc - 4)]

    def mine(self, chain):
        """The first step of a chain in the program's own source that isn't only a wrapper around malloc."""
        own = [(n, p) for n, p in chain if p[0] in self.ours and p[1]]
        for i, (n, p) in enumerate(own):
            if i + 1 < len(own) and re.search(r"(^|_|x|::)(m|c|re|aligned_?)?alloc(ate)?\w*$", n.split("<")[0]):
                continue
            return n, p
        return own[0] if own else (None, (None, None, 0))

    def declared(self, var):
        """The type a pointer or container was declared with, looked up in the source by the variable's name."""
        for text in self.whole.values():
            m = re.search(rf"\b((?:struct\s+)?[A-Za-z_][\w:]*(?:\s*<[^;=]*>)?)\s*(?:const\s*)?\*+\s*(?:const\s+|restrict\s+|__restrict\s+)?{re.escape(var)}\b", text)
            if m and m[1] not in ("return", "sizeof", "case", "else"):
                return m[1]
        return None

    def asked(self, chain):
        """(type, variable, how it is known) of a block, from the calls that led to it."""
        kind = var = how = None
        for name, _ in chain:
            if LIBRARY.match(name) or "<" in name:
                x = inner(name)
                if x and (self.struct(x) or x in PLAIN) and re.search(r"alloc|vector|Vec|Box|new|with_capacity|push|from_elem|from_iter|make_(unique|shared)|to_vec|deque|Array", name):
                    kind, how = x, "the type of the container"
                    break
                if x is None and LIBRARY.match(name) is None:
                    break
        _, (file, line, col) = self.mine(chain)
        rows = self.texts.get(str(file)) or []
        if not line or line > len(rows):
            return kind, var, how
        row = shapes.bare_text(rows[line - 1])
        cut = row[:col] if col else row
        s = row[max(cut.rfind(";"), cut.rfind("{"), -1) + 1:]
        s = s.split(";")[0]
        m = re.search(r"([A-Za-z_][\w.\->]*)(?:\[[^\]]*\])?\s*=[^=]", s) or re.search(r"(?:vector|deque|array|unique_ptr|shared_ptr)\s*<.*>\s+(\w+)", s)
        let = re.findall(r"\b(?:let|var)\s+(?:mut\s+)?(\w+)\b(?![^;]*;)", cut) if str(file).endswith((".rs", ".swift")) else []
        if let or m:
            var = let[-1] if let else re.split(r"\.|->", m[1])[-1]
        if not kind:
            for pattern, says in ((r"\bnew\s+(?:\([^)]*\)\s*)?((?:struct\s+)?[A-Za-z_][\w:]*(?:<[^;()]*>)?)", "the `new` that made it"), (r"sizeof\s*\(\s*((?:struct\s+)?[A-Za-z_][\w: ]*?)\s*\)", "the sizeof where it was asked for"),
                                  (r"\b(?:Unsafe\w*Pointer|(?:Contiguous)?Array)<\s*([\w.]+)\s*>", "the type of the container"), (r"(?::\s*|=\s*)\[\s*([A-Z][\w.]*)\s*\]", "the type of the container")):
                m = re.search(pattern, s)
                if m and (self.struct(m[1]) or m[1].strip() in PLAIN):
                    kind, how = m[1].strip(), says
                    break
            if not kind:
                m = re.search(r"sizeof\s*\(?\s*\*?\s*([A-Za-z_][\w.\->]*)(?:\[\w*\])?", s)
                goal = re.split(r"\.|->", m[1])[-1] if m else var
                said = self.declared(goal) if goal else None
                if said and (self.struct(said) or said in PLAIN):
                    kind, how = said, f"the type of {goal}"
        return kind, var, how

    def vote(self, uses):
        """The struct whose fields the accesses name: [(pc, times, bytes, offsets)]. An access to .x at a distance that fits an array of that struct counts for it."""
        score, total = collections.Counter(), 0
        for pc, n, size, offsets in uses:
            total += n
            names = token(self.texts, self.info.chain(TEXT + pc - 4)[0][1]) if self.info.function(TEXT + pc - 4) else []
            for d in {d.at: d for d in self.structs.values()}.values() if names else ():
                T = self.info.size(d)
                for f in self.leaves(d):
                    if f["name"].split(".")[-1].split("[")[0] in names[-2:] and all((o - f["at"]) % T <= max(0, f["bytes"] - size) for o in offsets):
                        score[d.at] += n
                        break
        if not score:
            return None, 0
        best = max(score, key=lambda k: (score[k], -self.info.size(self.info.by[k])))
        return self.info.by[best], score[best] / max(total, 1)


def element(info, die):
    """(the struct or plain type an array holds, bytes of one)."""
    die = info.bare(die)
    while die is not None and die.tag == "array_type":
        die = info.bare(info.of(die))
    # std::array and friends: a struct with one array in it
    while die is not None and die.tag in dwarf.STRUCTS:
        inside = [k for k in die.kids if k.tag == "member" and not k.a.get("external")]
        t = info.bare(info.of(inside[0])) if len(inside) == 1 else None
        if t is None or t.tag != "array_type":
            break
        die = info.bare(info.of(t))
        while die is not None and die.tag == "array_type":
            die = info.bare(info.of(die))
    return die


def group_of(names, name, kind, die, size, how, place, function, header=0):
    info = names.info
    e = element(info, die) if die is not None else None
    if die is not None and die.tag in dwarf.STRUCTS and (e is None or e.tag not in dwarf.STRUCTS):
        e = die                                             # a struct around an array of plain values is worth its own name
    g = {"name": name, "kind": kind, "how": how, "file": place[0], "line": place[1], "function": function, "bytes": size, "header": header, "die": None, "fields": [], "stride": 0, "type": None}
    if e is not None and e.tag in dwarf.STRUCTS and e.tag != "union_type":
        lv = names.leaves(e)
        if len(lv) > MOST:
            lv = [*lv[:MOST - 1], {"name": f"{len(lv) - MOST + 1} more fields", "type": "", "at": lv[MOST - 1]["at"], "bytes": info.size(e) - lv[MOST - 1]["at"], "bits": None}]
        g.update(die=e, stride=info.size(e), fields=lv, type=info.path_of(e))
    elif e is not None:
        g.update(stride=info.size(e), type=info.said(e))
    return g


def field_runs(g):
    """The field of each byte of an element, in runs."""
    of = [PADDING] * g["stride"]
    for i, f in enumerate(g["fields"]):
        for b in range(f["at"], min(f["at"] + f["bytes"], g["stride"])):
            of[b] = i
    return _runs(of)


def _runs(values):
    out = []
    for v in values:
        if out and out[-1][0] == v:
            out[-1][1] += 1
        else:
            out.append([v, 1])
    return out


# ---------------------------------------------------------------- the player

def play(lib, folder, plan):
    r = subprocess.run([str(lib / "replay"), str(folder)], input="\n".join(plan) + "\n", capture_output=True, text=True)
    if r.returncode:
        raise Refused(f"Playing the recording back failed ({r.returncode}): {r.stderr.strip()[:200]}")
    got = collections.defaultdict(list)
    for x in r.stdout.splitlines():
        k, *v = x.split()
        got[k].append([int(y) for y in v])
    return got


def tallies(got, key=lambda g, f, t, pc: g):
    """The counts added up by whatever the key makes of (group, field, thread, place)."""
    out = {}
    for g, f, t, pc, *v in got["tally"]:
        k = key(g, f, t, pc)
        if k is None:
            continue
        o = out.setdefault(k, dict.fromkeys(KEYS, 0))
        for name, x in zip(KEYS, v):
            o[name] += x
    return out


def total(got):
    return tallies(got, lambda *a: 0).get(0, dict.fromkeys(KEYS, 0))


# ---------------------------------------------------------------- other layouts

def remap(i, g, where, sizes, pointer=-1, align=0):
    """The plan's lines for group i: where[byte] = (part, place in it)."""
    out, runs = [f"N {i} {align} {pointer} {len(sizes)} " + " ".join(map(str, sizes))], []
    for part, at in where:
        if runs and runs[-1][0] == part and runs[-1][1] + runs[-1][2] == at:
            runs[-1][2] += 1
        else:
            runs.append([part, at, 1])
    return [*out, f"Q {i} " + " ".join(f"{a} {b} {c}" for a, b, c in runs)]


def drawn(g, where, sizes, names):
    """The new layout for a picture: [{name, bytes, fields: [{name, at, bytes}]}], one for each part."""
    parts = [{"name": n, "bytes": b, "fields": []} for n, b in zip(names, sizes)]
    for f in g["fields"]:
        if f["bytes"] and f["at"] < len(where):
            part, at = where[f["at"]]
            parts[part]["fields"].append({"name": f["name"], "at": at, "bytes": f["bytes"]})
    for p in parts:
        p["fields"].sort(key=lambda f: f["at"])
    return parts


def packed(flds):
    """Fields packed as a compiler would, largest alignment first: ({index: place}, size)."""
    order, at, end, most = sorted(flds, key=lambda x: -x[1]["align"]), {}, 0, 1
    for i, f in order:
        end = up(end, f["align"])
        at[i] = end
        end += f["bytes"]
        most = max(most, f["align"])
    return at, up(max(end, 1), most)


def top_fields(names, g):
    """The struct's own fields, as they can be moved: a nested struct moves whole. Each with the leaves in it."""
    out = shapes.fields(names.info, g["die"])
    for f in out:
        f["leaves"] = [i for i, x in enumerate(g["fields"]) if f["at"] <= x["at"] < f["at"] + max(f["bytes"], 1)]
    return out


def layouts(names, i, g, fields_used, visits, fights, walks):
    """[{id, says, plan, ...}]: other ways to lay this data out that are worth playing."""
    out, T = [], g["stride"]
    if fights and T:
        own = [f for f in fights if f["mine"]["group"] == i and f["theirs"]["group"] == i]
        between = any(f["mine"]["element"] != f["theirs"]["element"] for f in own)
        within = any(f["mine"]["element"] == f["theirs"]["element"] and f["false"] for f in own)
        if between and T % 128:
            size = up(T, 128)
            out.append({"id": "pad", "what": f"give each element of {g['name']} lines of its own (alignas(128), {size} bytes instead of {T})", "plan": remap(i, g, [(0, b) for b in range(T)], [size], align=128), "bytes": size, "parts": drawn(g, [(0, b) for b in range(T)], [size], [g["type"]])})
        if within and g["die"] is not None:
            by, line_of = {}, {}
            for f in own:
                for side in ("mine", "theirs"):
                    by.setdefault(f[side]["field_index"], set()).add(f[side]["thread"])
            flds, at, end = top_fields(names, g), {}, 0
            for f in flds:
                who = frozenset(t for leaf in f["leaves"] for t in by.get(leaf, ()))
                line_of.setdefault(who, []).append(f)
            for who, some in line_of.items():
                end = up(end, 128)
                for f in some:
                    end = up(end, f["align"])
                    at[f["at"]] = end
                    end += f["bytes"]
            size = up(max(end, 1), 128)
            where = [(0, 0)] * T
            for f in flds:
                for b in range(f["bytes"]):
                    where[f["at"] + b] = (0, at[f["at"]] + b)
            fought = [g["fields"][k]["name"] for k in sorted(by) if k < len(g["fields"])]
            if len(line_of) > 1:
                out.append({"id": "apart", "what": f"put {' and '.join(fought)} of {_kind(g)} on lines of their own (alignas(128) on each)", "plan": remap(i, g, where, [size], align=128), "bytes": size, "fields": fought, "parts": drawn(g, where, [size], [g["type"]])})
    if g["die"] is None:
        big = g["bytes"]
        steps = collections.Counter()
        for w in walks:
            for step, times in w["steps"]:
                if abs(step) >= 128 and times > 0.5 * w["n"] and big and big % abs(step) == 0 and abs(step) % max(T, 1) == 0 and big // abs(step) >= 2 and T:
                    steps[abs(step)] += w["l1"]
        if steps:
            row = steps.most_common(1)[0][0]
            across = [w["pc"] for w in walks if w["pc"] and sum(n for s, n in w["steps"] if s and s % row == 0) > 0.5 * w["n"]]
            out.append({"id": "turn", "what": f"walk {g['name']} along its rows of {row:,} bytes: swap the two loops", "plan": [f"T {i} {row} {T} " + " ".join(map(str, across))], "bytes": T, "row": row})
            out.append({"id": "transpose", "what": f"store {g['name']} the other way round, columns as rows", "plan": [f"T {i} {row} {T}"], "bytes": T, "row": row})
        return out
    flds = top_fields(names, g)
    if len(flds) < 2:
        return out
    count = {f["at"]: sum(fields_used.get(k, 0) for k in f["leaves"]) for f in flds}
    seen = sum(n for _, n in visits) or 1
    share = {f["at"]: sum(n for mask, n in visits if any(mask >> k & 1 for k in f["leaves"])) / seen for f in flds}
    movable = names.info.language(g["die"]) != "Rust" and not any(f["fixed"] for f in flds)

    def order(some):
        """One after the other, each where its type may stand: ({place now: new place}, bytes)."""
        at, end = {}, 0
        for f in some:
            end = up(end, f["align"])
            at[f["at"]] = end
            end += f["bytes"]
        return at, up(max(end, 1), names.info.align(g["die"]))
    smaller = shapes.better([dict(f) for f in flds], T, names.info.align(g["die"]), {f["name"]: count[f["at"]] for f in flds})
    orders = [[next(f for f in flds if f["name"] == n) for n in smaller["order"]]] if smaller else []
    orders.append(sorted(flds, key=lambda f: (-round(share[f["at"]], 1), -f["align"], f["at"])))                 # what is used together stands together
    for some in orders if movable else ():
        at, size = order(some)
        if [f["at"] for f in some] == [f["at"] for f in flds] or size > T or any(x["id"] == "order" and x["order"] == [f["name"] for f in some] for x in out):
            continue
        where = [(0, 0)] * T
        for f in flds:
            for b in range(f["bytes"]):
                where[f["at"] + b] = (0, at[f["at"]] + b)
        out.append({"id": "order", "what": f"order the fields of {_kind(g)} as {', '.join(f['name'] for f in some)}", "order": [f["name"] for f in some], "plan": remap(i, g, where, [size]), "bytes": size, "parts": drawn(g, where, [size], [g["type"]])})
    many = g["elements"] >= 2                                   # arrays can become arrays side by side; a thing on its own needs a pointer to its cold part
    cuts = []
    for least in (0.05, 0.2, 0.5):                              # a loop that fills every field once shouldn't make them all hot, so more than one cut is tried
        hot = [f for f in flds if share[f["at"]] >= least and count[f["at"]] or f["fixed"]]
        cold = [f for f in flds if f not in hot and f["bytes"]]
        if hot in cuts or not hot or not cold or sum(f["bytes"] for f in cold) < max(8, T // 4) or any(f["fixed"] for f in cold):
            continue
        cuts.append(hot)
        a, na = packed([(f["at"], f) for f in hot] + ([] if many else [("pointer", {"align": 8, "bytes": 8})]))
        c, nc = packed([(f["at"], f) for f in cold])
        where = [(0, 0)] * T
        for f in flds:
            part, at = (0, a) if f in hot else (1, c)
            for b in range(f["bytes"]):
                where[f["at"] + b] = (part, at[f["at"]] + b)
        out.append({"id": "split", "what": f"keep {', '.join(f['name'] for f in hot)} in {_kind(g)} and move {_some([f['name'] for f in cold])} " + ("to a second array" if many else "behind a pointer, with the small parts made side by side in a pool of their own"),
                    "hot": [f["name"] for f in hot], "cold": [f["name"] for f in cold], "plan": remap(i, g, where, [na, nc], -1 if many else a["pointer"]), "bytes": na,
                    "parts": drawn(g, where, [na, nc], [_kind(g), "the second array" if many else "behind the pointer"])})
    if many and sum(1 for f in flds if f["bytes"]) >= 2 and not any(f["fixed"] for f in flds):
        parts, where = [f for f in flds if f["bytes"]], [(0, 0)] * T
        for k, f in enumerate(parts):
            for b in range(f["bytes"]):
                where[f["at"] + b] = (k, b)
        if len(parts) <= 64:
            out.append({"id": "arrays", "what": f"an array for each field of {_kind(g)} instead of an array of structs", "plan": remap(i, g, where, [f["bytes"] for f in parts]), "parts": drawn(g, where, [f["bytes"] for f in parts], [f["name"] for f in parts]), "bytes": T - sum(h["bytes"] for h in shapes.holes(flds, T))})
    return out


def _some(names, most=4):
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


# ---------------------------------------------------------------- the whole answer

def use(paths, args=(), flags=(), room=16, every=1, seconds=SECONDS, runs=3, whatif=True, keep=None):
    """`room`: stretches of a million accesses kept (16 MB each); a longer run is sampled evenly. `every`: keep only one stretch in so many from the start."""
    paths = [str(Path(p).resolve()) for p in paths]
    for p in paths:
        if not Path(p).exists():
            raise Refused(f"There is no file {p}.")
        if Path(p).suffix not in SOURCES:
            raise Refused(f"{Path(p).name}: this takes C, C++, Rust and Swift source, so that it can build the program with a recorder in it. For Python use `data FILE.py`.")
    if os.uname().sysname != "Darwin" or os.uname().machine != "arm64":
        raise Refused("Recording works on a Mac with an Apple chip. The structs alone can be read anywhere: `layout FILE`.")
    lib = tools()
    began = time.time()
    with tempfile.TemporaryDirectory(prefix="layout-") as tmp:
        errors, prog = [], {}

        def make(kind, watched):
            try:
                os.mkdir(f"{tmp}/{kind}")
                prog[kind] = build(paths, flags, f"{tmp}/{kind}/program", watched, lib)
            except Exception as e:  # noqa: BLE001
                errors.append(e)
        both = [threading.Thread(target=make, args=a) for a in (("watched", True), ("plain", False))]
        [t.start() for t in both]
        [t.join() for t in both]
        if errors:
            raise errors[0]
        info = dwarf.read(f"{tmp}/watched/program.dSYM/Contents/Resources/DWARF/program")
        out = f"{tmp}/recording"
        os.mkdir(out)
        guard, cwd = fence(paths, args, tmp), str(Path(paths[0]).parent)
        plain = []
        for _ in range(max(1, runs)):
            code, said, err, took = run_it([*guard, prog["plain"], *args], cwd, {"LAYOUT_CYCLES": f"{tmp}/cycles"}, seconds)
            if code is None:
                raise Refused(f"The program didn't end within {seconds} seconds. Give it less to do, or --seconds.")
            c = Path(tmp, "cycles").read_text().split() if Path(tmp, "cycles").exists() else None
            plain.append((int(c[0]), int(c[1]), took) if c else (None, None, took))
            if code or took > 5:
                break
        failed = None
        if code:
            failed = {"code": code, "says": f"The program ended with {'signal ' + str(-code) if code < 0 else 'exit code ' + str(code)}, so this is about a run that may have failed.", "stderr": err.strip()[-600:]}
        code2, said2, err2, took2 = run_it([*guard, prog["watched"], *args], cwd, {"LAYOUT_OUT": out, "LAYOUT_ROOM": str(room), "LAYOUT_STRIDE": str(every), "LAYOUT_SECONDS": str(seconds * 4)}, seconds * 20)
        if not Path(out, "about.txt").exists():
            raise Refused(f"The recording has no end: the program " + (f"stopped with {code2}. {err2.strip()[-300:]}" if code2 is not None else "didn't finish.") + " It must end by returning from main or by exit().")
        about = {**_about(Path(out, "about.txt").read_text()), "program": prog["watched"]}
        names = Names(info, paths)
        doc = explain(names, lib, out, about, plain, took2, whatif)
        doc.update(files=[Path(p).name for p in paths], paths=paths, args=list(args), flags=list(flags), failed=failed, same_output=None if about["cut"] else said == said2, took=round(time.time() - began, 2))
        if keep:
            shutil.copytree(out, keep, dirs_exist_ok=True)
    return finish(doc)


def _about(text):
    got = {"threads": {}, "stacks": {}}
    for x in text.splitlines():
        k, *v = x.split()
        v = [int(y) for y in v]
        if k in ("thread", "stack"):
            got[k + "s"][v[0]] = v[1:]
        else:
            got[k] = v[0]
    return got


def explain(names, lib, folder, about, plain, took, whatif):
    groups, plan = naming(names, lib, folder, about)
    return shaped(names, lib, folder, about, plain, took, whatif, groups, plan, play(lib, folder, plan))


def statics(program, has):
    """[(address, bytes, name)] of the variables in a program's symbol table that the debug information didn't name."""
    rows = [x.split(None, 2) for x in sh(["nm", "-n", program]).stdout.splitlines()] if program else []
    rows = [(int(a, 16), k, n) for a, k, n in (r for r in rows if len(r) == 3 and re.fullmatch("[0-9a-f]+", r[0]))]
    out = []
    for (at, kind, name), after in zip(rows, [*rows[1:], None]):
        bytes_ = after[0] - at if after else 8              # nothing says how large the last one is
        if kind in "bdBD" and at not in has and 0 < bytes_ <= 1 << 20 and re.fullmatch(r"_[A-Za-z]\w*(\.\w+)?", name) and not re.match(r"_(Z|R|\$|swift|dyld|tsan|sancov|ltmp)", name):
            out.append((at, bytes_, name[1:]))
    return out


def naming(names, lib, folder, about):
    """(every array, struct and variable of the program, the plan that gives each address to one of them)"""
    info, slide, c = names.info, about["base"] - TEXT, chip()
    # who made which block
    first = play(lib, folder, [])
    uses = collections.defaultdict(list)
    for stack, pc, n, size, *offs in first["use"]:
        uses[stack].append((pc, n, size, offs))
    groups, by_key, plan = [{"name": "everything else", "kind": "other", "how": "", "file": None, "line": None, "function": None, "bytes": 0, "header": 0, "die": None, "fields": [], "stride": 0, "type": None, "elements": 0}], {}, []

    def add(key, make):
        if key not in by_key:
            if len(groups) >= 1000:
                return 0
            by_key[key] = len(groups)
            groups.append(make())
        return by_key[key]
    for stack, n, lo, hi, all_ in sorted(first["made"], key=lambda x: -x[4]):
        if not uses.get(stack) and all_ < 4096:
            continue
        chain = names.chain(about["stacks"].get(stack, []))
        said, var, how = names.asked(chain)
        fn, place = names.mine(chain)
        die = names.struct(said) if said and said not in PLAIN else None
        voted, sure = names.vote(uses.get(stack, []))
        if voted is not None and voted is not die and sure >= 0.5 and hi >= info.size(voted) and (die is None or names.vote([u for u in uses[stack]])[0].at != die.at and hi % info.size(die)):
            die, how, said = voted, "the fields its accesses name", info.path_of(voted)
        size = info.size(die) if die is not None else PLAIN.get(said, 0)
        if die is None and not size:
            sizes = collections.Counter()
            for _, k, s, _o in uses.get(stack, []):
                sizes[s] += k
            size, how = (sizes.most_common(1)[0][0] if sizes else 1), "the size of most accesses"
            said = f"{size}-byte values"
        header = hi % size if die is not None and hi % size in (8, 16, 32) and hi > size and hi % size < size else 0

        def make():
            who = var or (f"{info.path_of(die) if die is not None else said} made" if place[1] else "a block a library made")
            g = group_of(names, who, "heap", die, hi, how, place, fn, header)
            if die is None:
                g.update(stride=size, type=said)
            return g
        i = add(("heap", place[:2], die.at if die is not None else said, var), make)
        groups[i]["bytes"] = max(groups[i]["bytes"], hi)
        plan.append(f"S {stack} {i}")
    has = set()
    for d in info.every:
        if d.tag not in ("variable", "formal_parameter") or not isinstance(d.a.get("location"), str):
            continue
        named = info.called(d)
        m = re.match(r"DW_OP_addr (0x[0-9a-f]+)(?:, DW_OP_plus_uconst (0x[0-9a-f]+))?$", d.a["location"].strip())           # the second: small statics that the compiler put together
        t = info.of(d) or info.of(named)
        size = info.size(t)
        if not size or named is None:
            continue
        place = (named.a.get("decl_file"), named.a.get("decl_line"), 0)
        if m and int(m[1], 16) >= TEXT:
            where = int(m[1], 16) + int(m[2] or "0", 16)
            has.add(where)
            i = add(("global", where), lambda: group_of(names, named.name, "global", t, size, "its declaration", place, None))
            plan.append(f"V {where + slide} {size} {i}")
    for where, size, name in statics(about.get("program"), has):        # dsymutil leaves out a static of a function that was inlined everywhere; the symbol table has it
        g = {"name": name.split(".")[-1], "kind": "global", "how": "the symbol table", "file": None, "line": None, "function": name.split(".")[0] if "." in name else None, "bytes": size, "header": 0, "die": None, "fields": [], "stride": size if size in (1, 2, 4, 8) else 1, "type": None}
        i = add(("symbol", where), lambda: g)
        plan.append(f"V {where + slide} {size} {i}")
    for lo, hi, f in info.functions:
        frame = "fp" if "29" in str(f.a.get("frame_base", "")) else "sp"
        todo = list(f.kids)
        while todo:
            d = todo.pop()
            if d.tag in ("lexical_block", "inlined_subroutine"):
                todo += d.kids
            if d.tag not in ("variable", "formal_parameter"):
                continue
            m = re.search(r"DW_OP_(fbreg|breg31 WSP|breg29 W29)\s*([+-]?\d+)(?!.*DW_OP_(?:deref|stack_value))", str(d.a.get("location", "")))
            named = info.called(d)
            t = info.of(d) or info.of(named)
            if not m or named is None or not info.size(t):
                continue
            if names.ours and str(named.a.get("decl_file") or "").startswith("/") and named.a["decl_file"] not in names.ours:
                continue                                    # a library's own variable, inlined here: often another name for a part of one of yours
            base = 1 if m[1].startswith("breg29") or m[1] == "fbreg" and frame == "fp" else 0
            g = add(("stack", lo, named.name, int(m[2])), lambda: group_of(names, named.name, "stack", t, info.size(t), "its declaration", (named.a.get("decl_file"), named.a.get("decl_line"), 0), info.path_of(info.called(f) or f)))
            plan.append(f"F {lo - TEXT} {hi - TEXT} {base} {m[2]} {info.size(t)} {g}")
    head = [f"C {c['sets']} {c['ways']} {c['l2'] // c['line']} {c['tlb1']} {c['tlb2']}", "G 0 0 0 0"]
    for i, g in enumerate(groups):
        g["elements"] = (g["bytes"] - g["header"]) // g["stride"] if g["stride"] else 0
        if i and g["stride"]:
            head.append(f"G {i} {g['stride']} {g['header']} {len(g['fields'])}")
            if g["fields"] and g["stride"] <= 1 << 16:
                head.append(f"B {i} " + " ".join(f"{a} {b}" for a, b in field_runs(g)))
    for i, g in enumerate(groups):
        g["id_"] = i
    return groups, head + plan


def threads_named(names, about):
    out = {}
    for t, pcs in about["threads"].items():
        fn = next((n for pc in pcs for n, p in reversed(names.info.chain(TEXT + pc)) if p[0] in names.ours or not LIBRARY.match(n)), None)
        out[t] = (fn or "a thread").split("<")[0].split("(")[0]
    return {t: f"thread {t} ({fn})" if t else f"the main thread" for t, fn in out.items()}


def shaped(names, lib, folder, about, plain, took, whatif, groups, plan, got):
    info, whole = names.info, total(got)
    wait_all = waiting(whole) or 1e-9
    by, by_field = tallies(got), tallies(got, lambda g, f, t, pc: (g, f))
    at_place = tallies(got, lambda g, f, t, pc: (g, pc))
    in_field = collections.defaultdict(collections.Counter)
    for g, f, t, pc, n, w, *_ in got["tally"] + got["also"]:
        in_field[g][f] += n
        in_field[g, "w"][f] += w
    by_thread = collections.defaultdict(lambda: collections.defaultdict(set))
    for g, f, t, pc, *_ in got["tally"] + got["also"]:
        by_thread[g][f].add(t)
    who = threads_named(names, about)
    sums = {s[0]: dict(zip(("fetched", "used", "blocks", "bytes", "peak", "peak_bytes", "biggest", "unread", "untouched", "life", "dead", "write_only", "first", "last"), s[1:])) for s in got["sum"]}
    visits, walks = collections.defaultdict(list), collections.defaultdict(list)
    for g, mask, n in got["visit"]:
        visits[g].append((mask, n))
    for g, t, pc, n, *steps in got["walk"]:
        pairs = sorted(zip(steps[::2], steps[1::2]), key=lambda x: -x[1])
        walks[g].append({"pc": pc, "n": n, "steps": pairs, "l1": at_place.get((g, pc), {}).get("l1", 0)})
    fights, merged = [], {}
    label = lambda g, f: groups[g]["fields"][f]["name"] if f < len(groups[g]["fields"]) else None  # noqa: E731
    for g, f, t, e, g2, f2, t2, e2, apart, n in got["pair"]:
        side = lambda G, F, T, E: {"group": G, "name": groups[G]["name"], "field": label(G, F), "field_index": F, "thread": T, "who": who.get(T, f"thread {T}"), "element": E if groups[G]["elements"] > 1 else 0}  # noqa: E731
        a, b2 = side(g, f, t, e), side(g2, f2, t2, e2)
        key = (frozenset([(g, f, t), (g2, f2, t2)]), apart)
        if key in merged:
            merged[key]["times"] += n
        else:
            merged[key] = {"mine": a, "theirs": b2, "false": bool(apart), "times": n}
            fights.append(merged[key])
    fights.sort(key=lambda x: -x["times"])
    parts = collections.defaultdict(list)
    for g, k, n, miss in got["part"]:
        parts[g].append((k, n, miss))
    every_part = collections.Counter()
    for v in parts.values():
        for k, n, _ in v:
            every_part[k] += n
    objects = []
    for i, g in enumerate(groups):
        t, s = by.get(i), sums.get(i, {})
        if not t and (not s.get("blocks") or g["how"] == "the size of most accesses"):
            continue                                        # nothing of it seen: a block a library made for itself
        t = t or dict.fromkeys(KEYS, 0)
        wait = waiting(t)
        flds = []
        for k, f in enumerate(g["fields"]):
            m = by_field.get((i, k), dict.fromkeys(KEYS, 0))
            flds.append({"name": f["name"], "type": f["type"], "at": f["at"], "bytes": f["bytes"], "bits": f.get("bits"), "reads": in_field[i][k] - in_field[i, "w"][k], "writes": in_field[i, "w"][k], "l1_misses": m["l1"], "memory": m["l2"],
                         "wait": round(waiting(m) / wait_all, 4), "threads": sorted(by_thread[i][k])})
        seen = sum(n for _, n in visits[i])
        together = [{"fields": [g["fields"][k]["name"] for k in range(len(g["fields"])) if mask >> k & 1], "share": round(n / seen, 4)} for mask, n in sorted(visits[i], key=lambda x: -x[1])[:8]] if seen else []
        places = []
        for (gi, pc), m in sorted(((k, m) for k, m in at_place.items() if k[0] == i), key=lambda x: (-waiting(x[1]), -x[1]["n"]))[:12]:
            chain = info.chain(TEXT + pc - 4)
            fn, place = next(((n, p) for n, p in chain if p[0] in names.ours and p[1]), chain[0] if chain else (None, (None, None, 0)))
            f = sorted({x[1] for x in got["tally"] + got["also"] if x[0] == i and x[3] == pc})
            w = next((w for w in walks[i] if w["pc"] == pc), None)
            places.append({"file": place[0] and Path(place[0]).name, "line": place[1], "function": fn, "fields": [x for x in (label(i, k) for k in f if k < 250) if x], "accesses": m["n"], "writes": m["writes"], "l1_misses": m["l1"], "memory": m["l2"],
                           "wait": round(waiting(m) / wait_all, 4), "step": _step(w, t["bytes"] / max(t["n"], 1))})
        places = _joined(places, g["stride"])
        err = _error([(n, every_part[k]) for k, n, _ in parts[i]], about["stride"])
        objects.append({"id": i, "name": g["name"], "type": g["type"], "kind": g["kind"], "how": g["how"], "file": g["file"] and Path(g["file"]).name, "line": g["line"], "function": g["function"],
                        "element": g["stride"], "elements": g["elements"], "blocks": s.get("blocks") or 1, "bytes": s.get("bytes") or g["bytes"], "peak_bytes": s.get("peak_bytes") or g["bytes"], "peak_blocks": s.get("peak") or 1,
                        "accesses": t["n"], "reads": t["n"] - t["writes"], "writes": t["writes"], "l1_misses": t["l1"], "memory": t["l2"], "followed": t["follow1"], "pages": t["tlb"], "taken": t["taken"], "taken_false": t["apart"],
                        "wait": round(wait / wait_all, 4), "wait_cycles": round(wait), "error": err,
                        "line_use": round(s["used"] / s["fetched"], 4) if s.get("fetched") else None, "fetched": s.get("fetched", 0), "fields": flds, "unused": [f["name"] for f in flds if not f["reads"] and not f["writes"]],
                        "together": together, "places": places[:8],
                        "never_read": s.get("unread") if about["stride"] == 1 and g["kind"] == "heap" else None, "never_touched": s.get("untouched") if about["stride"] == 1 and g["kind"] == "heap" else None,
                        "life": round(s["life"] / s["dead"] / max(about["ticks"], 1), 5) if s.get("dead") else None})
    objects.sort(key=lambda o: (-o["wait_cycles"], -o["accesses"], -o["bytes"]))
    cycles = min((x[0] for x in plain if x[0]), default=None)
    doc = {"kind": "data", "format": 1, "chip": {k: c for k, c in chip().items()}, "objects": objects, "fights": fights[:40], "threads": [{"id": t, "name": n} for t, n in who.items()],
           "accesses": about["total"], "recorded": whole["n"], "stride": about["stride"], "cut": bool(about["cut"]), "wait_cycles": round(wait_all), "misses": {k: whole[k] for k in ("l1", "l2", "follow1", "follow2", "tlb", "taken", "apart", "unsure")},
           "plain": {"cycles": cycles, "instructions": min((x[1] for x in plain if x[1]), default=None), "seconds": round(min(x[2] for x in plain), 4), "runs": len(plain)}, "recording_seconds": round(took, 3), "slower": round(took / max(min(x[2] for x in plain), 1e-3), 1)}
    doc["advice"], doc["tried"] = advise(names, lib, folder, groups, plan, got, doc, in_field, visits, fights, walks) if whatif else ([], [])
    return doc


def _joined(places, element):
    """One row for a line's instructions that do the same to the same fields. When a loop was unrolled, each of its k copies steps k times as far as the loop does."""
    out = {}
    for p in places:
        k = (p["file"], p["line"], tuple(p["fields"]), p["step"], p["writes"] > 0)
        if k in out:
            out[k]["copies"] += 1
            for x in ("accesses", "writes", "l1_misses", "memory", "wait"):
                out[k][x] = round(out[k][x] + p[x], 4)
        else:
            out[k] = dict(p, copies=1)
    for p in out.values():
        m, n = re.match(r"every ([\d,]+) bytes(.*)", p["step"]), p.pop("copies")
        far = int(m[1].replace(",", "")) if m else 0
        if m and n > 1 and far % n == 0 and element and far // n % element == 0:
            p["step"] = f"every {far // n:,} bytes{m[2]}"
    return sorted(out.values(), key=lambda p: (-p["wait"], -p["accesses"]))


def _step(w, size):
    if not w or w["n"] < 2 or not w["steps"]:
        return "once"
    by, times = w["steps"][0]
    if times >= 0.8 * (w["n"] - 1):
        return "the same place" if not by else f"every {abs(by):,} bytes" + (", backwards" if by < 0 else "")
    a = [s for s in w["steps"][:2] if s[1] >= 0.2 * w["n"]]
    if len(a) == 2 and a[0][1] + a[1][1] >= 0.8 * w["n"]:
        return f"{a[0][0]:+,} and {a[1][0]:+,} bytes"
    return "no fixed step"


def _error(parts, stride):
    """How far a sampled share of the accesses may be off: twice the standard error over the parts of the run. 0 when all was recorded."""
    if stride == 1:
        return 0.0
    n, all_ = sum(x for x, _ in parts), sum(y for _, y in parts)
    if len(parts) < 3 or not all_:
        return None
    r = n / all_
    return round(2 * statistics.pstdev([x - r * y for x, y in parts]) * len(parts) ** 0.5 / all_, 4)


EFFORT = {"pad": 0, "apart": 0, "turn": 0, "order": 1, "transpose": 1, "split": 2, "arrays": 3}       # of changes within 5% of the best, the one that is the least work is advised


def advise(names, lib, folder, groups, plan, got, doc, in_field, visits, fights, walks):
    """(what to do, everything that was tried). Each other layout is played with the same accesses; the whole program's waiting decides, not this data's alone."""
    before, wait = total(got), doc["wait_cycles"] or 1
    alone, todo = tallies(got), []
    for o in doc["objects"][:12]:
        i, g = o["id"], groups[o["id"]]
        if not i or o["wait"] < 0.03 and not o["taken"] or not g["stride"]:
            continue
        for x in layouts(names, i, g, in_field[i], visits[i], fights, walks[i]):
            todo.append((o, g, x))
    found = [None] * len(todo)

    def go(k):
        o, g, x = todo[k]
        found[k] = play(lib, folder, plan + x["plan"])
    # two at a time: each takes as much memory as the recording
    for k in range(0, len(todo), 2):
        some = [threading.Thread(target=go, args=(j,)) for j in range(k, min(k + 2, len(todo)))]
        [t.start() for t in some]
        [t.join() for t in some]
    tried = []
    cycles = doc["plain"]["cycles"]
    scale = doc["accesses"] / max(doc["recorded"], 1)
    for (o, g, x), after in zip(todo, found):
        if after is None:
            continue
        t, mine = total(after), tallies(after).get(o["id"], dict.fromkeys(KEYS, 0))
        w = waiting(t)
        saved = (wait - w) * scale
        gain = 1 - w / wait
        texts = names.whole
        stands = shapes.against(names.info.typedefs.get(g["die"].at) or g["die"].name or "", g["die"], names.info, shapes.fields(names.info, g["die"]), texts, names.ours) if g["die"] is not None else []
        was = alone[o["id"]]
        tried.append({"object": o["id"], "name": o["name"], "id": x["id"], "what": x["what"], "source": "modelled", "waiting": round(w / wait, 4), "bytes": [g["stride"], x["bytes"]],
                      "l1_misses": [was["l1"], mine["l1"]], "memory": [was["l2"], mine["l2"]], "taken": [before["taken"], t["taken"]], "all_l1_misses": [before["l1"], t["l1"]],
                      "verdict": "better" if gain >= 0.05 else "worse" if gain <= -0.05 else "no difference", "waits_saved": round(saved / cycles, 4) if cycles else None,
                      "against": stands, "changeable": not any(s["stops"] for s in stands), **{k: x[k] for k in ("order", "hot", "cold", "fields", "row", "parts") if k in x}})
    out = []
    for i in {t["object"] for t in tried}:
        good = [t for t in tried if t["object"] == i and t["verdict"] == "better"]
        best = min((t["waiting"] for t in good), default=1)
        good.sort(key=lambda t: (t["waiting"] > best + 0.05, EFFORT[t["id"]] if t["waiting"] <= best + 0.05 else 0, t["waiting"]))
        safe = [t for t in good if t["changeable"] or t["id"] in ("turn", "transpose")]
        if safe:
            out.append(safe[0])
        elif good:
            out.append({**good[0], "blocked": True})
    out.sort(key=lambda t: t["waiting"])
    return out, sorted(tried, key=lambda t: (t["name"], t["waiting"]))


# ---------------------------------------------------------------- in words

def _kind(g):
    """What to call its struct: one without a name goes by the variable's."""
    return g["name"] if str(g["type"]).startswith("(the type of") else g["type"]


def percent(x):
    return "under 1%" if 0 < x < 0.01 else f"{math.floor(x * 100 + 0.5)}%"      # a half goes up, as on the page


def size(n):
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,} {unit}" if unit == "bytes" else f"{n:.1f} {unit}" if n < 10 and n % 1 else f"{n:.0f} {unit}"
        n /= 1024
    return ""


def called(o):
    """particles (Particle, 12 MB, made at sim.c:20)"""
    spot = f"{o['file']}:{o['line']}" if o["file"] and o["line"] else None
    bits = [o["type"] if o["type"] and not str(o["name"]).startswith(str(o["type"])) else None, size(o["peak_bytes"]), {"heap": "made at ", "global": "declared at ", "stack": "on the stack, "}.get(o["kind"], "") + spot if spot else None]
    return f"{o['name']} ({', '.join(b for b in bits if b)})"


def finish(doc):
    """The answer, what to do next, and what the numbers leave out."""
    objects, wait, cycles = doc["objects"], doc["wait_cycles"], doc["plain"]["cycles"]
    scale = doc["accesses"] / max(doc["recorded"], 1)
    doc["could_be"] = round(min(1.0, wait * scale / cycles), 4) if cycles else None
    top = next((o for o in objects if o["id"] and o["wait_cycles"]), None)
    small = doc["could_be"] is not None and doc["could_be"] < 0.05
    nxt = []
    for a in doc["advice"]:
        why = f"Modelled: the program's waiting for memory falls to {percent(a['waiting'])} of what it is, "
        if a["taken"][1] < a["taken"][0] * 0.5:
            why += f"and a line is taken from another thread {a['taken'][1]:,} times instead of {a['taken'][0]:,}."
        elif a["memory"][1] * a["l1_misses"][0] < a["memory"][0] * a["l1_misses"][1]:      # say the one that changes more
            why += f"and {a['name']} is fetched from main memory {a['memory'][1]:,} times instead of {a['memory'][0]:,}."
        else:
            why += f"and {a['name']} is fetched into the first cache {a['l1_misses'][1]:,} times instead of {a['l1_misses'][0]:,}."
        stops = [s for s in a["against"] if s["stops"]]
        if a["waits_saved"]:
            why += f" The waits it saves, one after another, are {'more than all' if a['waits_saved'] > 1 else percent(a['waits_saved'])} of the program's cycles."
        text = a["what"][0].upper() + a["what"][1:] + "."
        if a.get("blocked"):
            text = f"Don't change {a['name']}'s layout yet: {stops[0]['why']} If you can copy the hot fields to an array of their own, this would help: {a['what']}."
        nxt.append({"try": text, "why": why, "at_most": None, "waits_saved": a["waits_saved"], "predicted": None, "source": "modelled", "object": a["name"], "id": a["id"], "careful": [*(["A malloc for each of the two parts isn't enough: they would lie next to each other again."] if a["id"] == "split" and "pool" in a["what"] else []), *(s["why"] for s in a["against"])]})
    for o in objects:
        if o["never_read"] and o["never_read"] >= 1 << 16 and o["never_read"] >= 0.5 * o["bytes"] and o["accesses"]:
            nxt.append({"try": f"Leave out what nobody reads of {o['name']}.", "why": f"{size(o['never_read'])} of {size(o['bytes'])} were written and never read by the program's own code. What library functions read isn't seen.", "at_most": None, "predicted": None, "source": "recorded", "object": o["name"], "id": "unread", "careful": []})
        if o["blocks"] >= 100 and o["peak_blocks"] <= max(1, len(doc["threads"])) and o["kind"] == "heap" and o["life"] is not None and o["blocks"] * 1.0 >= 100:
            nxt.append({"try": f"Make {o['name']} once and use it again.", "why": f"It is asked for {o['blocks']:,} times, {size(o['bytes'])} in all, and never more than {o['peak_blocks']} at a time.", "at_most": None, "predicted": None, "source": "recorded", "object": o["name"], "id": "reuse", "careful": []})
    doc["next"] = nxt
    if doc["failed"] if "failed" in doc else None:
        doc["answer"] = doc["failed"]["says"]
        doc["next"] = [{"try": "Make the program end well first.", "why": doc["failed"]["stderr"] or doc["failed"]["says"], "at_most": None, "predicted": None, "source": "recorded", "object": None, "id": "failed", "careful": []}]
    elif not top:
        doc["answer"] = "The program's own code touches no memory that would have to be waited for."
    elif small:
        doc["answer"] = f"Its data isn't what makes it slow: even if every wait for memory came one after another, they would be {percent(doc['could_be'])} of its cycles."
    else:
        doc["answer"] = f"{called(top)} causes {percent(top['wait'])} of the waiting for memory" + (f", in {top['places'][0]['file']}:{top['places'][0]['line']}" if top["places"] and top["places"][0]["line"] else "") + "."
        contested = next((f for f in doc["fights"] if f["false"]), None)
        if contested and doc["misses"]["taken"] * doc["chip"]["costs"]["taken"] > 0.3 * wait:
            a, b = contested["mine"], contested["theirs"]
            spell = lambda s: s["name"] + (f"[{s['element']}]" if s["element"] or contested["mine"]["element"] != contested["theirs"]["element"] else "") + (f".{s['field']}" if s["field"] else "")  # noqa: E731
            doc["answer"] = f"{spell(a)}, used by {a['who']}, and {spell(b)}, used by {b['who']}, are on the same cache line, so the threads take it from each other: false sharing."
        elif top["line_use"] is not None and top["line_use"] < 0.5:
            doc["answer"] += f" Of each line of it that is fetched, {percent(top['line_use'])} is used."
    if small:
        doc["next"] = [n for n in doc["next"] if n["source"] == "recorded"]
    doc["costs"] = COSTS.format(**doc["chip"]["costs"])
    doc["notes"] = _notes(doc, scale)
    return doc


def _notes(doc, scale):
    out = [f"Every load and store of the program's own code was recorded: {doc['accesses']:,}. It ran {doc['slower']:g} times as long as without." if doc["stride"] == 1 else
           f"The program made {doc['accesses']:,} loads and stores. One stretch of a million in {doc['stride']} was kept, {doc['recorded']:,} in all, evenly over the run. Counts of misses are of what was kept, and shares are given with twice their standard error. --room 64 keeps more. It ran {doc['slower']:g} times as long as without."]
    if doc["cut"]:
        out.append("Recording stopped before the program's end.")
    if doc["misses"]["unsure"] > 0.05 * max(1, doc["misses"]["l2"]):
        out.append(f"{doc['misses']['unsure'] / max(1, doc['misses']['l2']) * 100:.0f}% of the lines counted as fetched from memory were met for the first time after a gap in the recording, so they may have been in the second cache already.")
    out += ["The addresses are recorded. What a cache holds, what is waited for and what another layout would do is modelled, without a look at the hardware's counters.",
            "How much faster a change makes the program isn't predicted. Waits overlap in a real core, so it can be less than the waits saved; it can be more when threads fight over a line, or when the compiler can then use vectors. Make it and time it.",
            "Not seen: what library functions touch by themselves (memcpy, memmove and memset are), and values that stay in registers.",
            "The recorded build is the program's own source and flags with a call before each load and store. That keeps the compiler from a few of its rewrites, such as loading several fields at once, so a plain build may touch memory a little less."]
    if len(doc["threads"]) > 1:
        out.append("How often a line is taken depends on how the threads happen to interleave, and recording slows them. Which thread touches which bytes doesn't depend on it.")
    if not doc["chip"]["own"]:
        out.append(f"The caches of {doc['chip']['name']} haven't been measured here, so those of {doc['chip']['model']} stand in.")
    if doc.get("same_output") is False:
        out.append("The recorded run printed something else than the plain one, as a program does that prints times or depends on the order of its threads.")
    return out
