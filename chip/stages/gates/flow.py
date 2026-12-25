"""The two runs of Yosys behind a netlist. The first reads the design and stops where it still has adders and memories; the second makes the process's cells of
that. In between it is decided which memories to build from registers. Each run leaves the design as JSON, which the other files here read."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from chipsuite import Refused, asks

from . import reader

SAID = re.compile(r"^(?:(?P<file>[^\s:][^:]*):(?P<line>\d+): )?(?P<level>Warning|ERROR): (?P<text>.*)$", re.M)
OPERATORS = "t:$print t:$check t:$assert t:$assume t:$cover t:$live t:$fair"
FF = re.compile(r"\$(s|a|ad|al|sd|dffsr|_)?(d?ff|ff|dlatch|sr|FF|DFF|SDFF|ALDFF|DLATCH)")


def quoted(path) -> str:
    text = str(path)
    if '"' in text or "\n" in text or ";" in text:
        raise Refused(f"Yosys can't be given the path {text}. Rename it without quotes and semicolons.")
    return f'"{text}"'


@dataclass
class Read:
    """A design after the first run. `source` is the design as written, `words` after it was tidied but before gates, both {module: netlist}."""
    top: str
    source: dict
    words: dict
    memories: list
    plain: object = None                                                # the reader.Plain, when Verilator read it
    why_plain: str = ""
    said: str = ""
    lost: list = field(default_factory=list)                            # parameters of chip.json that this block doesn't have


def modules(file) -> dict:
    try:
        return json.loads(Path(file).read_text())["modules"]
    except (OSError, ValueError) as err:
        raise Refused(f"Yosys ended without the netlist it should have written ({err}).") from None


def words_of(value) -> str:
    return str(value) if isinstance(value, int) else f'"{value}"'


def shown(path, d) -> str:
    try:
        return str(Path(path).resolve().relative_to(d.path))
    except ValueError:
        return str(path)


def yosys(job, name, lines, seconds):
    script = job.out / f"{name}.ys"
    script.write_text("\n".join(lines) + "\n")
    code, said = job.call([job.tool("yosys"), "-Q", "-T", "-s", script], seconds)
    if code is None:
        raise Refused(f"Yosys took over {seconds // 60} minutes and was stopped. Try a smaller block, or smaller parameters.", asks("top"))
    return code, said


def first(job, top, parameters, out, choice="auto", flat=False) -> Read:
    """Read the design and tidy it. Yosys reads it when it can; otherwise Verilator does, and hands over plain Verilog."""
    d = job.design
    has = {p for f in d.files for m in d.modules[f] if m["name"] == top for p in m["params"]}
    given, lost = {k: v for k, v in parameters.items() if k in has}, [k for k in parameters if k not in has]
    include = [f"-I{quoted(p)}" for p in d.includes()]
    for k, v in d.defines.items():
        if not re.fullmatch(r"[\w'.+-]*", str(v)):
            raise Refused(f"defines: {k} should have a plain value.")
    defines = [f"-D{k}={v}" for k, v in d.defines.items()]
    said, why = "", ""
    if choice != "verilator":
        read = [" ".join(["read_verilog -sv", *include, *defines, quoted(f)]) for f in d.sources()]
        code, said = coarse(job, "read", [*read, " ".join([f"hierarchy -check -top {top}", *(f"-chparam {k} {words_of(v)}" for k, v in given.items())])], out, flat)
        if not code:
            return Read(top, modules(out / "source.json"), modules(out / "words.json"), memories(out), said=said, lost=lost)
        why = next((f"{shown(m['file'], d) + ':' + m['line'] + ': ' if m['file'] else ''}{m['text']}" for m in SAID.finditer(said) if m["level"] == "ERROR"), "it stopped without saying why")
        if choice == "yosys":
            raise Unreadable(said, None)
    verilator = next((t.path for t in job.stage.tools() if t.name == "verilator"), None)
    if not verilator:
        raise Unreadable(said, None)
    job.say("Yosys can't read all of this SystemVerilog, so Verilator does…")
    tree = out / "tree"
    tree.mkdir(exist_ok=True)
    text = lambda v: str(v) if isinstance(v, int) else f'"{v}"'         # noqa: E731
    code, told = job.call([verilator, "--json-only", "--no-json-edit-nums", "--Mdir", tree, "--prefix", "V", "-Wno-fatal", "-Wno-lint", "--top-module", top, *(f"-I{p}" for p in d.includes()),
                           *(f"-D{k}={v}" for k, v in d.defines.items()), *(f"-G{k}={text(v)}" for k, v in given.items()), *d.sources()], 300)
    if code is None:
        raise Refused("Verilator took over 5 minutes and was stopped.")
    if code or not (tree / "V.tree.json").is_file():
        raise Unreadable(told, "verilator")
    plain = reader.plain(tree / "V.tree.json", tree / "V.tree.meta.json")
    (out / "plain.v").write_text(plain.text)
    for f in tree.iterdir():
        f.unlink()
    tree.rmdir()
    code, said = coarse(job, "read", [f"read_verilog -sv {quoted(out / 'plain.v')}", f"hierarchy -check -top {top}"], out, flat)
    if code:
        raise Unreadable(said, plain)
    return Read(top, modules(out / "source.json"), modules(out / "words.json"), memories(out), plain, why, said, lost)


class Unreadable(Exception):
    """Neither could read the design: what was said, and by whom."""

    def __init__(self, said, by):
        super().__init__("the design can't be read")
        self.said, self.by = said, by


def coarse(job, name, read, out, flat):
    # A chip's registers hold anything when it is switched on, so a first value given in the source must not be relied on. Only a memory that nothing writes keeps its own
    # -nofsm: a state machine keeps the states it was written with. Yosys would number them anew, and its register would no longer be one the source has
    code, said = yosys(job, name, [
        *read, "proc", f"delete {OPERATORS}", f"write_json {quoted(out / 'source.json')}", "setattr -unset init w:*", f"write_rtlil {quoted(out / 'source.il')}",
        "synth -run coarse:fine -nordff -nofsm" + (" -flatten" if flat else ""), f"write_json {quoted(out / 'words.json')}", f"write_rtlil -readable {quoted(out / 'words.il')}",
        "memory_dff", f"write_json {quoted(out / 'clocked.json')}"], 600)
    return code, said


def number(bits) -> int:
    return int(bits, 2) if re.fullmatch("[01]+", bits) else 0


def memories(out) -> list[dict]:
    """Every memory that is left, with its ports. A read is `clocked` when it goes through a register that an SRAM could have inside."""
    found = []
    later = {(m, c): x for m, mod in modules(out / "clocked.json").items() for c, x in mod["cells"].items() if x["type"] == "$mem_v2"}
    for m, mod in modules(out / "words.json").items():
        for c, x in mod["cells"].items():
            if x["type"] != "$mem_v2":
                continue
            p = x["parameters"]
            then = later.get((m, c), x)["parameters"]
            reads = number(p["RD_PORTS"])
            found.append({"module": m, "cell": c, "name": p["MEMID"].lstrip("\\"), "words": number(p["SIZE"]), "width": number(p["WIDTH"]), "reads": reads, "writes": number(p["WR_PORTS"]),
                          "clocked": then["RD_CLK_ENABLE"][-reads:].count("1") if reads else 0, "src": x["attributes"].get("src", "")})
            found[-1]["bits"] = found[-1]["words"] * found[-1]["width"]
    return found


def marked(text, built, kept) -> str:
    """The first run's design with a number on each memory: one that is to be built from registers, or one that stays whole. The format is one statement to a line."""
    at, out = None, []
    want = {(m["module"], m["cell"]): (word, i) for word, chosen in (("built", built), ("kept", kept)) for i, m in enumerate(chosen, 1)}
    for line in text.splitlines():
        words = line.split(" ")
        if line.startswith("module "):
            at = words[1].lstrip("\\")
        elif line.startswith("  cell $mem_v2 "):
            k = want.get((at, words[4].lstrip("\\")))
            if k:
                out.append(f"  attribute \\{k[0]} {k[1]}")
        out.append(line)
    return "\n".join(out) + "\n"


def box_name(m) -> str:
    return f"memory_{re.sub(r'[^A-Za-z0-9_]', '_', m['name'])}_{m['words']}x{m['width']}"


def second(job, got, lib, built, kept, out, aim="speed", period_ns=None) -> tuple[dict, dict, str]:
    """Cells of the process: (just before ABC, after it, what was said). Before ABC every gate still has its line; ABC then makes the logic between the registers anew.
    A memory that stays whole becomes a box, memory_NAME_WORDSxWIDTH, with the pins of Yosys's own memory."""
    p = lib.process
    (out / "chosen.il").write_text(marked((out / "words.il").read_text(), built, kept))
    dont = "".join(f" -dont_use {c}" for c in p.dont)
    libs = lib.unzipped(out)
    (out / "constr").write_text(f"set_driving_cell {p.driver}\nset_load {p.load_ff}\n")
    lines = [f"read_rtlil {quoted(out / 'chosen.il')}"]
    for i, m in enumerate(built, 1):
        lines += ["setattr -set was 1 */c:*", f"memory_map */a:built={i}", f'setattr -set src "@memory{i}" */c:* */a:was=1 %d', "setattr -unset was */c:*"]
    flops = next(f for f, name in zip(libs, p.libs) if name == p.flops)
    abc = "abc" + "".join(f" -liberty {quoted(f)}" for f in libs) + dont + (f" -constr {quoted(out / 'constr')}" if aim == "speed" else "") + (f" -D {period_ns * 1000:g}" if period_ns else "")
    (hi, hp), (lo, lp) = p.ties
    lines += ["setattr -unset init w:*", "opt -full", "techmap", "opt -fast", f"techmap -map {quoted(lib.at / p.latches)}", f"dfflibmap{dont} -liberty {quoted(flops)}", "opt -fast", "clean",
              f"write_json {quoted(out / 'before.json')}", abc, "clean", *(f"chtype -set {box_name(m)} */a:kept={i}" for i, m in enumerate(kept, 1)), f"hilomap -singleton -hicell {hi} {hp} -locell {lo} {lp}", "clean", f"write_json {quoted(out / 'gates.json')}",
              f"write_verilog -noattr {quoted(out / 'gates.v')}", f"write_rtlil {quoted(out / 'gates.il')}", "check"]
    job.say(f"Turning {got.top} into {p.name} cells…")
    code, said = yosys(job, "gates", lines, 1800)
    if code:
        why = next((m["text"] for m in SAID.finditer(said) if m["level"] == "ERROR"), said.strip().splitlines()[-1] if said.strip() else "it said nothing")
        raise Refused(f"Yosys stopped while making cells: {why}")
    return modules(out / "before.json"), modules(out / "gates.json"), said
