"""RTL: why a program is slow on a hardware design whose source is available, followed cycle by cycle in simulation. See docs/PERF_RTL.md."""
from __future__ import annotations

from backends import Ready, Request

TITLE = "RTL simulation"
SUFFIXES = (".tva", ".matmul")            # a design that runs .c or .cpp files is named with --target, so ordinary C still goes to the CPU without asking
ENERGY_NEEDS = "how often each wire changes, which a recording here already has, times the energy of each cell, which needs the design synthesised for a named process; until it is laid out the wires' own part is a guess"
DEPTHS = [
    {"depth": 4, "names": r"\b(rtl|verilog|systemverilog|vortex|tiny(-| )?(gpu|tpu)?|open ?source (cpu|gpu|core)|own chip|custom chip|fpga|asic)\b", "state": "simulated", "can": "every cycle and every wait of a program on a design whose source you have",
     "cannot": "a chip whose source isn't public, or the clock a real one would reach", "do": "`python3 explorer.py hardware rtl` for the designs there are, then why FILE --on rtl --target ID", "next": "Describe your design as docs/PERF_RTL.md says",
     "proof": ["perf/backends/rtl/tests/test_rtl.py::RunTest.test_a_record_is_valid_and_exact"]},
]


def ready() -> Ready:
    from . import build
    try:
        build.verilator()
    except build.Unavailable as err:
        return Ready(False, "Verilator isn't installed.", str(err).split(": ", 1)[-1])
    return Ready(True)


def targets() -> list[dict]:
    """Every design whose description is complete. Only designs with public source can be here: no NVIDIA or Apple chip is."""
    from . import design
    out = []
    for name in sorted(design.names(), key=lambda n: n != "tiny"):
        try:
            d = design.load(name)
        except design.Wrong:
            continue
        out += [{"id": t, "name": v["name"], "source": "simulated"} for t, v in d.get("TARGETS").items()]
    return out


def why(request: Request) -> dict:
    from . import explain
    return explain.why(request)


def prove(slow, fixed, case) -> dict:
    from . import explain
    return explain.prove(slow, fixed, case)


def look(record, ask) -> dict:
    """Single cycles of a record, for perf/mcp.py: ask has `what`, and from, to, names, unit, line and cause as they apply."""
    from . import explain, view
    note, what = explain.kept(record["recording"]), ask["what"]
    if what == "names":
        return {"signals": view.overview(note)["signals"]}
    if what == "longest":
        got = view.longest(note, ask.get("line"), None, ask.get("cause"))
        return {"found": got and {**got, "why": view.overview(note)["rules"].get(got["rule"])}}
    if "from" not in ask or "to" not in ask:
        raise ValueError(f"{what} needs from and to.")
    if what == "signals":
        names = view.chosen(note, ask.get("names", "").replace(",", " ").split())
        if not names:
            raise ValueError("signals needs names. what: names lists them.")
        return view.signals(note, names, ask["from"], ask["to"])
    got = view.rows(note, ask["from"], ask["to"], ask.get("unit"), most=200)
    rules = view.overview(note)["rules"]
    return {**got, "rules": {k: rules[k] for k in {w[2] for r in got["rows"] for w in r["waits"]} | {e["rule"] for e in got["empty"]}}}


def lower(ask) -> dict:
    """A document of lower/FORMAT.md: {file, function, target} for a program on a design, or {design, target} for the design itself. `only` lists the forms
    wanted by id, or is ["all"]; the ones left out are named in `missing`, each with its `form` id."""
    from . import forms
    if ask.get("design"):
        return forms.hardware(ask["design"], ask.get("target"), ask.get("only") or ())
    return forms.program(ask["file"], ask.get("target"), ask.get("function"), ask.get("only") or ())
