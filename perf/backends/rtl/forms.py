"""Every form a hardware design and a program on it take, as documents of lower/FORMAT.md: the Verilog, Verilator's tree after each of its passes and
the C++ it writes; and for a program its source, what the compiler made of it, the instructions, and the signals each one drove.

Verilator's trees for one design can be 100 MB, so they are kept packed on disk and a document has those that were asked for. The others are named in
its `missing`, each with its `form` id: none is left out in silence.
"""
from __future__ import annotations

import bisect
import gzip
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import build, design, explain, trace, view

ROOM = 8_000_000                # characters of trees in a document when none is asked for by name
KEEP, SPARE = 4, 8 << 30        # designs whose trees are kept, and the disk space that is never used
BIG = 100_000_000               # bytes of one tree after which no more are written: a flattened GPU's are 500 MB each, for each of 50 passes
VERSION = 1                     # of what is kept on disk
ANYWHERE = re.compile(r" 0x[0-9a-f]+(?=[ @])| <e\d+#?>|@dt=0x[0-9a-f]+@")
PLACE = re.compile(r"\{([a-z]+)(\d+)[a-z]+\}")


def form(id, title, kind, language, made_from, tool, command, text, origin, note=""):
    return {"id": id, "title": title, "kind": kind, "language": language, "from": made_from, "tool": tool, "command": command, "text": text, "origin": origin, "note": note}


def runs_of(found) -> list:
    """[(source line, line)] in order of the second, as pairs, neighbours that came from one line together."""
    out = []
    for a, c in found:
        if out and out[-1][0][0] == a and out[-1][1][1] in (c - 1, c):
            out[-1][1][1] = c
        else:
            out.append([[a, a], [c, c]])
    return out


def keep(path, text):
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=3) as f:
        f.write(text)


def kept(path) -> str:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return f.read()


# ---------------- a design

def lowered(d, target, say=lambda s: print(s, file=sys.stderr, flush=True)) -> Path:
    """The folder with everything Verilator wrote for a design: made once for each version of its source."""
    if not build.fetched(d):
        raise build.Unavailable(f"{d.get('TITLE')}'s source isn't here yet. Get it with: python3 explorer.py rtl setup {d.base}")
    root = build.home() / "lowered"
    here = root / f"{build.plain(d.name)}-{build.digest(d, target)}-{VERSION}"
    if (here / "index.json").exists():
        os.utime(here)
        return here
    with build.held(root / f".{here.name}.lock"):
        if (here / "index.json").exists():
            return here
        say(f"Asking {build.version()} for the tree after each of its passes over {d.get('TITLE')}. This happens once for each version of its source.")
        tmp = Path(tempfile.mkdtemp(prefix=".lowering-", dir=root))
        try:
            write(d, target, tmp)
            shutil.rmtree(here, ignore_errors=True)
            os.replace(tmp, here)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
    build.trim(root, KEEP)
    return here


def write(d, target, into):
    vlt = into / "readable.vlt"
    vlt.write_text(build.readable(d))
    args = build.verilate(d, target, vlt)
    line = " ".join(["verilator", *(a.replace(str(into), "OUT") for a in args)])

    def verilator(*more, watch=None):
        with open(into / "said", "w+") as log:
            p = subprocess.Popen([build.verilator(), *args, *more], stdout=log, stderr=subprocess.STDOUT, cwd=into, start_new_session=True)
            began = time.monotonic()
            try:
                while p.poll() is None:
                    time.sleep(0.05)
                    if watch:
                        if watch(False):
                            return None
                    if time.monotonic() - began > 3600 or shutil.disk_usage(into).free < SPARE:
                        raise build.Failed("Writing out the trees was stopped: it took over an hour, or left less than 8 GB of disk.")
            finally:
                if p.poll() is None:                                    # `verilator` is a script that starts the real one: stop both
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
            if watch:
                watch(True)
            log.seek(0)
            said = log.read()
        if p.returncode:
            raise build.Failed("Verilator could not write out the design:\n" + "\n".join([s for s in said.splitlines() if "%Error" in s][:8] or said.splitlines()[-8:]))
        return said
    verilator("--json-only", "-Mdir", str(into / "meta"))
    files = json.loads(next((into / "meta").glob("*.tree.meta.json")).read_text())["files"]
    shutil.rmtree(into / "meta")
    letters = {k: v["realpath"] for k, v in files.items() if not v["filename"].startswith("<") and Path(v["realpath"]).suffix != ".vlt"}
    done, last, big = [], {"digest": None}, []

    def pack(final):
        """Take each finished tree off the disk as it comes, without what differs from run to run, and keep it only if the pass changed something.
        True when they have become too big to go on."""
        there = sorted((into / "cc").glob("*.tree")) if (into / "cc").exists() else []
        for f in there if final else there[:-1]:
            _, number, name = f.stem.split("_", 2)
            if f.stat().st_size > BIG:
                big.append(name)
                return True
            text = ANYWHERE.sub("", f.read_text(errors="replace").split("\n", 1)[1])
            f.unlink()
            same = (digest := hashlib.sha256(text.encode()).hexdigest()) == last["digest"]
            last["digest"] = digest
            if text.strip() and not same:
                keep(into / f"tree-{number}.gz", text)
            done.append({"number": int(number), "name": name, "changed": not same, "lines": text.count("\n"), "size": len(text)})
        return bool(not final and there and there[-1].stat().st_size > BIG)
    if verilator("--cc", "-Mdir", str(into / "cc"), "--dumpi-tree", "9", "--stats", watch=pack) is None or big:
        shutil.rmtree(into / "cc")
        verilator("--cc", "-Mdir", str(into / "cc"), "--stats")
    took = [(m[2], float(m[3])) for m in re.finditer(r"Stage, Elapsed time \(sec\), (\d+)_(\S+)\s+([\d.]+)", next((into / "cc").glob("*__stats.txt")).read_text())]
    # Verilator times more passes than it writes trees for: those in between are named with the next tree
    passes, at = [], 0
    for t in done:
        i = next((i for i in range(at, len(took)) if took[i][0] == t["name"]), None)
        if i is not None:
            t["seconds"], t["with"], at = took[i][1], [n for n, _ in took[at:i]], i + 1
        passes.append({"seconds": None, "with": [], **t})
    unwritten = [n for n, _ in took[at:]] if len(took) - at > 5 else []
    verilator("--cc", "-Mdir", str(into / "located"), "--decorations", "node")
    cpp = []
    for f in sorted(p for p in (into / "cc").iterdir() if p.suffix in (".cpp", ".h")):
        text = f.read_text(errors="replace")
        spots = located(text, (into / "located" / f.name).read_text(errors="replace"))
        keep(into / f"cpp-{f.name}.gz", text)
        cpp.append({"name": f.name, "lines": text.count("\n"), "size": len(text), "spots": spots})
    shutil.rmtree(into / "cc")
    shutil.rmtree(into / "located")
    got = subprocess.run([build.verilator(), "-E", *args], capture_output=True, text=True, cwd=into, timeout=600)
    if got.returncode:
        raise build.Failed("Verilator could not preprocess the design:\n" + got.stderr[-500:])
    keep(into / "expanded.gz", got.stdout)
    (into / "said").unlink()
    (into / "index.json").write_text(json.dumps({"files": letters, "passes": passes, "unwritten": unwritten, "cpp": cpp, "command": line, "tool": build.version()}))


def located(text, marked) -> list | None:
    """Which source line each line of C++ is from: [[file, line, C++ line]]. Verilator can write the same C++ with a location before each part; the two
    are the same but for spaces, so a place in one is a place in the other. None when they are not the same, rather than a guess."""
    spots, clean, at, count = [], [], 0, 0
    for m in re.finditer(r"/\*(/[^*:]+):(\d+) 0x[0-9a-f]+\*/", marked):
        piece = re.sub(r"\s+", "", marked[at:m.start()])
        clean.append(piece)
        count += len(piece)
        spots.append((count, m[1], int(m[2])))
        at = m.end()
    clean.append(marked[at:])
    unmarked = re.sub(r"/\*<[^>*]*>:?\d* 0x[0-9a-f]+\*/|\s+", "", "".join(clean))
    if unmarked != re.sub(r"\s+", "", text):
        return None
    ends, total = [], 0
    for s in text.split("\n"):
        total += len(re.sub(r"\s+", "", s))
        ends.append(total)
    out = {(file, line, bisect.bisect_right(ends, count) + 1): None for count, file, line in spots if count < total}
    return [list(x) for x in out]


def names_of(files) -> dict:
    """A short id for each path: its name, with as much of its folder as tells it from the others."""
    out = {}
    for f in files:
        parts, n = Path(f).parts, 1
        while any(o != f and Path(o).parts[-n:] == parts[-n:] for o in files) and n < len(parts):
            n += 1
        out[f] = "/".join(parts[-n:])
    return out


def hardware(name, target=None, only=(), room=ROOM) -> dict:
    """A design's document. `only` names the forms wanted besides the Verilog, or is ("all",). With none, as many trees as there is room for, spread out."""
    d = design.load(name)
    target = target or next(iter(d.get("TARGETS")))
    if target not in d.get("TARGETS"):
        raise LookupError(f"{d.get('TITLE')} has no target {target}. It has: {', '.join(d.get('TARGETS'))}.")
    here = lowered(d, target)
    index = json.loads((here / "index.json").read_text())
    files, tool, command = index["files"], index["tool"], index["command"]
    top = str(next((f for f in d.source_files() if re.search(rf"^\s*module\s+{re.escape(d.get('TOP'))}\b", f.read_text(errors="replace"), re.M)), d.source_files()[0]).resolve())
    order = sorted(files.values(), key=lambda f: (f != top, f))
    short = names_of(order)
    said = "Its hardware design language source." if len(order) == 1 else f"One of the {len(order)} files the design is made of."
    forms = [form(short[f], short[f], "source", "systemverilog", None, "", "", t, "emitted", said) for f in order if (t := Path(f).read_text(errors="replace")).strip()]
    here_ids = {f["id"] for f in forms}
    changed = [p for p in index["passes"] if p["changed"]]
    every = [("expanded", "After the preprocessor", 0)] + [(f"tree-{p['number']:03d}-{p['name']}", f"Verilator's tree after {p['name']}", p["size"]) for p in changed] \
        + [(f"cpp-{c['name']}", c["name"], c["size"]) for c in index["cpp"]]
    known = [i for i, _, _ in every]
    if unknown := [i for i in only if i not in known and i != "all" and i not in here_ids]:
        raise LookupError(f"There is no form {', '.join(unknown)}. There are: {', '.join([*(f['id'] for f in forms), *known])}.")
    if "all" in only:
        want = set(known)
    elif only:
        want = set(only)
    else:
        want, left = {"expanded"}, room
        trees, cpp = every[1:1 + len(changed)], every[1 + len(changed):]
        halves = [trees[-1:], trees[:1], *(trees[len(trees) // k::len(trees) // k * 2 or 1] for k in (2, 4, 8, 16, 32, 64) if len(trees) >= k)]     # spread out over the passes
        for i, _, size in [*cpp, *(t for h in halves for t in h)]:
            if size <= left and i not in want:
                want.add(i)
                left -= size
    links, before = [], forms[0]["id"]

    def link(to, spots):
        by = {}
        for f, a, c in spots:
            by.setdefault(f, []).append((a, c))
        for f, found in by.items():
            if short.get(f) in here_ids:
                n = len(text_of[short[f]])
                if pairs := runs_of([(a, c) for a, c in found if 1 <= a <= n]):
                    links.append({"from": short[f], "to": to, "origin": "rebuilt", "pairs": pairs})
    text_of = {f["id"]: f["text"].splitlines() for f in forms}
    if "expanded" in want:
        text = kept(here / "expanded.gz")
        forms.append(form("expanded", "After the preprocessor", "expanded", "systemverilog", before, tool, command.replace("verilator", "verilator -E", 1), text, "rebuilt",
                          "Every file put together, with macros and `include written out."))
        link("expanded", [(os.path.realpath(f), a, c) for f, a, c in marked_lines(text, r'^`line (\d+) "([^"]*)"')])
        before = "expanded"
    steps, tree = [], before
    for p in index["passes"]:
        i = f"tree-{p['number']:03d}-{p['name']}"
        if p["changed"] and i in want:
            text = kept(here / f"tree-{p['number']:03d}.gz")
            also = f" It also has the work of {', '.join(p['with'])}, which Verilator doesn't write out by themselves." if p["with"] else ""
            forms.append(form(i, f"Verilator's tree after {p['name']}", "tree", "verilator-tree", tree, tool, command + " --cc --dumpi-tree 9", text, "rebuilt",
                              "Each line is one part of the design; {e12ab} is file, line and column. Memory addresses and edit numbers are left out: they differ from run to run." + also))
            lines = [(files.get(m[1]), int(m[2]), n) for n, s in enumerate(text.splitlines(), 1) if (m := PLACE.search(s))]
            link(i, [x for x in lines if x[0]])
            tree = i
        if tree != before or i in want:
            steps.append({"form": tree, "name": p["name"], "changed": p["changed"], "before": None, "after": None, "seconds": p["seconds"]})
    for c in index["cpp"]:
        i = f"cpp-{c['name']}"
        if i in want:
            forms.append(form(i, c["name"], "expanded", "cpp", tree, tool, command + " --cc", kept(here / f"cpp-{c['name']}.gz"), "rebuilt",
                              "The program that imitates the design. It is what runs here; it is not what a chip is made from."
                              + ("" if c["spots"] is not None else " Its source lines could not be told with certainty, so it has no links.")))
            link(i, c["spots"] or [])
    ask = f"python3 explorer.py rtl forms {d.name} --target {target} --form "
    missing = [{"title": t, "why": f"Left out of this document for its size: {size / 1e6:.1f} MB.", "how": ask + i, "form": i} for i, t, size in every if i not in want]
    missing += [{"title": f"Verilator's tree after {n}", "how": command + " --cc --dumpi-tree 9, with tens of GB of disk to spare.",
                 "why": f"The trees of this design pass {BIG // 1_000_000} MB each at this point, so they were not written out. Whether this pass changed anything isn't known."}
                for n in index["unwritten"]]
    return {"format": 1, "target": {"name": d.get("TARGETS")[target]["name"], "detail": f"a simulator, by {tool}"},
            "subject": {"file": top, "function": d.get("TOP"), "digest": hashlib.sha256("".join(f["text"] for f in forms if f["kind"] == "source").encode()).hexdigest()},
            "forms": forms, "steps": steps, "links": links, "missing": missing + NOT_HERE}


NOT_HERE = [
    {"title": "Gates", "why": "This document stops at the simulator's program. Turning a design into gates is a stage of the chip design suite, and needs Yosys.",
     "how": "python3 explorer.py chip gates FOLDER, for a folder with the design's files. Yosys reads only a part of SystemVerilog, so a large design such as Vortex may need more preparation."},
    {"title": "Standard cells, placement and wires", "why": "They need gates first, a factory's cell library and a layout tool. Area, clock speed and power come only from there.",
     "how": "python3 explorer.py chip stages says which of these stages work on this computer."}]


def marked_lines(text, marker) -> list:
    """[(file, its line, line here)] for a preprocessor's output, by its own line markers."""
    out, file, at, marker = [], None, 0, re.compile(marker)
    for n, s in enumerate(text.splitlines(), 1):
        if m := marker.match(s):
            at, file = int(m[1]), m[2]
        else:
            if file and s.strip():
                out.append((file, at, n))
            at += 1
    return out


# ---------------- a program on a design

def program(path, target=None, function=None, only=()) -> dict:
    """What became of a program: whatever the design's own `forms` says about its compiler, the instructions, and the signals each one drove in a run."""
    note = explain.run(path, function, target)
    d = design.load(note["design"])
    lines = note["source"].splitlines()
    forms = [form("source", note["name"], "source", d.get("LANGUAGE", "text"), None, "", "", note["source"], "emitted", "As you wrote it.")]
    steps, links, missing = [], [], []
    if hasattr(d.module, "forms"):
        more = d.ready().forms(note["file"], note["function"])
        forms += [form(**f) for f in more["forms"]]
        steps, links, missing = more["steps"], more["links"], more["missing"]
    rows = note["rows"]
    word = d.get("ROW", "instruction")
    last = forms[-1]["id"]
    forms.append(form("instructions", f"{word.capitalize()}s", "machine_code", d.get("ASSEMBLY", "text"), last, d.get("TITLE"), "",
                      "\n".join(f"{r['pc']:#07x}  {r['text']}" for r in rows) + "\n", "decoded" if hasattr(d.module, "forms") else "emitted", "What was put in the design's memory and ran."))
    links.append({"from": "source", "to": "instructions", "origin": "emitted", "pairs": runs_of([(r["line"], i) for i, r in enumerate(rows, 1) if r["line"] and r["line"] <= len(lines)])})
    text, pairs = signals(note, d)
    how = f"python3 explorer.py rtl signals {note['id']} FROM TO"
    if text:
        forms.append(form("signals", "What each one drove", "circuit", "text", "instructions", build.version(), how, text, "recorded",
                          f"The first time each {word} went through the design in the run, simulated: its stages, each with the signals that say so, and its waits."))
        links.append({"from": "instructions", "to": "signals", "origin": "recorded", "pairs": pairs})
    ids = {f["id"] for f in forms}
    if only and (unknown := [i for i in only if i not in ids and i != "all"]):
        raise LookupError(f"There is no form {', '.join(unknown)}. There are: {', '.join(f['id'] for f in forms)}.")
    missing.append({"title": "The hardware itself", "why": "It is a document of its own: the same for every program.", "how": f"python3 explorer.py rtl forms {d.name}"})
    return {"format": 1, "target": {"name": d.get("TARGETS")[note["target"]]["name"], "detail": "simulated, exact for this design; not a chip"},
            "subject": {"file": note["file"], "function": note["function"], "digest": note["digest"]}, "forms": forms, "steps": steps, "links": [k for k in links if k["pairs"]], "missing": missing}


def signals(note, d) -> tuple:
    """(text, pairs of instruction line and lines here): the way of each instruction's first run through the design, with the signals of each step."""
    whole = explain.accounted(note)
    numbers, first, times = {r["pc"]: i for i, r in enumerate(note["rows"], 1)}, {}, {}
    for u in whole.issuers:
        for _, _, pc, _ in u["issues"]:
            times[pc] = times.get(pc, 0) + 1
    for r in whole.rows:
        if r["pc"] in numbers and any(last for _, last in r["marks"].values()):
            first.setdefault(r["pc"], r)
    if not first:
        return "", []
    stages = [(at, t) for t in d.get("STAGES") for at in d.places(t["at"], t["tag"])]
    code = [(t["name"], t.get("after", 0), eval("lambda v: " + d.code(t["at"], at), dict(design.CALLS)), eval("lambda v: " + d.code(t["tag"], at), dict(design.CALLS)),  # noqa: S307
             used(d, f"{t['at']} {t['tag']}", at)) for at, t in stages]
    cycles = sorted({n - after for r in first.values() for name, (n, _) in r["marks"].items() for s, after, *_ in code if s == name}
                    | {w[0] for r in first.values() for w in r["waits"]})
    state, i, e, v = {}, 0, trace.entries(explain.record_file(note)), [0] * len(d.sites)
    for n in cycles:                                                    # the signals in each of those cycles, in one reading
        while i < len(e) and e[i] <= n:
            ident, word = e[i + 1] & 0xFFFF, e[i + 1] >> 16
            v[ident] = v[ident] & ~(0xFFFFFFFF << 32 * word) | e[i + 2] << 32 * word
            i += 3
        state[n] = list(v)

    def shown(n, names):
        return " ".join(f"{s}={x if (x := state[n][d.ids[s]]) < 10 else hex(x)}" for s in names)
    out, pairs = [], []
    issue = d.get("ISSUE")
    for pc, r in sorted(first.items(), key=lambda x: numbers[x[0]]):
        start, u = len(out) + 1, whole.issuers[r["issuer"]]
        row = note["rows"][numbers[pc] - 1]
        out.append(f"{pc:#07x}  {row['text']}    {u['unit']}, the first of {times.get(pc, 0)}")
        steps = []
        for k, (name, (n, _)) in enumerate(r["marks"].items()):
            names = next((s for stage, after, at, tag, s in code if stage == name and n - after in state and at(state[n - after]) and tag(state[n - after]) == r["tag"]), ())
            after = next((after for stage, after, *_, s in code if stage == name and s == names), 0)
            steps.append((n, k, f"  {n:>8}  {name:<11} {shown(n - after, names) if names else ''}"))
        for lo, hi, group, rule, _ in r["waits"]:
            got = view.named(d, u, group, rule)
            steps.append((lo, 99, f"  {lo:>8}  waits {hi - lo:<5} {got['detail']}: {shown(lo, [s for s in got['signals'] if not d.sites[d.ids[s]]['window']])}"))
        out += [s.rstrip() for _, _, s in sorted(steps)]
        pairs.append([[numbers[pc], numbers[pc]], [start, len(out)]])
        out.append("")
    return "\n".join(out), pairs


def used(d, text, at) -> list:
    return [w for w in dict.fromkeys(re.findall(r"[A-Za-z_]\w*(?:\[\w+\])*", design.fill(text, at))) if w in d.ids]
