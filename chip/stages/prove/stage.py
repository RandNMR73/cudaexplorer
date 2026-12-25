"""Prove: checks every assert, assume and cover of a design, ready-made rules, and whether two versions of a block are the same, with SBY, Yosys and Z3.
rules.py has the ready-made rules, sva.py what is read of SystemVerilog's assertions, proof.py what each answer means."""
from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import time
from pathlib import Path

from chipsuite import Refused, asks, folder, verilator, verilog
from chipsuite.stages import program

from . import equal, hints, route, rules, sva
from .net import HIDDEN, Net
from .proof import Item, Proof
from .solve import Solver
from .trace import EDGE, Run

TITLE = "Prove"
ORDER = 40
TOOL = "Yosys and SBY, with Z3"
SHOWS = "For each property, that it holds in every possible run, or the shortest run that breaks it."
PROVES = "What is called proven holds in every run of any length, for every input that keeps to the assumptions named beside it."
PROVES_NOT = ("What only held for some cycles isn't proven. Nothing is said about what no property asks, about timing, or about X: every signal is 0 or 1 here. It is the design as its reader understood it: Yosys, or Verilator where Yosys can't, "
              "with one clock.")
OPTIONS = {
    "cycles": {"label": "Cycles", "default": 20, "about": "how many cycles after the reset to look at, one by one"},
    "seconds": {"label": "Seconds at most", "default": 120, "about": "the longest all of it may take"},
    "induction": {"label": "Depth of a proof", "default": 8, "about": "how many cycles a proof may lean on"},
    "rules": {"label": "Ready-made rules", "default": "", "about": "ready-made rules, with ; between them: handshake(out_valid, out_ready, out_data)"},
    "against": {"label": "Compare with", "default": "", "about": "a file or folder with another version: are its outputs the same?"},
    "reader": {"label": "Reader", "default": "auto", "values": ["auto", "yosys", "verilator"], "about": "who reads the Verilog: Yosys, and Verilator when Yosys can't"},
    "block": {"label": "Block", "default": "", "about": "the module to look at, when it isn't the top"},
}
WORDS = {"proven": "Proven", "held": "No failure so far", "fails": "Fails", "reached": "Reached", "unreached": "Not reached so far", "never": "Can never happen", "unknown": "Couldn't tell"}
TRY_CYCLES, TRY_SECONDS = 20, 8                                          # how far a suggestion is tried before it is offered, and how long all of them may take
MOST_RECORDINGS = 4                                                     # the RTL views keep 12 in all, and other runs want some
SAID = re.compile(r"^(?:Warning: )?(?P<file>[^\s:][^:\n]*):(?P<line>\d+): (?P<level>ERROR|Warning): (?P<text>.*)", re.M)


def tools():
    return [program("yosys", "brew install yosys"), program("sby", "https://github.com/YosysHQ/sby", ("--version",)), program("z3", "brew install z3"),
            *(t for t in [verilator.tool()] if t.path)]                 # only for what Yosys can't read


def run(job):
    d, o = job.design, settled(job)
    d.check()
    top = o["block"] or d.top
    if not top:
        raise Refused("Say in chip.json which module is the top.")
    try:
        if o["against"]:
            return Versions(job, o, top).go()
        return Properties(job, o, top).go()
    finally:
        shutil.rmtree(job.out / "work", ignore_errors=True)
        shutil.rmtree(job.out / "read", ignore_errors=True)


def settled(job) -> dict:
    """The options, with chip.json's stages.prove where nothing else was asked for. Its rules come on top of those that were asked for."""
    o, own = dict(job.options), dict(job.settings)
    extra = own.pop("rules", [])
    if not isinstance(extra, (list, str)) or isinstance(extra, list) and not all(isinstance(r, str) for r in extra):
        raise Refused("chip.json: stages.prove.rules should be a list of rules, such as \"onehot(grant)\".")
    o["reset_cycles"] = own.pop("reset_cycles", 1)
    for k, v in own.items():
        if k not in OPTIONS:
            raise Refused(f"chip.json: stages.prove has no {k}. It can have: {', '.join([*OPTIONS, 'reset_cycles'])}.")
        if type(v) is not type(OPTIONS[k]["default"]):
            raise Refused(f"chip.json: stages.prove.{k} can't be {v!r}.")
        if o[k] == OPTIONS[k]["default"]:
            o[k] = v
    for k, low, high in (("cycles", 1, 2000), ("seconds", 5, 7200), ("induction", 1, 200), ("reset_cycles", 1, 100)):
        if isinstance(o[k], bool) or not isinstance(o[k], int) or not low <= o[k] <= high:
            raise Refused(f"{OPTIONS[k]['label'] if k in OPTIONS else k} can be {low} to {high}.", asks(k) if k in OPTIONS else None)
    o["rules"] = ";".join([*([extra] if isinstance(extra, str) else extra), o["rules"]])
    return o


def where_(m, d) -> str:
    """file:line: of a message, short."""
    if not m.get("file"):
        return ""
    try:
        file = Path(m["file"]).resolve().relative_to(d.path)
    except ValueError:
        file = m["file"]
    return f"{file}:{m['line']}: "


def header_files(folders) -> list:
    return [f for p in dict.fromkeys(folders) for f in sorted({*Path(p).glob("*.svh"), *Path(p).glob("*.vh")}) if f.is_file() and f.stat().st_size < 900_000][:200]


def headers(folders) -> list:
    """The texts of the files there that others may include."""
    return [f.read_text(errors="replace") for f in header_files(folders)]


def included(texts, known) -> dict:
    """Those of the `known` files, name -> text, that these texts include, and what those include. Any other file that is included is read as well."""
    out, todo = {}, [(n, t) for n, t in texts.items()]
    by = {}
    for n in known:
        by.setdefault(Path(n).name, n)
    while todo:
        name, text = todo.pop()
        for m in re.finditer(r'^[^\n/]*`include\s+["<]([^">\n]+)[">]', text, re.M):
            n = by.get(Path(m[1]).name) or next((str(p / m[1]) for p in (Path(name).parent, *{Path(k).parent for k in known}) if (p / m[1]).is_file()), None)
            if n and n not in out:
                out[n] = known.get(n) or Path(n).read_text(errors="replace")
                todo.append((n, out[n]))
    return out


class Broken(Exception):
    """The design can't be read. `found` are the messages, and `both` says that Verilator was asked too."""

    def __init__(self, found, said, both=False):
        super().__init__(found[0]["text"] if found else "Yosys stopped")
        self.found, self.said, self.both = found, said, both


# --- from files to a net

class Reader:
    def __init__(self, job, how="auto"):
        self.job, self.how, self.count = job, how, 0
        self.routed = {}                                                # module -> why Yosys couldn't read it, for those that Verilator read

    def yosys(self, script, name) -> str:
        file = self.job.out / "read" / f"{name}.ys"
        file.parent.mkdir(exist_ok=True)
        file.write_text(script)
        code, said = self.job.call([self.job.tool("yosys"), "-Q", "-T", "-s", file], 600, cwd=self.job.design.path)
        if code is None:
            raise Refused("Yosys took over 10 minutes to read the design and was stopped.")
        return said if code == 0 else f"\0{said}"

    def read(self, files, top, parameters=None, defines=None, includes=(), small_memories=False) -> tuple:
        """(the net, every property found in the text, warnings). `files` are paths. Yosys reads them when it can; otherwise Verilator does (route.py)."""
        self.count += 1
        room = self.job.out / "read" / f"v{self.count}"
        room.mkdir(parents=True)
        texts = {str(f): Path(f).read_text(errors="replace") for f in files}
        odd = [str(p) for p in (*includes, room) if '"' in str(p) or "\n" in str(p)]
        if odd:
            raise Refused(f"Yosys can't take a folder with a quotation mark in its name: {odd[0]}.")
        where, quoted = list(dict.fromkeys([*includes, *(Path(f).parent for f in files)])), lambda p: '"' + str(p) + '"'
        given = " ".join(f"-D{k}={v}" if str(v) else f"-D{k}" for k, v in (defines or {}).items())
        params = " ".join(f"-chparam {k} {v if isinstance(v, int) else quoted(v)}" for k, v in (parameters or {}).items())
        after = ["proc", "flatten", "memory_collect", "memory_map -formal" if small_memories else ""]
        broken = None
        if self.how != "verilator":
            copies, props = sva.read(texts, headers(includes))
            back = self.copies(room, copies)
            try:
                net, warned = self.netlist(room, [f"read_verilog -sv -formal {' '.join(f'-I {quoted(p)}' for p in where)} {given} {quoted(c)}" for c in back] + [f"hierarchy -check -top {top} {params}", *after], back)
                self.back = back
                return Net(net), props, warned
            except Broken as err:
                broken = err
                if self.how == "yosys":
                    raise
        self.job.say(f"{'Yosys cannot read all of this SystemVerilog, so ' if broken else ''}Verilator reads {top}…")
        try:
            return self.through(room / "plain", texts, top, parameters, defines, where, after, broken)
        except route.Unread as err:
            raise Broken([m for m in err.found if m["text"]] or (broken.found if broken else []), err.said or (broken.said if broken else ""), bool(err.found)) from None

    def through(self, room, texts, top, parameters, defines, where, after, broken):
        """The same by way of Verilator and plain Verilog."""
        room.mkdir()
        inside = {str(f): f.read_text(errors="replace") for f in header_files(where) if str(f) not in texts}
        copies, props = sva.read(texts, list(inside.values()), every=True)
        used = included(texts, inside)
        out = {n: route.sent(t, [(k, p) for k, p in enumerate(props) if p.file == n]) for n, t in copies.items()}
        back = self.copies(room, out)
        names = {v: k for k, v in back.items()}
        try:
            got, kept, told = route.plain(self.job, room, [names[n] for n in out], top, parameters, defines, where)
        except route.Unread as err:
            for m in err.found:
                m["file"] = back.get(m["file"], m["file"])
            raise
        (room / "plain.v").write_text(got.text)
        try:
            doc, _ = self.netlist(room, [f"read_verilog -sv -formal \"{room / 'plain.v'}\"", f"hierarchy -check -top {top}", *after], {}, got, back)
        except Broken as err:
            raise route.Unread(err.found, err.said) from None
        self.back = back
        self.routed[top] = broken.found[0] if broken and broken.found else {"text": "", "file": None, "line": None}
        module = next(m for m in doc["modules"].values() if rules.number(m.get("attributes", {}).get("top", 0)))
        there = {int(m[1]) for n, c in module["cells"].items() if c["type"] == "$check" and (m := route.CAME.search(n))}
        for k, p in enumerate(props):
            if not p.why_not and (k in got.lost or k in kept and k not in there):
                p.why_not = got.lost.get(k, "it got lost on the way through Verilator, which had to read this design")
        props += route.stray(out, used)
        (self.job.out / "plain.v").write_text(got.text)
        return Net(doc), props, [{"level": "warning", "file": back.get(m["file"], m["file"]), "line": m["line"], "text": "implicitly declared: " + m["text"]} for m in told if m["code"] == "IMPLICIT"]

    def copies(self, room, texts) -> dict:
        """The files written down, as {path of the copy: the design's own}."""
        back = {}
        for n, (f, text) in enumerate(texts.items()):
            copy = room / f"{n}_{Path(f).name}"
            copy.write_text(text)
            back[str(copy)] = f
        return back

    def netlist(self, room, script, back, plain=None, was=None) -> tuple:
        """(Yosys's JSON of the flat design, its warnings), with every line in the files that `back` knows; or Broken."""
        said = self.yosys("\n".join([*script, f'write_json "{room / "net.json"}"', ""]), f"{room.parent.name}-{room.name}")
        found = []
        for m in SAID.finditer(said):
            f, line = back.get(m["file"], m["file"]), int(m["line"])
            if plain:
                at = plain.origin(line, 1, line + 1, 1)
                f, line = (was.get(at[0], at[0]), at[1]) if at else (None, None)
            found.append({"level": "error" if m["level"] == "ERROR" else "warning", "file": f, "line": line, "text": m["text"].strip().replace("\\", "")})
        if said.startswith("\0"):
            errors = [m for m in found if m["level"] == "error"]
            if not errors:
                last = re.findall(r"^ERROR: (.*)", said, re.M)
                errors = [{"level": "error", "file": None, "line": None, "text": last[0].replace("\\", "")}] if last else []
            for m in errors:
                m["text"] = f"Yosys can't read this: {m['text']}"
            raise Broken(errors, said[-4000:])
        doc = json.loads((room / "net.json").read_text())
        if plain:
            for m in doc["modules"].values():
                route.lines_back(m, plain, "plain.v")
        return doc, [m for m in found if m["level"] == "warning"]

    def add(self, net, verilog) -> Net:
        """The net with the modules of `verilog` that its cells name put in."""
        room = self.job.out / "read"
        net.save(room / "before.json")
        (room / "rules.sv").write_text(verilog)
        said = self.yosys(f'read_json "{room}/before.json"\nread_verilog -sv -formal "{room}/rules.sv"\nhierarchy -check -top {net.top}\nproc\nflatten\nwrite_json "{room}/after.json"\n', "rules")
        if said.startswith("\0"):
            raise Refused("Yosys can't read the rules: " + next(iter(re.findall(r"ERROR: (.*)", said)), "it stopped") + " Look at how they are written.")
        return Net.load(room / "after.json")


def clock_of(net) -> tuple:
    """(the clock's bit, "posedge" or "negedge", its name), or Nones for logic without one."""
    all_ = net.clocks()
    if not all_:
        return None, None, None
    names = sorted({f"{'' if up else 'the falling edge of '}{net.name_of(b)}" for b, up in all_})
    if len(all_) > 1:
        raise Refused(f"Something in this design changes on {', and something on '.join(names[:4])}. A proof here needs one clock and one edge. Prove a block with a single clock by itself.", asks("block"))
    (bit, up), = all_
    if not any(bit in p["bits"] for p in net.ports.values() if p["direction"] == "input"):
        raise Refused(f"The clock {names[0]} is made inside the design. A proof here needs a clock that comes in as an input, so prove the block behind it by itself.", asks("block"))
    return bit, "posedge" if up else "negedge", net.name_of(bit)


class Work:
    """What both kinds of question share: the reset, the clock, the solver and the runs to show."""

    def __init__(self, job, o, top):
        self.job, self.d, self.o, self.top, self.reader = job, job.design, o, top, Reader(job, o["reader"])
        self.messages, self.views, self.outputs, self.caveats, self.shown = [], [], [], [], 0
        self.own_top = top == self.d.top

    def begin(self, net):
        """Hold the net in reset for the first cycles, and make the two bits that say where in time a run is."""
        self.net, (self.clock, self.edge, self.clock_name) = net, clock_of(net)
        self.reset = None
        want = self.d.reset if self.d.reset in net.ports else next((n for n in net.ports if not self.own_top and re.fullmatch(r"(i_)?a?(rst|reset)(_?n)?(_i|_ni)?", n, re.I)), None)
        if want and self.clock is not None:
            low = self.d.reset_low if want == self.d.reset else bool(re.search(r"_?n(_?i)?$", want, re.I))
            bits = net.ports[want]["bits"]
            if len(bits) != 1:
                raise Refused(f"The reset {want} should be one bit.")
            self.reset, self.reset_on = want, net.no(bits[0]) if low else bits[0]
        self.after = self.o["reset_cycles"] if self.reset else 0
        self.cycles = self.o["cycles"] if self.clock is not None else 1
        self.start = []

    def time(self):
        """After the last change to the net's cells: a register that knows how old the run is."""
        self.age = self.net.age("kx_age", max(2, self.after + self.cycles))
        self.live = self.age[self.after - 1] if self.after else "1"
        if self.after:
            self.start.append(Item("kx_reset", "assume", f"{self.reset} holds the design in reset for the first {self.after} cycle{'s' * (self.after > 1)}", self.reset_on, self.net.no(self.live), "start"))

    def record(self, item, run, title, answer, cycle, level="error"):
        """Keep a run: as a VCD among the outputs, and in the RTL views, which open at the cycle that matters."""
        self.shown += 1
        name = f"{'start' if level == 'info' else 'guess' if item.guess and item.answer == 'fails' else 'run' if item.kind == 'cover' else 'failure'}-{self.shown}.vcd"
        keep = set(self.net.shown()) | {n for n in run.signals if re.search(r"\[\d+\]$", n)}
        paths = run.write(self.job.out / name, self.clock_name, self.top, keep)
        self.outputs.append({"file": name, "about": title})
        item.file_of_run = name
        if self.shown > MOST_RECORDINGS:
            return None
        near = [n for n in self.signals(item) if n in paths]
        file = item.file if item.file and Path(item.file).is_file() else str(self.d.sources()[0])
        try:
            note = verilator.rtl("waves").keep(self.job.out / name, file, title, [{"level": "error", "time": EDGE(cycle), "file": file, "line": item.line if file == item.file else None, "text": answer}],
                                               lambda: answer, clock=[f"{self.top}.kx_clock"], show=[paths[n] for n in near], strip=f"{self.top}.")
        except (OSError, ValueError, LookupError, RuntimeError) as err:
            self.caveats.append(f"A run couldn't be put in the RTL views ({err}). It is in {name}, which GTKWave and Surfer open.")
            return None
        self.views.append({"title": title, "href": f"/rtl/#r={note['id']}"})
        return note["id"]

    def signals(self, item, most=16) -> list:
        """The signals that decide an item, the nearest first, and the reset."""
        near = self.net.named(self.net.causes([item.a, item.en], 1), most + 4)
        return [n for n in near if n not in (self.clock_name, self.reset)][:most] + ([self.reset] if self.reset else [])

    def values(self, item, run, cycle) -> list:
        """[{name, value, was}] in one cycle, for reading beside the answer."""
        out = []
        for n in self.signals(item, 10):
            v = run.value(n, cycle)
            if v is not None:
                out.append({"name": n, "bits": run.signals[n][0], "value": str(v), "was": None if not cycle or run.value(n, cycle - 1) is None else str(run.value(n, cycle - 1))})
        return out

    def about_reading(self):
        """Which way the design was read, when it wasn't the usual one."""
        for top, why in self.reader.routed.items():
            said = why["text"].replace("Yosys can't read this: ", "").replace("\n", " ")
            first = f" ({where_(why, self.d)}{said})" if said else ""
            self.caveats.append(f"Yosys's own reader doesn't know all of this SystemVerilog{first}, so Verilator read {top}, and Yosys was given what it understood, as plain Verilog. The assertions went the same way, "
                                "each with a number, and were counted again at the end. Lines are followed through that." if why["text"] else f"Verilator read {top}, as asked.")
            break
        if self.reader.routed:
            self.outputs.append({"file": "plain.v", "about": "The design as Verilator read it, in the plain Verilog that Yosys was given"})

    def about_time(self):
        self.about_reading()
        if self.clock is None:
            self.caveats.append("There is no clock in it, so one step is every case there is.")
        elif self.reset:
            self.caveats.append(f"Every run begins with {self.reset} on for {self.after} cycle{'s' * (self.after > 1)}, and nothing is judged in {'them' if self.after > 1 else 'it'}. After that the reset is an input like the others: it may come again at any time. "
                                "Cycles are counted from 0, the first one in reset.")
        else:
            self.caveats.append("No reset is known, so a run begins with any value in each register that has no starting value. Name the reset in chip.json if there is one.")


class Properties(Work):
    """The design's own asserts, assumes and covers, and the ready-made rules."""

    def go(self):
        d, job = self.d, self.job
        job.say(f"Reading {self.top}…")
        wanted = rules.wanted(self.o["rules"])
        try:
            net, props, warnings = self.reader.read(d.sources(), self.top, d.parameters if self.own_top else {}, d.defines, d.includes())
        except Broken as err:
            return self.unread(err)
        self.begin(net)
        items = self.found(net, props, warnings)
        asked = {rules.bare(r[0]) for r in wanted}
        ways = [w for w in rules.fitting(net, self.reset) if rules.bare(w["rule"]) not in asked]
        ways, broken = self.tried(net, items, wanted, ways)
        self.broken = [w for w in broken if rules.bare(w["rule"]) not in asked]
        if wanted:
            net, items, text = self.with_rules(net, items, wanted)
            (job.out / "rules.sv").write_text(text)
            self.outputs.append({"file": "rules.sv", "about": "the ready-made rules as Verilog, tied to the design's signals"})
        self.time()
        for i in items:                                                 # what is judged only counts after the reset; an assumption always does
            if i.kind != "assume":
                i.en = net.both(i.en, self.live)
        if not any(i.kind != "assume" for i in items):
            return self.nothing(props, ways)
        self.proof = p = Proof(net, [*items, *self.start], Solver(job, self.o["seconds"]), job.say, self.cycles, self.o["induction"], self.after, self.age, self.live)
        p.go()
        self.hints = {}
        if p.conflict is None:
            self.hints = hints.help_out(p, [i for i in p.asserts if i.answer == "held" and i.start], job.say)
            p.nothing_reaches()
            p.what_it_rests_on()
        return self.result(items, props, ways, warnings)

    def with_rules(self, net, items, wanted) -> tuple:
        """(the net with these rules in it, the items with theirs, the rules as Verilog)."""
        checkers = [rules.Checker(n, r, net, self.d.parameters) for n, r in enumerate(wanted)]
        text = "\n".join(c.verilog(self.edge or "posedge") for c in checkers)
        for c in checkers:
            c.tie(net, self.clock, self.reset_on if self.reset else "0")
        for i in items:                                                 # Yosys numbers every bit anew and drops what nothing uses, so the properties go through it as cells
            net.check(i.name, i.kind, i.a, i.en)
        net = self.reader.add(net, text)
        for i in items:
            w = net.cells.pop(i.name)["connections"]
            i.a, i.en = w["A"][0], w["EN"][0]
        self.begin(net)
        return net, [*items, *self.from_rules(net, checkers)], text

    def tried(self, net, items, wanted, ways) -> tuple:
        """(the suggestions that are worth offering, those that a run breaks at once). Each is tried for a few cycles, under the assumptions that this run has."""
        each = [x for w in ways if not w["rule"].startswith("assume ") for x in ([w["tighter"]] if "tighter" in w else []) + [w]]
        some = []
        for w in each:
            try:
                rule = rules.wanted(w["rule"])[0]
                rules.Checker(0, rule, net, self.d.parameters)
                some.append((w, rule))
            except Refused:                                             # such as `written` for a memory that starts with contents
                w["no"] = True
        self.trying = 0.0
        if some:
            self.job.say("Trying what could be suggested…")
            began, t = time.monotonic(), Properties(self.job, self.o, self.top)
            t.reader = self.reader
            assumed = [r for r in wanted if r[1] == "assume"]
            t.begin(net.copy())
            small, things, _ = t.with_rules(t.net, [dataclasses.replace(i) for i in items if i.kind == "assume"], [*assumed, *(r for _, r in some)])
            t.cycles = min(t.cycles, TRY_CYCLES)
            t.time()
            checks = [i for i in things if i.kind == "assert"]
            for i in checks:
                i.en = small.both(i.en, t.live)
            held = [i for i in things if i.kind == "assume"] + t.start
            solver, groups = Solver(self.job, TRY_SECONDS, "tried"), {}
            for i in checks:                                            # what leans on a memory is far slower, so each of those is asked by itself, after all the others
                n = int(re.match(r"kx_r(\d+)_", i.name)[1]) - len(assumed)
                groups.setdefault(n, []).append(i)
            slow = {n for n, them in groups.items() if small.only([b for i in them for b in (i.a, i.en)]).memories()}
            turns = [[n for n in groups if n not in slow], *([n] for n in groups if n in slow)]
            for k, turn in enumerate(turns):
                if not turn:
                    continue
                them = [i for n in turn for i in groups[n]]
                part = small.only([b for i in [*them, *held] for b in (i.a, i.en)])
                got = Proof(part, [*them, *held], solver, self.job.say, t.cycles, 1, t.after, t.age, t.live).ask("bmc", t.after + t.cycles, them, seconds=max(2, solver.left() / (len(turns) - k)))
                for n in turn if got.conflict is None else []:
                    w = some[n][0]
                    w["tried"] = max(0, got.done - t.after)
                    for i in groups[n]:
                        if got.failed.get(i.name, 1e9) < w.get("cycle", 1e9):
                            w["cycle"], file = got.failed[i.name], got.traces.get(i.name)
                            seen = t.values(i, Run(file), w["cycle"]) if file and file.exists() else []
                            w["how"] = " ".join(x for x in (f"Not so in cycle {w['cycle']}: {i.title}.", i.why, "There " + ", ".join(f"{v['name']} = {v['value']}" for v in seen[:4]) + "." if seen else "") if x)
            self.trying = round(time.monotonic() - began, 1)
        good, broken = [], []
        for w in ways:
            less = w.pop("tighter", None)
            if less and "cycle" not in less and less.get("tried"):
                w = less                                                # it holds as far as was looked, and says more
            elif less and "cycle" in less:
                broken.append(less)
            if not w.pop("no", False):
                (broken if "cycle" in w else good).append(w)
        for w in good:
            if "tried" in w:
                w["why"] += f". No run breaks it in the first {w['tried']} cycles" if w["tried"] else ". Not tried: that takes too long"
        return good, broken

    def unread(self, err):
        """Nobody can read it. Every property is named as not checked, and the way on is a block that can be read."""
        texts = {str(f): Path(f).read_text(errors="replace") for f in self.d.sources()}
        inside = {str(f): f.read_text(errors="replace") for f in header_files([*self.d.includes(), *(Path(f).parent for f in texts)]) if str(f) not in texts}
        copies, props = sva.read(texts, list(inside.values()), every=True)
        props += route.stray(copies, included(texts, inside))
        n, found = len(props), list(err.found)
        lost = [{"level": "warning", "file": p.file, "line": p.line, "text": f"Not checked: {p.text}", "code": "not checked"} for p in props]
        who = f"{self.top} can't be read, neither by Yosys nor by way of Verilator" if err.both else "Yosys can't read the design"
        block, holds = self.readable(props)
        on = ""
        if block:
            why = f"it can be read{', and has ' + str(holds) + ' of the properties' if holds else ''}"
            on = f" The block {block} can be read, so prove that by itself."
            (found or lost or [{}])[0].update({"help": asks("block", block, why)} if found or lost else {})
        elif found and found[0].get("line"):
            on = " Change that line, or move what it does out of the block that you want to prove."
        if self.reader.how == "auto" and not any(t.name == "verilator" for t in self.job.stage.tools()):
            on += " Verilator reads more than Yosys, and isn't installed: brew install verilator."
        return {"status": "unknown", "answer": f"Couldn't tell: {who}, so {'none of its ' + str(n) + ' properties was' if n > 1 else 'its property was not' if n else 'nothing was'} checked.{on}",
                "messages": [*found, *lost], "printed": "" if err.found else err.said, "data": {"properties": [], "not_checked": [{"kind": p.kind, "file": p.file, "line": p.line, "text": p.text, "why": "the design can't be read"} for p in props],
                                                                                              "fitting": [], "readable": block},
                "caveats": ["Yosys reads less of SystemVerilog than Verilator does. What only Verilator reads has to become plain Verilog for it, so a design can pass Check and still stop here."]}

    def readable(self, props) -> tuple:
        """(a block of this design that can be read by itself, how many of the properties it has with what is in it): the one with the most, and of those the largest."""
        mods = {m["name"]: {**m, "file": str(f)} for f in self.d.sources() for m in verilog.modules(Path(f).read_text(errors="replace"))}

        def below(name):
            out, todo = set(), [name]
            while todo:
                at = todo.pop()
                if at not in out:
                    out.add(at)
                    todo += [u for u in mods if u != at and u in mods[at]["uses"]]
            return out
        ranks, first = [], {}
        for n in mods:
            first.setdefault(mods[n]["file"], []).append((mods[n]["line"], n))
        home = lambda p: next((n for line, n in sorted(first.get(p.file, []), reverse=True) if line <= p.line), None)     # noqa: E731
        for n in mods:
            if n != self.top and (self.top not in mods or n in below(self.top)):
                has = below(n)
                ranks.append((sum(home(p) in has for p in props), len(has), n))
        ends = time.monotonic() + 40
        for holds, _, n in sorted(ranks, reverse=True)[:8]:
            if time.monotonic() > ends:
                break
            try:
                self.job.say(f"Looking for a block that can be read: {n}…")
                self.reader.read(self.d.sources(), n, {}, self.d.defines, self.d.includes())
                return n, holds
            except (Broken, Refused):
                continue
        return None, 0

    def found(self, net, props, warnings) -> list:
        """An Item for each property, once for each copy of its module, and the Yosys cells taken out. Props get `copies`."""
        items, back = [], self.reader.back
        for p in props:
            p.copies = 0
        doubtful = {(w["file"], w["line"]) for w in warnings if "implicitly declared" in w["text"]}
        n, turns = 0, {}
        for name, c in [(n, c) for n, c in net.cells.items() if c["type"] == "$check"]:
            del net.cells[name]
            kind, w = c["parameters"]["FLAVOR"].strip(), c["connections"]
            m = re.match(r"(.*):(\d+)\.(\d+)", c["attributes"].get("src", "").split("|")[0])
            file, line, column = (back.get(m[1], m[1]), int(m[2]), int(m[3])) if m else (None, None, 0)
            near = [p for p in props if p.file == file and p.at[0] == line and p.at[1] >= column]
            tag = route.CAME.search(name)
            p = props[int(tag[1])] if tag else min(near, key=lambda p: p.at[1], default=None)
            if tag:                                                     # on that way each is an assert, and its number says what it was
                kind, file = p.kind, p.file
            where = net.inside(name)
            if p is None:                                               # from a macro, or a file that is included
                p = sva.Prop({"live": "assert", "fair": "assume"}.get(kind, kind), file, line, f"{kind} at {Path(file).name if file else '?'}:{line}", at=(line, column))
                p.copies = 0
                props.append(p)
            if kind in ("live", "fair"):
                p.why_not = "eventually, which needs runs without an end"
            if (file, p.line) in doubtful:
                p.why_not = "a name in it that is declared nowhere"
            if p.why_not:
                continue
            n += 1
            p.copies += 1
            items.append(Item(f"kx_p{n}", kind, p.label or p.text, w["A"][0], w["EN"][0], "design", p.text, p.file, p.line, where, p.note))
            if tag:
                turns.setdefault((int(tag[1]), where), []).append((int(tag[2]), items[-1]))
        for some in turns.values():                                     # a loop was written out: say which turn, or a failure wouldn't tell which of them it is
            for k, (_, i) in enumerate(sorted(some, key=lambda x: x[0]) if len(some) > 1 else [], 1):
                i.title += f", turn {k} of {len(some)}"
        return items

    def from_rules(self, net, checkers) -> list:
        items = []
        for name, c in [(n, c) for n, c in net.cells.items() if c["type"] == "$check"]:
            del net.cells[name]
            module, _, label = name.rpartition(".")
            k = next(k for k, r in enumerate(checkers) if r.module == module)
            n, title, why = next(t for t in checkers[k].titles if t[0] == label)
            first = next((s for s in checkers[k].ports.values() if isinstance(s, str)), None)
            src = re.match(r"(.*):(\d+)\.", net.names.get(first, {}).get("attributes", {}).get("src", "").split("|")[0]) if first else None
            items.append(Item(f"kx_r{k}_{label[4:]}", checkers[k].kind, title, c["connections"]["A"][0], c["connections"]["EN"][0], "rule", checkers[k].text,
                              self.reader.back.get(src[1]) if src else None, int(src[2]) if src else None, why=why, guess=checkers[k].guess))
        return sorted(items, key=lambda i: i.name)

    def nothing(self, props, ways):
        lost = [m for p in props if (m := self.not_checked(p))]
        n, example, where = len(ways), "", ""
        some = f" {n} ready-made rule{'s fit' if n > 1 else ' fits'} its signals: choose one below, or write an assert." if ways else " Nothing in it suggests a ready-made rule either, so write down one thing that should always be true."
        if self.broken:
            some += f" {len(self.broken)} other{'s' * (len(self.broken) > 1)} looked likely, but a run breaks {'them' if len(self.broken) > 1 else 'it'}."
        if not ways:
            example, where = self.example()
            self.messages.append({"level": "info", "file": where, "line": None, "code": "example", "text": f"An assert looks like this. Put it before the endmodule of {self.top}, and say what you mean instead of this comparison: {example}", "more": "Or give a ready-made rule, such as range(SIGNAL, LOW, HIGH)."})
        self.messages += lost
        return {"status": "unknown", "answer": ("None of its properties could be checked." if lost else "There is nothing to prove yet: no assert and no cover.") + some, "messages": self.messages,
                "tables": self.offered(ways), "data": {"properties": [], "fitting": ways, "broken": self.broken, "tried_seconds": self.trying, "example": example, "signals": self.pickable(), "forms": rules.FORM}}

    def example(self) -> tuple:
        """(an assert with this design's own clock, reset and a signal, the file it belongs in). Only its form is meant: nobody knows what the design should do."""
        shown = {n: w for n, w in self.net.shown().items() if "." not in n and n not in (self.clock_name, self.reset)}
        held = {tuple(c["connections"]["Q"]) for c in self.net.registers().values()}
        name = min(shown, key=lambda n: (tuple(shown[n]) not in held, not 1 < len(shown[n]) <= 16, len(n) < 3, len(n)), default="signal")
        low = "!" if self.reset and self.d.reset_low else ""
        when = f"@({'negedge' if self.edge == 'negedge' else 'posedge'} {self.clock_name}) " if self.clock is not None else ""
        test = f"{name} <= {min(100, (1 << len(shown[name])) - 2)}" if len(shown.get(name, [])) > 1 else name
        text = f"my_rule: assert property ({when}{f'disable iff ({low}{self.reset}) ' if self.reset else ''}{test});" if when else f"always_comb my_rule: assert ({test});"
        file = next((str(f) for f in self.d.sources() for m in verilog.modules(Path(f).read_text(errors="replace")) if m["name"] == self.top), None)
        return text, file

    def offered(self, ways):
        return ([{"title": "Ready-made rules that fit", "columns": ["Rule", "Why"], "rows": [[w["rule"], w["why"]] for w in ways], "source": "counted"}] if ways else []) + (
            [{"title": "Looked likely, but a run breaks it", "columns": ["Rule", "What breaks it"], "rows": [[w["rule"], w["how"]] for w in self.broken], "source": "counted"}] if self.broken else [])

    def pickable(self) -> list:
        return [{"name": n, "bits": len(w)} for n, w in sorted(self.net.shown().items(), key=lambda x: (x[0].count("."), x[0]))][:400]

    def not_checked(self, p):
        if p.why_not:
            return {"level": "warning", "file": p.file, "line": p.line, "code": "not checked", "text": f"Couldn't read this {p.kind}, so it was left out: {p.why_not}.", "more": p.text}
        if not getattr(p, "copies", 0):
            return {"level": "info", "file": p.file, "line": p.line, "code": "not checked", "text": f"This {p.kind} isn't in the design that was built: its module isn't used, or an `ifdef or a generate leaves it out.", "more": p.text}
        return None

    # --- the answers in words

    def result(self, items, props, ways, warnings):
        p = self.proof
        wrong = [i for i in items if i.guess and i.answer == "fails"]   # a guess of the stage's own that was wrong says nothing about the design
        judged = [i for i in items if i.kind != "assume" and i not in wrong]
        lost = [m for q in props if (m := self.not_checked(q))]
        unread = [q for q in props if q.why_not]
        loose = [q for q in unread if q.kind == "assume"]
        order = {"fails": 0, "never": 1, "unknown": 2, "held": 3, "unreached": 4, "proven": 5, "reached": 6}
        judged.sort(key=lambda i: (order[i.answer], i.cycle or 0))
        for i in judged:
            self.messages.append(self.message(i, loose))
        self.messages += [self.message(i, loose) for i in sorted(wrong, key=lambda i: i.cycle)]
        if p.conflict is not None:
            which = [i for i in p.conflicting]
            self.messages.insert(0, {"level": "error", "file": next((i.file for i in which if i.file), None), "line": next((i.line for i in which if i.file), None), "code": "assumptions",
                                     "text": "These assumptions contradict each other, so nothing can fail any more and passing means nothing: " + "; ".join(self.name(i) for i in which) + ".",
                                     "more": f"No run gets past cycle {p.conflict - 1} without breaking one of them." if p.conflict else "No run can even begin."})
        elif p.unsure == "assumptions":
            self.caveats.append("Time ran out before it was known whether the assumptions leave any run at all. If they contradict each other, everything passes.")
        elif p.unsure:
            self.messages.append({"level": "warning", "text": "SBY or Yosys stopped with an error, so there is no answer.", "file": None})
        self.messages += lost
        self.messages += [{**w, "text": w["text"][:300]} for w in warnings if "implicitly declared" in w["text"] or "multiple conflicting drivers" in w["text"]]
        fails = [i for i in judged if i.answer in ("fails", "never")]
        good = [i for i in judged if i.answer in ("proven", "reached")]
        status = "fail" if fails else "pass" if len(good) == len(judged) and not wrong and p.conflict is None and not unread and not any(i.empty for i in judged) and p.unsure == "" else "unknown"
        self.about_time()
        mine = [i for i in items if i.kind == "assume"]
        if mine and p.conflict is None:
            self.caveats.append(f"Only runs that keep the {len(mine)} assumption{'s' * (len(mine) > 1)} were looked at. They leave some run possible for the first {self.cycles} cycles; whether for ever isn't checked.")
        if loose:
            self.caveats.append("An assumption couldn't be read and was left out. A proof still stands without it, but a failure may be one that it would have excluded.")
        count = lambda *a: sum(i.answer in a for i in judged)           # noqa: E731
        numbers = [{"name": n, "value": v, "source": "proven" if a == "proven" else "counted"} for n, a, v in
                   (("Proven", "proven", count("proven")), ("Fail", "", count("fails")), ("Guesses that were wrong", "", len(wrong)), (f"No failure in {self.depth(judged)} cycles, not proven", "", count("held")), ("Reached", "", count("reached")),
                    ("Never possible", "proven", count("never")), ("Not reached", "", count("unreached")), ("Couldn't tell", "", count("unknown") + len(unread))) if v]
        proven = [i for i in judged if i.answer == "proven"]
        used = lambda a: "Not worked out" if any(i.rests is None for i in proven) else ", ".join(i.title for i in proven if a in i.rests) or "No proof"      # noqa: E731
        rows = [[self.place(a), used(a) if proven else "Nothing is proven"] for a in mine]
        return {"status": status, "answer": self.answer(judged, unread, wrong), "messages": self.messages, "numbers": numbers, "views": self.views, "outputs": self.outputs, "caveats": self.caveats,
                "tables": [*([{"title": "What was assumed", "columns": ["Assumption", "Needed for the proof of"], "rows": rows, "source": "counted"}] if mine else []), *self.offered([w for w in ways if w["rule"].replace(" ", "") not in {i.text.replace(" ", "") for i in items}])],
                "printed": p.unsure if p.unsure not in ("", "assumptions") else "",
                "data": {"properties": [self.data(i) for i in [*judged, *wrong, *mine]], "not_checked": [{"kind": q.kind, "file": q.file, "line": q.line, "text": q.text, "why": q.why_not} for q in unread],
                         "fitting": ways, "broken": self.broken, "tried_seconds": self.trying, "signals": self.pickable(), "forms": rules.FORM, "cycles": self.cycles, "reset_cycles": self.after, "clock": self.clock_name}}

    def name(self, i) -> str:
        return i.title + (f" in {i.where}" if i.where else "") + (f" ({Path(i.file).name}:{i.line})" if i.file and i.origin == "design" else "")

    def place(self, i):
        text = (f"{i.where}: " if i.where else "") + (i.title if i.origin == "design" else f"{i.title} [{i.text}]")
        return {"text": text[:140], "file": i.file, "line": i.line} if i.file else text[:140]

    def answer(self, judged, unread, wrong=()) -> str:
        p, n = self.proof, lambda *a: sum(i.answer in a for i in judged)
        if p.conflict is not None and not n("fails"):
            return "The assumptions contradict each other, so nothing here is proven."
        out = []
        first = next((i for i in judged if i.answer == "fails"), None)
        if first:
            out.append(f"{n('fails')} of {len(judged)} fail{'s' * (n('fails') == 1)}: {first.title} breaks in cycle {first.cycle} at the earliest")
        for k, one, many in (("never", "1 cover can never happen", "{} covers can never happen"), ("proven", "1 is proven", "{} are proven"),
                             ("held", f"1 had no failure within {self.depth(judged)} cycles, which is not a proof", f"{{}} had no failure within {self.depth(judged)} cycles, which is not a proof"),
                             ("reached", "1 cover was reached", "{} covers were reached"), ("unreached", f"1 cover wasn't reached within {self.cycles} cycles", f"{{}} covers weren't reached within {self.cycles} cycles")):
            if n(k):
                out.append(one if n(k) == 1 else many.format(n(k)))
        lost = n("unknown") + len(unread)
        if lost:
            out.append(f"{lost} couldn't be checked")
        if any(i.empty for i in judged):
            out.append("at least one was never put to the test")
        text = "; ".join(out) + "." if out else ""
        text = "The proven one holds in every run." if text == "1 is proven." else text[:1].upper() + text[1:]
        if wrong:
            text += (f" {len(wrong)} suggested rule{'s don' if len(wrong) > 1 else ' doesn'}'t hold. {'They were guesses' if len(wrong) > 1 else 'It was a guess'} of this stage, so that is only a fault in the design "
                     f"if you meant {'one of them' if len(wrong) > 1 else 'it'}.")
        return text.strip()

    def depth(self, judged):
        return min((i.depth for i in judged if i.answer == "held"), default=self.cycles)

    def detail(self, i) -> str:
        if i.answer == "proven":
            rests = "" if i.rests == [] else f" It rests on: {'; '.join(self.name(a) for a in i.rests)}." if i.rests else " It was proven with all the assumptions; which of them it needs wasn't worked out."
            helped = f" The stage found and proved what it was missing: {'; '.join(i.helped).replace('kx_rule', 'rule')}." if i.helped else ""
            tested = f" But its condition never came up in {self.cycles} cycles, so it may be true only because nothing tests it." if i.empty else ""
            return f"Holds in every run, however long.{rests}{helped}{tested}"
        if i.answer == "held":
            return (f"No failure in the first {i.depth} cycles after the reset. Not a proof: it could fail later." if self.after else f"No failure in the first {i.depth} cycles. Not a proof: it could fail later.") + (
                f" ({i.because[0].upper()}{i.because[1:]}.)" if i.because else "") + (" Its condition never came up, so nothing was tested." if i.empty else "")
        if i.answer == "fails":
            return f"In cycle {i.cycle}, and no run breaks it sooner. {i.why}".strip()
        if i.answer == "reached":
            return f"In cycle {i.cycle} at the earliest."
        if i.answer == "unreached":
            return f"Not in the first {i.depth} cycles. It might still happen later."
        if i.answer == "never":
            return "Proven: no run ever gets there."
        return i.because or "No answer."

    def message(self, i, loose) -> dict:
        level = {"fails": "error", "never": "error", "proven": "warning" if i.empty else "info", "reached": "info"}.get(i.answer, "warning")
        title = f"{i.title}{' in ' + i.where if i.where else ''}"
        m = {"level": level, "file": i.file, "line": i.line, "code": WORDS[i.answer].lower(), "text": f"{WORDS[i.answer]}: {title}. {self.detail(i)}"}
        if i.guess and i.answer == "fails":
            m.update(level="info", code="wrong guess", text=f"A guess that was wrong: {title}. Cycle {i.cycle} breaks it. This stage suggested the rule, so it only matters if you meant it. Then press I meant this, or give the rule without the word guess.")
        more = [i.note, i.text if i.origin == "rule" else ""]
        if i.answer == "fails":
            m["cycle"] = i.cycle
            if i.run:
                self.record(i, i.run, f"{title}, broken in cycle {i.cycle}"[:160], f"{'A guess that was wrong: broken' if i.guess else 'Broken'} in cycle {i.cycle}, the earliest there is: {title}.", i.cycle)
                i.values = self.values(i, i.run, i.cycle)
                more.append("There: " + ", ".join(f"{v['name']} = {v['value']}" for v in i.values[:8]))
            if loose:
                more.append("An assumption that couldn't be read was left out, so check that this run is a possible one.")
        if i.answer == "reached" and i.run:
            self.record(i, i.run, f"{title}, reached in cycle {i.cycle}"[:160], f"Reached in cycle {i.cycle}, the earliest there is: {title}.", i.cycle)
        if i.answer == "held" and i.start:
            m["help"] = self.hints.get(i.name, "")
            last = i.start.cycles - 1
            begin = {n: v for n, v in hints.state(i.start, hints.registers(self.net, i)).items() if v is not None}
            i.state = {hints.called(n): v for n, v in begin.items()}
            safe = max(0, i.depth - last)
            more.append(f"The proof got stuck on a run that begins with {', '.join(f'{n} = {v}' for n, v in i.state.items()) or 'some state'} and breaks the rule {last} cycle{'s' * (last != 1)} later. "
                        + (f"No run is in that state in the first {safe} cycles after the reset, and nothing here says whether one ever is." if safe else "Nothing here says whether a run ever gets there."))
            more.append(m["help"])
            self.record(i, i.start, f"Where the proof of {title} got stuck"[:160], f"Not a run of the design: it begins in a state that may be impossible, and breaks the rule in cycle {last}. {m['help']}", last, "info")
        m["more"] = " ".join(x for x in more if x)
        return {k: v for k, v in m.items() if v not in ("", None) or k in ("file", "line")}

    def data(self, i) -> dict:
        inside = Path(i.file).resolve() if i.file else None
        file = str(inside.relative_to(self.d.path)) if inside and inside.is_relative_to(self.d.path) else i.file
        return {"answer": i.answer if i.kind != "assume" else "assumed", "words": WORDS.get(i.answer) if i.kind != "assume" else "Assumed", "kind": i.kind, "title": i.title, "text": i.text, "from": i.origin, "guess": i.guess, "file": file, "line": i.line,
                "where": i.where, "detail": self.detail(i) if i.kind != "assume" else "", "cycle": i.cycle, "depth": i.depth, "condition_came_up": None if i.empty is None else not i.empty,
                "rests_on": None if i.rests is None else [self.name(a) for a in i.rests], "helped_by": [h.replace("kx_rule", "rule") for h in i.helped], "values": getattr(i, "values", []), "state": getattr(i, "state", None),
                "hint": self.hints.get(i.name, ""), "run": getattr(i, "file_of_run", None)}


class Versions(Work):
    """Two versions of one block: the design's own, and the one in `against`."""

    def go(self):
        d, job = self.d, self.job
        files, top, parameters, defines, includes, title = self.other()
        job.say(f"Reading both versions of {self.top}…")
        try:
            nets = [self.read(d.sources(), self.top, d.parameters if self.own_top else {}, d.defines, d.includes())]
            nets.append(self.read(files, top, parameters, defines, includes))
        except Broken as err:
            return {"status": "unknown", "answer": f"Couldn't tell: {'this stage can' + chr(39) + 't read, with Yosys or by way of Verilator,' if err.both else 'Yosys can' + chr(39) + 't read'} the {'second' if self.reader.count > 1 and 'nets' in locals() and len(nets) else 'first'} version.", "messages": err.found, "printed": "" if err.found else err.said}
        both, outs, notes = equal.pair(*nets)
        self.caveats += notes
        assumed = [r for r in rules.wanted(self.o["rules"])]
        if any(r[1] != "assume" for r in assumed):
            raise Refused("Two versions are compared for the same outputs only. Leave out the rules, or write assume before one that says what the inputs keep to.")
        both.top = "pair"
        checkers = [rules.Checker(n, r, both, d.parameters) for n, r in enumerate(assumed)]
        self.begin(both)
        extra = []
        if checkers:
            for c in checkers:
                c.tie(both, self.clock, self.reset_on if self.reset else "0")
            both = self.reader.add(both, "\n".join(c.verilog(self.edge or "posedge") for c in checkers))
            self.begin(both)
            for name, c in [(n, c) for n, c in both.cells.items() if c["type"] == "$check"]:
                del both.cells[name]
                k = next(k for k, r in enumerate(checkers) if r.module == name.rpartition(".")[0])
                extra.append(Item(f"kx_a{len(extra)}", "assume", checkers[k].text, c["connections"]["A"][0], c["connections"]["EN"][0], "rule", checkers[k].text))
            outs = {n: [both.names[f"{s}.{n}"]["bits"] for s in equal.SIDES] for n in outs}
        self.time()
        first = both.no(self.age[0]) if self.clock is not None else "1"
        checks, begin = equal.items(both, outs, self.live, first)
        self.proof = p = Proof(both, [*checks, *extra, *begin, *self.start], Solver(job, self.o["seconds"]), job.say, self.cycles, self.o["induction"], self.after, self.age, self.live)
        p.go()
        return self.result([c for c in checks if c.origin == "equal"], begin, extra, title)

    def read(self, files, top, parameters, defines, includes) -> Net:
        """A net without its properties. Small memories become registers, so that both versions can be told to start with the same contents."""
        net, _, _ = self.reader.read(files, top, parameters, defines, includes)
        big = sum(rules.number(m["parameters"]["SIZE"]) * rules.number(m["parameters"]["WIDTH"]) for m in net.memories().values())
        if 0 < big <= 8192:
            net, _, _ = self.reader.read(files, top, parameters, defines, includes, True)
        elif big:
            self.caveats.append("A memory of over 8,192 bits starts with contents of its own in each version. If a word is read before it was written, that shows as a difference.")
        for n in [n for n, c in net.cells.items() if c["type"] == "$check"]:
            self.dropped = True
            del net.cells[n]
        return net

    def other(self) -> tuple:
        """The second version: (files, top, parameters, defines, include folders, its name)."""
        d, asked = self.d, self.o["against"]
        path, _, top = asked.partition("#")
        where = Path(os.path.expanduser(path))
        where = where if where.is_absolute() else d.path / where
        if where.is_dir():
            f = folder.Folder(where)
            f.check()
            if not (top or f.top):
                raise Refused(f"Which module of {where} is the other version? Write {path}#NAME.")
            name = top or (self.top if not self.own_top else f.top)
            return f.sources(), name, f.parameters if name == f.top else {}, f.defines, f.includes(), f.title
        if not where.is_file():
            raise Refused(f"There is no file or folder {where}.")
        has = [m["name"] for m in verilog.modules(where.read_text(errors="replace"))]
        if not has:
            raise Refused(f"{where.name} has no module.")
        name = top or (self.top if self.top in has else has[0] if len(has) == 1 else None)
        if not name:
            raise Refused(f"Which module of {where.name} is the other version? Write {path}#{has[0]}. It has: {', '.join(has)}.")
        inside = name if name in has else self.top
        rest = [s for s in d.sources() if s.resolve() != where.resolve() and not {m["name"] for m in verilog.modules(s.read_text(errors="replace"))} & set(has)]
        lost = [s.name for s in d.sources() if s.resolve() != where.resolve() and s not in rest]
        if any({m["name"] for m in verilog.modules((d.path / s).read_text(errors="replace"))} - set(has) for s in lost if (d.path / s).is_file()):
            raise Refused(f"{', '.join(lost)} has more modules than {where.name} gives another version of. Put the other version in a folder of its own, whole.")
        mine = next((m for m in verilog.modules(where.read_text(errors="replace")) if m["name"] == inside), None)
        given = {k: v for k, v in d.parameters.items() if self.own_top and (not mine or k in mine["params"])}
        return [*rest, where], inside, given, d.defines, d.includes(), where.name

    def result(self, outs, begin, extra, title):
        p, first = self.proof, None
        fails = sorted((i for i in outs if i.answer == "fails"), key=lambda i: i.cycle)
        held = [i for i in outs if i.answer == "held"]
        lost = [i for i in outs if i.answer == "unknown"]
        for i in sorted(outs, key=lambda i: ("fails", "unknown", "held", "proven").index(i.answer)):
            x = y = None
            if i.answer == "fails" and i.run:
                x, y = (i.run.value(f"{s}.{i.text}", i.cycle) for s in equal.SIDES)
                i.values = self.values(i, i.run, i.cycle)
                i.gives = [None if v is None else str(v) for v in (x, y)]
                said = f"{i.text} differs in cycle {i.cycle}, and never sooner: the first version gives {x}, the second {y}."
                self.record(i, i.run, f"{i.text} differs in cycle {i.cycle}", said, i.cycle)
                inputs = ", ".join(f"{n} = {i.run.value(n, i.cycle)}" for n in self.net.ports if n not in (self.clock_name, self.reset) and i.run.value(n, i.cycle) is not None)
                self.messages.append({"level": "error", "file": None, "line": None, "cycle": i.cycle, "code": "differs", "text": said, "more": f"Inputs in that cycle: {inputs}." if inputs else ""})
                first = first or said
            i.says = {"proven": "The same in every run, for every input.", "held": f"The same in the first {i.depth} cycles{' after the reset' if self.after else ''} for every input. Not a proof: they could differ later.",
                      "fails": f"Differs in cycle {i.cycle}: {x} and {y}.", "unknown": i.because or "No answer."}[i.answer]
        if p.conflict is not None:
            answer, status = "The assumptions contradict each other, so nothing was compared.", "unknown"
        elif fails:
            answer, status = f"Not the same. {first or 'They differ in cycle ' + str(fails[0].cycle) + '.'}", "fail"
        elif held or lost:
            depth = min((i.depth for i in held), default=0)
            answer, status = (f"No difference within {depth} cycles, for every input. This is not a proof that they are the same: {len(held)} of {len(outs)} outputs could still differ later." if not lost
                              else f"Couldn't tell for {len(lost)} of {len(outs)} outputs: {lost[0].because or 'there was no answer'}"), "unknown"
        else:
            answer, status = f"The same: {'all ' + str(len(outs)) + ' outputs are' if len(outs) > 1 else 'the output is'} equal in every run, for every input{' that keeps to the assumptions' if extra else ''}. This is proven.", "pass"
        self.about_time()
        if begin:
            self.caveats.append(f"Registers without a starting value begin with the same unknown value in both versions where they have the same name: {', '.join(i.text for i in begin[:8])}{'…' if len(begin) > 8 else ''}.")
        if getattr(self, "dropped", False):
            self.caveats.append("The asserts, assumes and covers inside the two versions were left out of this. An input that the design never gets counts too, unless a rule excludes it: assume(EXPRESSION).")
        return {"status": status, "answer": answer, "messages": self.messages, "views": self.views, "outputs": self.outputs, "caveats": self.caveats,
                "numbers": [{"name": n, "value": v, "source": s} for n, v, s in (("Outputs proven equal", sum(i.answer == "proven" for i in outs), "proven"), ("Outputs that differ", len(fails), "counted"),
                                                                                  ("Equal so far, not proven", len(held), "counted")) if v],
                "tables": [{"title": f"Each output, first {self.top}, then {title}", "columns": ["Output", "Answer", "What that means"], "source": "counted",
                            "rows": [[i.text, {"proven": "Same", "held": "Same so far", "fails": "Differs", "unknown": "Couldn't tell"}[i.answer], i.says] for i in outs]}],
                "data": {"versions": [self.top, title], "outputs": [{"name": i.text, "answer": i.answer, "cycle": i.cycle, "depth": i.depth, "gives": getattr(i, "gives", None), "values": getattr(i, "values", []),
                                                                    "run": getattr(i, "file_of_run", None)} for i in outs], "assumed": [i.text for i in extra], "cycles": self.cycles}}
