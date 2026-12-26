"""Points for a C or C++ function on this Mac: what one call does, counted, and how long it takes, timed.

  operations  counted: the compiler's own assembly gets a counter in every block, and each block's instructions are known (arm_ops.py)
  bytes, L1   counted: every load and store of the function's instructions
  bytes below modelled: those same addresses, in order, through caches of this chip's sizes (count.c). The chip fetches ahead and may keep other lines
  time        measured: the plain build, by cpu/harness.h, as everywhere else in the explorer
  each loop   its share of the time from a third build that reads the clock where control passes from one loop of the source to another, and nowhere else
"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.append(str(ROOT / "cpu"))
import anyfn  # noqa: E402
import arm64  # noqa: E402
import core  # noqa: E402
import deep  # noqa: E402
import memory  # noqa: E402

_spec = importlib.util.spec_from_file_location("roofline_arm_ops", HERE / "arm_ops.py")
arm_ops = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(arm_ops)
_spec = importlib.util.spec_from_file_location("roofline_chains", HERE / "chains.py")
chains = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(chains)

SECONDS = 20                        # the counted call and the one before it, together
MOST_REGIONS = 24
TICK = 1e9 / 24e6                   # nanoseconds of cntvct_el0 on Apple's chips with a 24 MHz counter; the real rate is asked for below
MARK = 6.0                          # nanoseconds one reading of the clock and its bookkeeping takes, about: used only to say when it is too much


class Untold(core.Refused):
    """This program can't be counted. The text says why."""


# ---------------------------------------------------------------- the loops of the source

def source_loops(text):
    """The loops as they are written: [{"line", "end", "loops": [...]}], nested. Macros that hide a loop hide it here too."""
    code = core.blank_comments(text)
    code = re.sub(r"^[ \t]*#(?:[^\n\\]|\\.|\\\n)*", lambda m: re.sub(r"[^\n]", " ", m[0]), code, flags=re.M)
    where = lambda i: code.count("\n", 0, i) + 1  # noqa: E731

    def close(i, a, b):
        depth = 0
        while i < len(code):
            depth += (code[i] == a) - (code[i] == b)
            i += 1
            if not depth:
                return i
        return i

    def statement(i):
        """(the character after the statement that starts at i, its loops)"""
        while i < len(code) and code[i].isspace():
            i += 1
        m = re.compile(r"(for|while|do|if|else|switch)\b").match(code, i)
        if not m:
            if code[i:i + 1] == "{":
                end = close(i, "{", "}")
                return end, block(i + 1, end - 1)
            depth = 0
            while i < len(code):
                if code[i] in "({[":
                    depth += 1
                elif code[i] in ")}]":
                    if not depth:
                        return i, []
                    depth -= 1
                elif code[i] == ";" and not depth:
                    return i + 1, []
                i += 1
            return i, []
        word, start, i = m[1], i, m.end()
        if word in ("for", "while", "if", "switch"):
            at = code.find("(", i)
            if at < 0:
                return len(code), []
            i = close(at, "(", ")")
        end, inside = statement(i)
        if word == "do":
            end = code.find(";", end) + 1 or len(code)
        if word in ("for", "while", "do"):
            return end, [{"line": where(start), "end": where(end - 1), "loops": inside}]
        return end, inside

    def block(i, end):
        out = []
        while i < end:
            if code[i].isspace():
                i += 1
                continue
            j, got = statement(i)
            out += got
            i = max(j, i + 1)
        return out
    out, i = [], 0
    while i < len(code):                                    # at the top: whatever stands in braces
        if code[i] == "{":
            end = close(i, "{", "}")
            out += block(i + 1, end - 1)
            i = end
        else:
            i += 1
    return out


def regions(built, loops):
    """Which loop of the source each row of the function belongs to: ([None, or an index into `loops`] for each row of the listing, merged). A loop of the
    machine code that holds two of them was made of both by the compiler, or goes round both."""
    rows, f = built["rows"], built["function"]
    place, mixed = [None] * len(rows), []

    def of(line):
        return next((k for k, x in enumerate(loops) if x["line"] <= line <= x["end"]), None)

    def most(a, b):
        got = Counter(of(r["line"]) for r in rows[a:b + 1] if r.get("line"))
        got.pop(None, None)
        return got
    mine = sorted((x for x in built["loops"] if f["start"] <= x["start"] and x["end"] < f["end"]), key=lambda x: x["start"] - x["end"])
    done = []
    for x in mine:                                          # the widest first
        if any(a <= x["start"] and x["end"] <= b for a, b in done):
            continue
        got = most(x["start"], x["end"])
        if not got:
            continue
        top, n = got.most_common(1)[0]
        if n < 0.85 * sum(got.values()):
            if any(y is not x and x["start"] <= y["start"] and y["end"] <= x["end"] for y in mine):
                continue                                    # it goes round several: look inside it
            mixed.append(sorted(loops[k]["line"] for k in got))
        done.append((x["start"], x["end"]))
        for i in range(x["start"], x["end"] + 1):
            place[i] = top
    looped = set()
    for x in mine:
        looped.update(range(x["start"], x["end"] + 1))
    for a, b in blocks(rows, f):                            # what stands between two loops of one, such as the way from a vector loop to its rest
        if place[a] is None and a not in looped:
            got = most(a, b - 1)
            if got:
                top, n = got.most_common(1)[0]
                if n >= 0.85 * sum(got.values()):
                    for i in range(a, b):
                        place[i] = top
    return place, mixed


def blocks(rows, f):
    """[first row, row after the last) of each stretch that runs from its first instruction to its last."""
    out, start = [], None
    for i in range(f["start"], f["end"]):
        r = rows[i]
        if start is None:
            start = i
        elif "label" in r and "text" in rows[i - 1]:
            out.append((start, i))
            start = i
        if "text" in r and arm64.BRANCH.match(r["op"]) and r["op"] not in ("bl", "blr"):
            out.append((start, i + 1))
            start = None
    return out + ([(start, f["end"])] if start is not None else [])


# ---------------------------------------------------------------- what goes into the assembly

PUSH = ["sub sp, sp, #160", "stp x16, x17, [sp]"]
POP = ["ldp x16, x17, [sp]", "add sp, sp, #160"]


def _to(name, at="x16"):
    return [f"adrp {at}, _{name}@PAGE", f"add {at}, {at}, _{name}@PAGEOFF"]


def _count(k):
    """One more turn of block k. It changes no flag, and an addition the memory does itself, so that threads may share it."""
    far = [f"add x16, x16, #{(k * 8) >> 12}, lsl #12"] if k * 8 >> 12 else []
    return [*PUSH, *_to("rl_count"), *far, f"add x16, x16, #{k * 8 & 4095}", "mov x17, #1", "stadd x17, [x16]", *POP]


def _pass(to):
    """The clock is read, the time since the last reading goes to the loop that is left, and `to` begins."""
    return ["sub sp, sp, #160", "stp x16, x17, [sp]", "stp x14, x15, [sp, #16]", *_to("rl_state"), "ldp x14, x15, [x16]", "mrs x17, cntvct_el0", "str x17, [x16]", "sub x14, x17, x14",
            f"mov x17, #{to}", "str x17, [x16, #8]", *_to("rl_ticks"), "add x16, x16, x15, lsl #3", "ldr x17, [x16]", "add x17, x17, x14", "str x17, [x16]",
            *_to("rl_entries"), f"ldr x17, [x16, #{to * 8}]", "add x17, x17, #1", f"str x17, [x16, #{to * 8}]",
            *_to("rl_state"), "ldr x17, [x16, #16]", "add x17, x17, #1", "str x17, [x16, #16]", "sub x17, x17, #1", "and x17, x17, #4095",
            *_to("rl_which"), "strb w15, [x16, x17]", *_to("rl_log"), "add x16, x16, x17, lsl #3", "ldr x17, [x16]", "add x17, x17, x14", "str x17, [x16]",
            "ldp x14, x15, [sp, #16]", "ldp x16, x17, [sp]", "add sp, sp, #160"]


def _enter(site, setup=()):
    return ["sub sp, sp, #160", "stp x16, x17, [sp]", "str x30, [sp, #16]", *setup, f"mov w17, #{site & 65535}", *([f"movk w17, #{site >> 16}, lsl #16"] if site >> 16 else []),
            "bl _rl_enter", "ldr x30, [sp, #16]", *POP]


def passages(rows, f, place):
    """Where one loop of the source gives way to another: ({row: region} to say just before that row's label or instruction, reached only by falling into it;
    {row of a branch: region}, which gets a stop of its own on its way)."""
    at = {rows[i]["label"]: i for i in range(f["start"], f["end"]) if "label" in rows[i]}
    fall, jump = {}, {}
    if place[f["start"]] is not None:
        fall[f["start"]] = place[f["start"]]                # the call begins outside every loop
    all_ = blocks(rows, f)
    for a, b in all_:
        last = rows[b - 1]
        branch = "text" in last and arm64.BRANCH.match(last["op"]) and last["op"] not in ("bl", "blr")
        if branch and last["op"] not in ("ret", "br"):
            goal = last["text"].split("\t")[-1].split(",")[-1].strip()
            if goal in at and place[at[goal]] != place[a]:
                jump[b - 1] = place[at[goal]]
        if not (branch and last["op"] in ("ret", "br", "b")) and b < f["end"] and place[b] != place[a]:
            fall[b] = place[b]
    return fall, jump


def instrument(built, skip, place, counting, deep_):
    """(the assembly, its blocks as [first, after the last), the accesses it reports, the rows it couldn't report)"""
    rows, f = built["rows"], built["function"]
    at = memory._row_of(built["asm"], rows)
    every = [b for g in built["functions"] for b in blocks(rows, g) if b[0] not in skip]
    leads = {a: k for k, (a, _) in enumerate(every)}
    fall, jump = passages(rows, f, place)
    number = lambda r: 0 if r is None else r + 1  # noqa: E731
    sites, unseen, out, stubs, locked = [], [], [], [], False

    def put(lines):
        out.extend("\t" + x for x in lines)

    def passing(region):
        if not counting:
            return _pass(number(region))
        sites.append((number(region), 9))
        return _enter(len(sites) - 1)
    waiting = None                                          # a block that starts with a label counts after it
    for i, raw in enumerate(built["asm"].splitlines()):
        row = at.get(i)
        if raw.strip().startswith(".loh"):
            continue
        if row is None or row in skip:
            out.append(raw)
            continue
        if row in fall:
            put(passing(fall[row]))
        if row in leads:
            waiting = leads[row]
        if "label" in rows[row]:
            out.append(raw)
            continue
        if waiting is not None:
            if locked:
                raise Untold("This build loads and stores under a lock of the processor (ldxr, stxr), and nothing may be counted in between.")
            if counting:
                put(_count(waiting))
            waiting = None
        text = rows[row]["text"]
        op, _, args = text.partition("\t")
        goal = args.strip()
        exclusive = arm64.EXCLUSIVE.match(op)
        if counting and deep_ and not locked:
            if op in ("bl", "b") and goal.startswith("_") and goal[1:] in memory.LIBRARY:
                sites.append((0, memory.LIBRARY[goal[1:]]))
                put(_enter(len(sites) - 1))
            else:
                m = arm64.address(op, arm64.split(args))
                if m and not (exclusive and op.startswith("st")):
                    setup = memory._address(m)
                    if setup is None:
                        if "GOT" not in (m.offset or ""):
                            unseen.append(row)
                    else:
                        sites.append((m.size, {"r": 1, "w": 2, "rw": 3}[m.does]))
                        put(_enter(len(sites) - 1, setup))
        if exclusive or op == "clrex":
            locked = bool(exclusive) and op.startswith("ld")
        if row in jump:
            if op == "b":
                put(passing(jump[row]))
            else:
                label = f"Lrl_stop_{len(stubs)}"
                stubs.append((label, goal.split(",")[-1].strip(), jump[row]))
                raw = raw.replace(stubs[-1][1], label)
        out.append(raw)
    text = "\n".join(out) + "\n"
    if stubs:
        tail = ["\t.section\t__TEXT,__text,regular,pure_instructions", "\t.p2align\t2"]
        for label, goal, region in stubs:
            tail += [label + ":", *("\t" + x for x in passing(region)), f"\tb\t{goal}"]
        cut = text.rfind(".subsections_via_symbols")          # the stops belong to the function, so nothing may put them apart from it
        text = text.replace(".subsections_via_symbols", "") + "\n".join(tail) + "\n" if cut >= 0 else text + "\n".join(tail) + "\n"
    return text, every, sites, unseen


def _build(tmp, built, p, asm, config, lang, compiler):
    cmd, tflags, tool, _ = core._base(compiler, built["target"], lang)
    clang = next((k for k in (compiler, "clang", "apple-clang") if core.tools()["compilers"].get(k, {}).get("kind") == "clang"), None)
    if not clang:
        raise core.Refused("Running needs Clang. Install Apple's command line tools: xcode-select --install.")
    own = "c" if p.get("call") else lang
    host = core._base(clang, built["target"], own)[0]
    clean = lambda c: [x for x in c if x not in ("-x", "c++", "-Drestrict=__restrict")]  # noqa: E731
    main = core._main(p, "kernel")
    main, n = re.subn(r"(\brun\([^;]*?), call, ", r"\1, rl_through, ", main)
    if n != 1:
        raise core.Refused("The harness has changed, and the roofline doesn't know how to call the function any more.")
    link = 'extern "C" ' if own == "c++" else ""
    main = main.replace("int main(", f"{link}void rl_call(void (*)(size_t), size_t);\nstatic void rl_through(size_t n) {{ rl_call(call, n); }}\nint main(", 1)
    ext = "cpp" if own == "c++" else "c"
    for name, body in (("kernel.s", asm), ("config.h", config), (f"main.{ext}", main), ("count.c", (HERE / "count.c").read_text())):
        Path(tmp, name).write_text(body)
    shutil.copy(ROOT / "cpu/harness.h", tmp)
    if p.get("call"):
        shutil.copy(ROOT / "calls/shared.h", tmp)
    libs = []
    if lang == "c++":
        libs = [core._call([cmd[0], "-print-file-name=libstdc++.dylib"], "/", 10)[1].strip()] if tool["kind"] != "clang" else ["-lc++"]
    c_host = core._base(clang, built["target"], "c")[0]
    for step in ([*clean(cmd), *tflags, "-c", "kernel.s", "-o", "kernel.o"], [*host, "-O2", "-w", "-c", f"main.{ext}", "-o", "main.o"],
                 [*c_host, "-O2", "-w", "-c", "count.c", "-o", "count.o"], [*clean(host), "kernel.o", "main.o", "count.o", *libs, "-o", "bench_kernel"]):
        code, _, err = core._call(step, tmp, 60)
        if code != 0:
            said = [x for x in err.splitlines() if "error" in x or "Undefined" in x or "referenced from" in x] or err.strip().splitlines() or ["the build failed"]
            raise core.Refused(f"The counting build failed: {said[0].strip()[:300]}")


# ---------------------------------------------------------------- the levels below L1

def levels():
    """[{"id": "l2", "name", "sets", "ways", "line", "above": what they are the way out of}] of the chip here, for a performance core, and what they rest on."""
    spec = importlib.util.spec_from_file_location("cache_chips", ROOT / "cache/chips.py")
    chips = sys.modules.get("cache_chips")
    if not chips:
        chips = sys.modules["cache_chips"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(chips)
    spec = importlib.util.spec_from_file_location("cache_model", ROOT / "cache/model.py")
    model = sys.modules.get("cache_model")
    if not model:
        model = sys.modules["cache_model"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(model)
    box, out = core.machine(), []
    name = chips.here(box["cpu"])
    if name:
        chip = chips.load(name)
        at = {x["id"]: x for x in chip["memory"]}
        level = at.get(next(iter((chip.get("start") or {}).values()), None))
        while level and level.get("kind") == "cache":
            s = model.shape(level)
            if not s:
                break
            out.append({"name": level["name"], "sets": s["sets"], "ways": s["ways"], "line": s["line"], "guessed": s["guessed"]})
            level = at.get(level.get("next"))
    if not out:
        line = box["line"]
        out = [{"name": n, "sets": 1, "ways": box[k] // line, "line": line, "guessed": True} for n, k in (("L1 data", "l1d"), ("L2", "l2"))]
    return out


# ---------------------------------------------------------------- one call

def _did(did, every, rows):
    """What a stretch of the run did: operations by kind, instructions, whole-number arithmetic, bytes, calls out."""
    ops, count, whole, calls, load, store, br, bw = Counter(), 0, 0, Counter(), 0, 0, 0, 0
    turns, beside = Counter(), 0
    for k, n in did["blocks"].items():
        a, b = every[int(k)]
        for r in rows[a:b]:
            if "text" not in r:
                continue
            count += n
            what = r.get("what")
            if what is None:
                op = arm64.decode(r["text"])
                goal = r["text"].partition("\t")[2].strip()
                what = r["what"] = (arm_ops.ops(r["text"]), arm_ops.whole_number(op), goal if r["op"] in ("bl", "blr") else None,
                                    (op.mem.size, op.mem.does) if op.mem else None, arm_ops.beside(op, r["text"]))
            if what[0]:
                ops[".".join(what[0][:3])] += n * what[0][3]
                turns[".".join(what[0][:3])] += n
            whole += n if what[1] else 0
            beside += n if what[4] else 0
            if what[2]:
                calls[what[2]] += n
            if what[3]:
                size, does = what[3]
                if "r" in does:
                    load, br = load + n, br + n * size
                if "w" in does:
                    store, bw = store + n, bw + n * size
    return {"ops": dict(ops), "turns": dict(turns), "instructions": count, "whole": whole, "beside": beside, "calls": dict(calls), "loads": load, "stores": store, "read": br, "written": bw}


def _point(ident, name, line, did, seconds, cycles, sim, own, kind, lib, other=None):
    """A point as FORMAT.md has it."""
    bytes_ = {"l1": {"read": max(did["read"], sim["read"]) if sim else did["read"], "written": max(did["written"], sim["written"]) if sim else did["written"], "source": "counted"}}
    if sim:
        for k, (into, back, fill), (into2, back2, _) in zip(own, sim["levels"], (other or sim)["levels"]):
            bytes_[k] = {"read": into, "written": back, "fetched_for_stores": fill, "source": "modelled"}
            if into + back != into2 + back2:                # the rule for what is dropped isn't known, and it matters here
                bytes_[k]["range"] = sorted((into + back, into2 + back2))
    else:
        for k in own:
            bytes_[k] = {"read": None, "written": None, "source": "unknown"}
    return {"id": ident, "name": name, "line": line, "seconds": seconds, "cycles": cycles, "time": kind, "ops": did["ops"], "turns": did["turns"], "ops_source": "counted", "loads": did["loads"], "stores": did["stores"],
            "instructions": did["instructions"], "whole_number": did["whole"], "beside": did["beside"], "bytes": bytes_, "calls": lib}


def _run(tmp, n, given, args, seconds):
    with core.MEASURE:
        core._execute(tmp, "kernel", [*args, *given], seconds)
    return json.loads(Path(tmp, "roof.json").read_text())


def points(source, function=None, lang="c", compiler="clang", flags="-O3", n=None, target="arm-native", timed=True):
    """{"points", "log", "time", "n", ...}: one call of the function, and each of its loops."""
    goal = core.TARGETS.get(target)
    if not goal or goal["arch"] != "arm64" or not core.on_this_mac(target):
        raise Untold("The roofline counts what an ARM build does on this Mac's own cores. Leave the target out, or choose This Mac.")
    p = core.plan(source, lang, function, target)
    n = int(n or p["n"]) if p.get("scaled", True) else 1
    given = core._given(p, n)
    built = deep.listing(source, function, compiler, target, flags, lang, plan=p, whole=True)
    rows, f = built["rows"], built["function"]
    called = bool(p.get("call"))
    text = p.get("source", source) if called else source
    skip = {i for g in built["functions"] if g["name"].startswith("em_") for i in range(g["start"], g["end"])} if called else set()
    goals = [r["text"].partition("\t")[2].strip() for i, r in enumerate(rows) if "text" in r and r["op"] in ("bl", "b") and i not in skip]
    threads = any(g in memory.WRAPPED for g in goals)
    own_names = {g["name"] for g in built["functions"]}
    notes = []

    # which loops: the outermost ones, or, when a single loop goes round several, those
    tree = [x for x in source_loops(text) if any(r.get("line") and x["line"] <= r["line"] <= x["end"] for r in rows[f["start"]:f["end"]])]
    around = []
    scopes = [tree]
    while len(scopes[-1]) == 1 and scopes[-1][0]["loops"]:
        around.append(scopes[-1][0])
        scopes.append(scopes[-1][0]["loops"])
    several = [s for s in scopes if 1 < len(s) <= MOST_REGIONS]
    cache = levels()
    base = core.run(source, target, compiler, flags, lang, n, function=function) if timed else None
    whole_ns, whole_cycles = (base["ns"], base["cycles"]) if base else (None, None)
    loops = several[0] if several and not threads else []

    def attempt(loops):
        place, mixed = regions(built, loops) if loops else ([None] * len(rows), [])
        got = {}
        for build in ("lru", "drawn", "time") if loops and timed else ("lru", "drawn"):
            counting = build != "time"
            if build == "drawn" and (threads or not any(did["levels"][0][0] + did["levels"][0][2] for did in (r["did"] for r in got["lru"]["regions"]))):
                continue                                    # nothing was ever dropped that mattered
            asm, every, sites, unseen = instrument(built, skip, place, counting, not threads)
            config = (f"#include <stdint.h>\n#define COUNTING {int(counting)}\n#define DRAWN {int(build == 'drawn')}\n#define NBLOCKS {max(1, len(every))}\n#define NREGIONS {len(loops) + 1}\n#define SECONDS {SECONDS}\n#define LINE {cache[0]['line']}ull\n"
                      f"#define NLEVELS {len(cache)}\n#define SHAPES {{{', '.join('{%d,%d}' % (c['sets'], c['ways']) for c in cache)}}}\ntypedef struct {{ int size, kind; }} Site;\n"
                      )
            with tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
                _build(tmp, built, p, asm + ("" if not counting else _table(sites)), config, lang, compiler)
                try:
                    got[build] = _run(tmp, n, given, ["dump", n, 1, 1, "kernel.bin"] if counting else ["time", n, 9, 300, "-"], SECONDS + 25 if counting else 25)
                except core.Refused as err:
                    if "too long" in str(err):
                        raise Untold(f"Counting two calls took over {SECONDS} seconds, so it was stopped. Choose a smaller n, or a smaller piece of the program.") from None
                    raise
            if counting:
                got["blocks"], got["unseen"] = every, unseen
        return got, mixed
    got, mixed = attempt(loops)
    if loops and timed and got["time"]["steps"] * MARK > 0.05 * whole_ns:
        notes.append(f"The loops inside line {around[-1]['line'] if around else loops[0]['line']} are entered {got['time']['steps']:,} times a call, too often to time each without slowing them. They are one point here.")
        loops = []
        got, mixed = attempt(loops)
    every, run = got["blocks"], got["lru"]
    below = ["l2", "l3", "l4"][:len(cache) - 1] + ["mem"]
    sims = None if threads else [r["did"] for r in run["regions"]]
    others = [r["did"] for r in got["drawn"]["regions"]] if "drawn" in got else sims
    dids = [_did(r["did"], every, rows) for r in run["regions"]]

    def outside(calls):
        """Functions whose inside isn't counted."""
        return {k.lstrip("_"): v for k, v in calls.items() if k.startswith("_") and k[1:] not in own_names and k[1:] not in memory.LIBRARY and "stack_chk" not in k and not re.match(r"_(_Z|em_)", k) or not k.startswith("_") and v}

    def total(key):
        out = Counter()
        for d in dids:
            out.update(d[key])
        return dict(out)
    whole = {k: total(k) if isinstance(dids[0][k], dict) else sum(d[k] for d in dids) for k in dids[0]}
    together = lambda sims: sims and {"read": sum(s["read"] for s in sims), "written": sum(s["written"] for s in sims), "levels": [[sum(s["levels"][i][j] for s in sims) for j in range(3)] for i in range(len(cache))]}  # noqa: E731
    sim = together(sims)
    label = p.get("function") if called else function or "kernel"
    sec = lambda ns: ns / 1e9 if ns is not None else None  # noqa: E731
    out = [_point("whole", label, f_line(text, label), whole, sec(whole_ns), whole_cycles, sim, below, "measured" if timed else "unknown", outside(whole["calls"]), together(others))]
    if not threads:
        ran = Counter()
        for r in run["regions"]:
            ran.update({int(k): v for k, v in r["did"]["blocks"].items()})
        out[0]["also"] = chains.least(built, every, ran, whole["instructions"], out[0]["calls"], arm_ops.whole_number)
    if loops:
        ticks = [r[0] for r in got["time"]["regions"]] if timed else None
        for k, x in enumerate([None, *loops]):
            share = ticks[k] / max(1, sum(ticks)) if timed else None
            if not dids[k]["instructions"] or x is None and (share or 0) < 0.02:
                continue
            name = "outside its loops" if x is None else f"the loop at line {x['line']}"
            out.append({**_point("outside" if x is None else f"line{x['line']}", name, x and x["line"], dids[k], sec(share * whole_ns) if timed else None, share * whole_cycles if timed else None, sims and sims[k], below,
                                 "measured" if timed else "unknown", outside(dids[k]["calls"]), others and others[k]), "share": share, "entries": run["regions"][k]["entries"], "end": x and x["end"]})
    log = []
    if loops and timed and run["log"] and got["time"]["log"] and not got["time"]["uneven"] and [e["region"] for e in run["log"]] == [e[0] for e in got["time"]["log"]]:
        all_, t = sum(e[1] for e in got["time"]["log"]) or 1, 0.0
        for c, (region, ticks_) in zip(run["log"], got["time"]["log"]):
            span = ticks_ / all_ * whole_ns / 1e9
            did = _did(c["did"], every, rows)
            if did["ops"] or c["did"]["read"] or c["did"]["written"]:
                name = "outside its loops" if not region else f"the loop at line {loops[region - 1]['line']}"
                log.append({**_point("outside" if not region else f"line{loops[region - 1]['line']}", name, None, did, span, None, c["did"], below, "measured", {}), "start": t})
            t += span
    for a in mixed:
        notes.append(f"The compiler made one loop of those at lines {' and '.join(map(str, a))}, so their work can't be told apart. It is put with the larger part.")
    if got["unseen"] and not threads:
        notes.append(f"{len(got['unseen'])} instructions' addresses couldn't be followed, so what they bring from below L1 is missing.")
    if threads:
        notes.append("This function starts threads. Its operations and the bytes its instructions move are counted over all of them; what goes on below L1 isn't known.")
    for q in out[:1]:
        if q["calls"]:
            some = ", ".join(f"{k} ({v:,} times)" for k, v in sorted(q["calls"].items(), key=lambda x: -x[1])[:4])
            notes.append(f"What is done inside these functions of a library isn't counted: {some}.")
    if base:
        notes += base["notes"]
    lines = " ".join(f"{c['name']} {c['sets'] * c['ways'] * c['line'] >> 10:,} KB" + (" (any line anywhere, since its ways aren't known)" if c["guessed"] else f" of {c['ways']} ways") for c in cache)
    return {"points": out, "log": log, "n": n, "ghz": base and base["ghz"], "pcore": base and base["pcore"], "function": label, "command": built["command"], "threads": threads, "notes": notes, "says": base.get("says", "") if base else "", "compiler": compiler, "caches": lines,
            "spread": base and base["spread"], "source": text}


def _table(sites):
    """rl_sites, in the assembly itself: no compiler reads it, however many there are."""
    body = "".join(f"\t.long\t{a}\n\t.long\t{b}\n" for a, b in sites) or "\t.quad\t0\n"
    return "\n\t.section\t__TEXT,__const\n\t.globl\t_rl_sites\n\t.p2align\t3\n_rl_sites:\n" + body


def f_line(text, name):
    m = re.search(rf"\b{re.escape(name or 'kernel')}\s*\([^;{{}}]*\)[^;{{}}]*\{{", core.blank_comments(text))
    return text.count("\n", 0, m.start()) + 1 if m else None
