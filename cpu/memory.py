"""The memory map: every load and store of one call, by address and in order.

How it is exact. The compiler's own assembly gets one call added before each load and store, with the address that instruction is about to use.
So these are the machine instructions of the build in the listing, with their real registers, run natively. Nothing is sampled.
Addresses, strides, lines, pages and reuse distances are MEASURED (counted). Which cache would hold a line is MODELLED from its reuse distance.
"""
from __future__ import annotations

import array
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import arm64
import core
import deep

HERE = Path(__file__).resolve().parent
WINDOW = 4096                       # single accesses shown one by one: memtrace.h has room for these
MARKS = 1 << 20                     # marks at branches kept, one or two each
SECONDS = 15                        # recording stops after this long, and the view says so
BIG = 64 << 20                      # the most data one traced call may have
REGIONS = {core.MOST: "the stack", core.MOST + 1: "a constant or a global", core.MOST + 2: "outside the buffers", core.MOST + 3: "other memory"}
LIBRARY = {"memcpy": 4, "memmove": 4, "memset": 5, "bzero": 6, "_memcpy_chk": 4, "_memmove_chk": 4, "_memset_chk": 5}
WRAPPED = {"_pthread_create": "_mt_pthread_create", "_pthread_join": "_mt_pthread_join", "_dispatch_apply": "_mt_dispatch_apply", "__ZNSt3__16thread4joinEv": "_mt_std_join"}
RULE = "Every load and store of the kernel's own instructions in one call, none sampled. What library functions do inside isn't seen, except memcpy, memmove, memset and bzero, counted as one access a line."


# ---------------------------------------------------------------- a call before every access

def _row_of(asm, rows):
    """Which listing row each line of the assembly is: the rows are the same instructions in the same order."""
    at, k = {}, 0
    for i, raw in enumerate(asm.splitlines()):
        s = re.split(r"\s+;\s|\s+//\s", raw.split("\t;", 1)[0], maxsplit=1)[0].rstrip()
        bare = s.strip()
        if k == len(rows) or not bare or bare.startswith((";", "//", "#")):
            continue
        if "label" in rows[k]:
            if re.match(rf'^"?{re.escape(rows[k]["label"])}"?:', s):
                at[i], k = k, k + 1
            continue
        op, _, args = bare.partition("\t") if "\t" in bare else bare.partition(" ")
        if op + ("\t" + args.strip() if args.strip() else "") == rows[k]["text"]:
            at[i], k = k, k + 1
    if k != len(rows):
        raise core.Refused("The listing and the assembly don't line up, so the memory map can't tell which instruction is which.")
    return at


def _address(m):
    """Instructions that leave the address in x16, using only x16 and x17, which are saved before and are read before they are written."""
    if not m.base:
        return None
    base, out, index = m.base, [], m.index
    far = arm64.number(m.offset) if m.offset else 0
    if base in ("sp", "wsp"):
        if index:
            goal = "x17" if arm64.regs(index) == ("x16",) else "x16"
            out = [f"add {goal}, sp, #{FRAME}", f"add x16, {goal}, {index}" + (f", {m.extend}" if m.extend else "")]
            return out
        base, out = "x16", [f"add x16, sp, #{FRAME}"]
    if index:
        return [f"add x16, {base}, {index}" + (f", {m.extend}" if m.extend else "")]
    if far is None:
        return [*out, f"add x16, {base}, {m.offset}"] if "@" in m.offset and "GOT" not in m.offset else None
    how, far = ("add", far) if far >= 0 else ("sub", -far)
    if far >= 1 << 24:
        return None
    out.append(f"{how} x16, {base}, #{far & 4095}")
    if far >> 12:
        out.append(f"{how} x16, x16, #{far >> 12}, lsl #12")
    return out


FRAME = 160                         # past the 128 bytes below the stack pointer that a function may be using


def instrument(built, skip=(), path=False):
    """The assembly with its calls (none in the rows of `skip`), the sites they name, and the rows no address could be had for. `path`: also one before each branch and one where it falls through."""
    rows, sites, unseen, out = built["rows"], [], [], []
    at = _row_of(built["asm"], rows)
    ends = {x["end"]: x["start"] for x in built["loops"]}
    locked = False                                          # between a load-exclusive and its store nothing may come

    def call(site, setup):
        n = len(sites) - 1
        out.extend("\t" + x for x in ["sub sp, sp, #160", "stp x16, x17, [sp]", "str x30, [sp, #16]", *setup, f"mov w17, #{n & 65535}", *([f"movk w17, #{n >> 16}, lsl #16"] if n >> 16 else []),
                                      "bl _mt_enter", "ldr x30, [sp, #16]", "ldp x16, x17, [sp]", "add sp, sp, #160"])
    for i, raw in enumerate(built["asm"].splitlines()):
        row = at.get(i)
        if raw.strip().startswith(".loh"):
            continue                                        # hints that two instructions are neighbours, which they no longer are
        if row is None or "label" in rows[row] or row in skip:
            out.append(raw)
            continue
        text = rows[row]["text"]
        op, _, args = text.partition("\t")
        goal = args.strip()
        if row in ends and not locked:
            sites.append({"row": row, "size": 0, "kind": 0})
            call(row, [])
        if path and op != "b" and re.match(r"b\.|cbn?z$|tbn?z$|b(eq|ne|cs|hs|cc|lo|mi|pl|vs|vc|hi|ls|ge|lt|gt|le)$", op) and not locked:
            sites.append({"row": row, "size": 0, "kind": 7})
            call(row, [])
            out.append(raw)
            sites.append({"row": row, "size": 0, "kind": 8})
            call(row, [])
            continue
        if op in ("bl", "b") and goal in WRAPPED:
            raw = raw.replace(goal, WRAPPED[goal])
        elif op in ("bl", "b") and goal.startswith("_") and goal[1:] in LIBRARY:
            sites.append({"row": row, "size": 0, "kind": LIBRARY[goal[1:]]})
            call(row, [])
        else:
            m = arm64.address(op, arm64.split(args))
            exclusive = arm64.EXCLUSIVE.match(op)
            if m and exclusive and op.startswith("st"):
                locked = False
            elif m and not locked:
                setup = _address(m)
                if setup is None:
                    if "GOT" not in (m.offset or ""):       # a pointer the linker keeps, not the program's data
                        unseen.append(row)
                else:
                    sites.append({"row": row, "size": m.size, "kind": {"r": 1, "w": 2, "rw": 3}[m.does]})
                    call(row, setup)
                locked = bool(exclusive)
            elif m:
                unseen.append(row)
            elif op == "clrex":
                locked = False
        out.append(raw)
    return "\n".join(out) + "\n", sites, unseen


MT_JOIN = 'extern "C" {\nvoid mt_joined(void);\nvoid mt_cpp_join(void *) __asm("__ZNSt3__16thread4joinEv");\nvoid mt_std_join(void *t) { mt_cpp_join(t); mt_joined(); }\n}\n'


def _mains(p, sites, cpp):
    """main.c, and the one call in the kernel's own language."""
    text = core._main(p, "kernel")
    decl = re.search(r"^void kernel\(.*\);$", text, re.M).group(0)
    call = re.search(r"\{ (kernel\(.*\);) \}", text).group(1)
    table = re.search(r"^static const Param params\[\].*$", text, re.M).group(0)
    k, s = (sum(x["role"] == r for x in p["params"]) for r in ("buffer", "scalar"))
    own = ("#include <stddef.h>\n#include <stdint.h>\n" + decl + ("\nextern \"C\" {" if cpp else "")
           + f"\nvoid mt_call(size_t n, void **buf, const double *scalar_) {{ {call} }}\n"
           + (MT_JOIN.replace('extern "C" {\n', "") if cpp else ""))
    main = (f'#include "harness.h"\n#include "memtrace.h"\nvoid mt_call(size_t, void **, const double *);\nstatic void call(size_t n) {{ mt_call(n, buf, scalar_); }}\n{table}\n'
            f"const Site mt_sites[] = {{ {', '.join('{%d,%d,%d}' % (x['row'], x['size'], x['kind']) for x in sites) or '{0,0,0}'} }};\nconst int mt_nsites = {max(1, len(sites))};\n"
            f"int main(int argc, char **argv) {{ return mt_run(params, {k}, {s}, call, argc, argv); }}\n")
    return main, own


def _record(built, p, sites, asm, lang, compiler, flags, given, raw=0, path=0):
    """Build it and run it in the explorer's sandbox. `raw`: also keep that many accesses in full."""
    cmd, tflags, tool, _ = core._base(compiler, built["target"], lang)
    clang = next((k for k in (compiler, "clang", "apple-clang") if core.tools()["compilers"].get(k, {}).get("kind") == "clang"), None)
    if not clang:
        raise core.Refused("Running needs Clang. Install Apple's command line tools: xcode-select --install.")
    host, plain = core._base(clang, built["target"], "c")[0], [c for c in cmd if c not in ("-x", "c++", "-Drestrict=__restrict", *core.EXTRA) and not c.startswith("-std=")]
    cpp = lang == "c++"
    if p.get("call"):
        import anyfn
        main, own = anyfn.mapped(p, sites), MT_JOIN if cpp else ""
    else:
        main, own = _mains(p, sites, cpp)
    libs = []
    if cpp:
        libs = [core._call([cmd[0], "-print-file-name=libstdc++.dylib"], "/", 10)[1].strip()] if tool["kind"] != "clang" else ["-lc++"]
    with tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
        for name in ("harness.h", "memtrace.h"):
            shutil.copy(HERE / name, tmp)
        if p.get("call"):
            shutil.copy(HERE.parent / "calls/shared.h", tmp)
        ext = "cpp" if cpp else "c"
        Path(tmp, "kernel.s").write_text(asm)
        Path(tmp, "main_kernel.c").write_text(main)
        Path(tmp, f"own.{ext}").write_text(own)
        for step in ([*plain, *tflags, "-c", "kernel.s", "-o", "kernel.o"], [*cmd, "-O1", "-w", "-c", f"own.{ext}", "-o", "own.o"], [*host, "-O2", "-w", f"-DMT_RAW={int(raw)}", f"-DMT_PATH={int(path)}", "-c", "main_kernel.c", "-o", "main.o"],
                     [*host, "kernel.o", "own.o", "main.o", *libs, "-o", "bench_kernel"]):
            code, _, err = core._call(step, tmp, 60)
            if code != 0:
                said = [x for x in err.splitlines() if "error" in x or "Undefined" in x or "referenced from" in x] or err.strip().splitlines() or ["the build failed"]
                raise core.Refused(f"The recording build failed: {said[0].strip()[:300]}")
        with core.MEASURE:                                  # a recording beside a timed run would disturb it
            core._execute(tmp, "kernel", [*given[0], SECONDS, "map.json", *given[1]], SECONDS + 25)
        got = json.loads(Path(tmp, "map.json").read_text())
        if p.get("call"):
            got["blocks"] = Path(tmp, "blocks.txt").read_text()
        if path:
            got["path"] = array.array("I", Path(tmp, "path.bin").read_bytes())
        return got, Path(tmp, "raw.bin").read_bytes() if raw else b""


# ---------------------------------------------------------------- what it says

def trace(source, compiler="clang", target="arm-native", flags="-O3", lang="c", n=None, start=0, count=1000, warm=False, function=None, raw=0, path=False, chip=None):
    """The memory map of one call at size n. `path`: with every branch of the first thread too, as "path": [(row, whether it fell through)], and "path_cut" when there were more. With `raw`, also its first accesses in full, as (map, accesses in the layout of Raw in memtrace.h, the row of each site)."""
    goal = core.TARGETS.get(target)
    if not goal:
        raise core.Refused("Unknown target.")
    if goal["arch"] != "arm64":
        raise core.Refused("The memory map records ARM builds. An x86 build of the same source mostly touches the same places, in steps of its own vector width.")
    if not core.on_this_mac(target):
        raise core.Refused(f"The memory map records a build that this Mac's own core runs, and it can't run one for {goal['label']}. Choose This Mac, or ARMv8.2.")
    p = core.plan(source, lang, function, target)
    n = int(n or p["n"]) if p.get("scaled", True) else 1
    lengths, total = core.counts(p, n)
    if total > BIG:
        raise core.Refused(f"The buffers would take {total >> 20} MB. The memory map takes up to {BIG >> 20} MB: choose a smaller n.")
    built = deep.listing(source, function, compiler, target, flags, lang, plan=p, whole=True)
    skip = {i for f in built["functions"] if f["name"].startswith("em_") for i in range(f["start"], f["end"])} if p.get("call") else ()
    asm, sites, unseen = instrument(built, skip, path)            # not what calls the function
    box = core.machine()
    bits, l1, l2 = box["line"].bit_length() - 1, box["l1d"] // box["line"], box["l2"] // box["line"]
    count = max(1, min(int(count), WINDOW))
    got, every = _record(built, p, sites, asm, lang, compiler, flags, ([n, int(start), count, int(warm), bits, l1, l2], core._given(p, n)), raw, MARKS if path else 0)
    called = p.get("call") and p["function"]
    if called:
        import anyfn
        buffers, lengths = anyfn.blocks(p, got["blocks"])
        says, p = anyfn.said(p, n, chip), {**p, "params": buffers}
    shaped = _shape(got, built, p, n, sites, unseen, box, lengths, warm, called or "kernel")
    if called:
        shaped["says"] = says
    if path:
        shaped["path"], shaped["path_cut"] = [(x >> 1, bool(x & 1)) for x in got["path"]], len(got["path"]) == MARKS or got["cut"]
    return (shaped, every, [x["row"] for x in sites]) if raw else shaped


def _pattern(strides, total, size):
    """In words, how an instruction walks. strides: [[bytes, times]], the commonest first."""
    if total <= 0:
        return {"kind": "once", "text": "once"}
    by, times = strides[0]
    share = times / total
    if share >= 0.9:
        if by == 0:
            return {"kind": "same", "text": "the same place"}
        near = abs(by) <= size
        return {"kind": "next" if near else "stride", "text": (f"the next {abs(by)} bytes" if by > 0 else f"the {abs(by)} bytes before") if abs(by) == size else f"every {abs(by):,} bytes" + (", backwards" if by < 0 else ""), "bytes": by, "share": round(share, 4)}
    top = [s for s in strides[:4] if s[1] / total >= 0.1]
    if sum(s[1] for s in top) / total >= 0.9:
        return {"kind": "mixed", "text": " and ".join(f"{s[0]:+,}" for s in top) + " bytes", "bytes": by, "share": round(share, 4)}
    return {"kind": "scattered", "text": "no fixed step"}


def _merge(threads):
    """One set of numbers an instruction, over the threads. Strides stay each thread's own."""
    out = {}
    for t in threads:
        for s in t["sites"]:
            o = out.setdefault(s["site"], {"count": 0, "reads": 0, "writes": 0, "bytes": 0, "split": 0, "other": 0, "steps": 0, "level": [0] * 4, "region": {}, "strides": {}, "lo": s["lo"], "hi": s["hi"], "first": s["first"], "name": s["name"], "threads": 0})
            for k in ("count", "reads", "writes", "bytes", "split", "other"):
                o[k] += s[k]
            o["threads"] += 1
            o["steps"] += s["count"] - 1
            o["level"] = [a + b for a, b in zip(o["level"], s["level"])]
            o["lo"], o["hi"] = min(o["lo"], s["lo"]), max(o["hi"], s["hi"])
            for r, c in s["region"].items():
                o["region"][int(r)] = o["region"].get(int(r), 0) + c
            for by, c in s["strides"]:
                o["strides"][by] = o["strides"].get(by, 0) + c
    return out


def _shape(got, built, p, n, sites, unseen, box, lengths, warm, function):
    rows, line = built["rows"], box["line"]
    buffers = [x for x in p["params"] if x["role"] == "buffer"]
    names = [b["name"] for b in buffers]

    def region(r, name=""):
        return names[r] if r < len(names) else (name.lstrip("_") or REGIONS[r]) if r == core.MOST + 1 else REGIONS.get(r, "other memory")
    merged, table, loops = _merge(got["threads"]), [], []
    starts = {x["end"]: x for x in built["loops"]}
    for k, s in sorted(merged.items()):
        site = sites[k]
        if site["kind"] == 0:
            x = starts[site["row"]]
            loops.append({"start": x["start"], "end": x["end"], "function": x["function"], "lines": x["lines"], "turns": s["count"]})
            continue
        strides = sorted(([by, c] for by, c in s["strides"].items()), key=lambda x: -x[1])
        where = max(s["region"], key=s["region"].get)
        size = site["size"] or line
        touches = sum(s["level"])
        table.append({"row": site["row"], "line": rows[site["row"]]["line"], "text": rows[site["row"]]["text"], "does": {1: "reads", 2: "writes", 3: "both", 4: "copies", 5: "fills", 6: "fills"}[site["kind"]],
                      "array": region(where, s["name"]), "arrays": {region(r, s["name"]): c for r, c in s["region"].items()}, "size": site["size"] or None, "count": s["count"], "bytes": s["bytes"],
                      "strides": [{"bytes": by, "share": round(c / s["steps"], 4)} for by, c in strides[:4]] if s["steps"] else [], "pattern": _pattern(strides, s["steps"], size) if site["size"] else {"kind": "library", "text": "a run of lines"},
                      "split": s["split"], "touches": touches, "levels": dict(zip(("l1", "l2", "beyond", "first"), s["level"])), "past": s["region"].get(core.MOST + 2, 0)})
    arrays = []
    for i, x in enumerate(got["lines"]):
        last = i == len(names)
        mine = [t for t in table if (not any(a in names for a in t["arrays"]) if last else names[i] in t["arrays"])]
        if last and not x["lines"]:
            continue
        arrays.append({"name": "everything else" if last else names[i], "type": None if last else buffers[i]["type"], "bytes": None if last else lengths[i] * (core.TYPES[buffers[i]["type"]][1] if buffers[i]["type"] else 1),
                       "at": None if last else got["buffers"][i][0], "lines": x["lines"], "pages": x["pages"], "used": x["bytes"], "fetched": x["lines"] * line,
                       "reads": sum(t["count"] for t in mine if t["does"] in ("reads", "both", "copies")), "writes": sum(t["count"] for t in mine if t["does"] != "reads"),
                       "levels": {k: sum(t["levels"][k] for t in mine if t["array"] == ("" if last else names[i]) or last) for k in ("l1", "l2", "beyond", "first")}})
    hist = [sum(t["hist"][b] for t in got["threads"]) for b in range(40)]
    top = max((b for b in range(40) if hist[b]), default=0)
    bins = [{"from": (0 if b == 0 else 1 << (b - 1)), "to": (0 if b == 0 else (1 << b) - 1), "touches": hist[b], "bytes": (0 if b == 0 else 1 << (b - 1)) * line} for b in range(max(top, (box["l2"] // line).bit_length()) + 1)]
    total = {k: sum(t[k] for t in got["threads"]) for k in ("accesses", "touches", "cold")}
    levels = {k: sum(t["levels"][k] for t in table) for k in ("l1", "l2", "beyond", "first")}
    notes = []
    if got["cut"]:
        notes.append(f"Recording stopped after {SECONDS} seconds, at {total['accesses']:,} accesses. The rest of the call isn't in these numbers.")
    for t in table:
        if t["past"]:
            notes.append(f"Line {t['line']}: {t['text'].replace(chr(9), ' ')} used memory outside its buffer {t['past']:,} times.")
    if unseen:
        notes.append(f"{len(unseen)} instructions' addresses couldn't be recorded: rows {', '.join(map(str, unseen[:8]))}.")
    outside = sorted({r["text"].partition("\t")[2].lstrip("_") for r in rows if "text" in r and r["op"] in ("bl", "b") and "stack_chk_fail" not in r["text"] and r["text"].partition("\t")[2].startswith("_")
                      and r["text"].partition("\t")[2] not in WRAPPED and r["text"].partition("\t")[2][1:] not in LIBRARY and r["text"].partition("\t")[2][1:] not in {f["name"] for f in built["functions"]}
                      and not re.match(r"_(_Z|kernel|reference)", r["text"].partition("\t")[2])})
    outside = [x for x in outside if not x.startswith("em_")]      # what fills the arguments, not the function's own
    if outside:
        notes.append(f"What these library functions touch isn't seen: {', '.join(outside[:6])}.")
    several = len(got["threads"]) > 1
    if several:
        notes.append("Recording slows the threads, so how they interleave isn't what a normal run does. Which thread touches which byte doesn't depend on it unless the threads take their work from a shared queue. Memory handed from one thread to the next, or guarded by a lock, counts as shared too: its line moves between cores all the same.")
    sharing = [{**s, "array": names[s["region"]] if s["region"] < len(names) else REGIONS[s["region"]], "offset": (s["line"] * line - got["buffers"][s["region"]][0]) if s["region"] < len(names) else None,
                "kind": "one writes, others read" if s["writers"] < 2 else "same bytes" if s["same_bytes"] else "false sharing"} for s in got["sharing"]]
    sharing.sort(key=lambda s: (s["writers"] < 2, -sum(t["writes"] for t in s["threads"])))
    threads = [{"id": t["id"], "accesses": t["accesses"], "lines": t["lines"], "step": t["width"], "grid": t["grid"], "seen": t["seen"]} for t in got["threads"]]
    system = "macOS, sysctl"
    return {"kind": "measured", "function": function, "command": built["command"], "target": built["target"], "n": n, "warm": bool(warm), "rule": RULE, "cut": got["cut"],
            "machine": {"cpu": box["cpu"], "line": line, "page": 1 << 14, "l1": box["l1d"], "l2": box["l2"]},
            "sources": {"addresses": {"kind": "measured", "source": "one call added before each load and store of the build's own assembly (cpu/memtrace.h)"},
                        "sizes": {"kind": "documented", "source": f"{system}: hw.perflevel0.l1dcachesize, l2cachesize, hw.cachelinesize"},
                        "levels": {"kind": "modelled", "source": "from the reuse distance: a cache that keeps the lines touched last, any line anywhere, no prefetching, each thread alone with all of L2"}},
            "accesses": total["accesses"], "touches": total["touches"], "lines": sum(x["lines"] for x in got["lines"]), "pages": sum(x["pages"] for x in got["lines"]), "levels": levels,
            "arrays": arrays, "rows": table, "loops": loops, "reuse": {"unit": f"other lines of {line} bytes touched in between", "bins": bins, "first": total["cold"], "l1_lines": box["l1d"] // line, "l2_lines": box["l2"] // line},
            "threads": threads, "names": names, "picture": {"time": 256, "rows": 48}, "digest": got["digest"], "sharing": sharing, "shared": got["shared"], "notes": notes}
