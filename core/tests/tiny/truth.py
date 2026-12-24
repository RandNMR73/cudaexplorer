"""The model against a core whose inside can be read: the tiny accelerator of perf/backends/rtl, simulated from its Verilog.

    python3 core/tests/tiny/truth.py            simulate the programs here (needs Verilator), compare every settled cycle, and keep what the hardware did in truth.json
    python3 core/tests/tiny/truth.py --kept     compare with what was kept, without a simulator

Its core starts one instruction a cycle in order, so this tests how the model counts slots, queues, units and results. It can't test anything out of order.
"""
import importlib.util
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
NAMES = ("chain", "divider", "far", "near", "behind")


def model():
    spec = importlib.util.spec_from_file_location("pipe_model", ROOT / "core/model.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def v(x, unit=""):
    return {"value": x, "unit": unit, "kind": "documented", "source": "perf/backends/rtl/designs/tiny/core.sv"}


# read from core.sv and tiny.sv, line by line: nothing here was fitted
CHIP = {
    "id": "tiny", "name": "Tiny vector accelerator", "cores": [{"id": None, "name": "Core", "order": "in", "rewrite": "waits"}],
    "pipeline": [
        {"id": "issue", "stage": "middle", "name": "Start", "kind_of": "width", "width": v(1, "instructions")},
        {"id": "lq", "stage": "back", "name": "Load and store queue", "kind_of": "queue", "order": "in", "size": v(4, "instructions"), "width": v(1, "instructions"), "held": ["renamed", "issued"], "takes": ["near", "far", "put"], "next": ["port", "out"]},
        {"id": "alu", "stage": "back", "name": "Adders", "kind_of": "unit", "takes": ["add"]},
        {"id": "mul", "stage": "back", "name": "Multipliers", "kind_of": "unit", "takes": ["mul"]},
        {"id": "div", "stage": "back", "name": "Divider", "kind_of": "unit", "takes": ["div"], "rate": v(1 / 17)},      # taken from its start until 17 cycles later
        {"id": "port", "stage": "back", "name": "Scratchpad port", "kind_of": "unit", "takes": ["near", "put"]},
        {"id": "out", "stage": "back", "name": "Loads out in main memory", "kind_of": "unit", "count": v(4), "takes": ["far"], "rate": v(1 / 42)}],
    "work": [{"id": k, "name": k, "latency": v(n, "cycles")} for k, n in (("add", 2), ("mul", 4), ("div", 17), ("near", 2), ("far", 42), ("put", 1))]}
KIND = {"vmul": "mul", "vdiv": "div", "vld": "near", "mld": "far", "vst": "put"}


def program(name):
    """The loop of a .tva file as the model takes it."""
    body = re.search(r"\n  loop x3\n(.*?)\n  endloop", (HERE / f"{name}.tva").read_text(), re.S)[1]
    out = []
    for text in (x.strip() for x in body.splitlines()):
        op, regs = text.split()[0], re.findall(r"\b[v]\d+", text)
        out.append({"class": KIND.get(op, "add"), "text": text, "uses": regs if op == "vst" else regs[1:], "defs": [] if op == "vst" else regs[:1]})
    return out


def simulated(name):
    """What the hardware did, cycle by cycle: from perf/backends/rtl, which records its signals."""
    sys.path[:0] = [str(ROOT), str(ROOT / "perf")]
    from perf.backends.rtl import explain, view
    note = explain.run(HERE / f"{name}.tva", target="tiny")
    if note["wrong"] or not note["done"]:
        raise SystemExit(f"{name}: {note['wrong'] or 'the simulation did not end'}")
    end, names = note["cycles"], ["issue[0]", "lq_n[0]", "mq_n[0]", "id_pc[0]", "src_busy[0]", "w_div[0]", "w_lq[0]", "w_lq_bank[0]", "running[0]"]
    got, line = view.signals(note, names, 0, end)["signals"], {}
    for n in names:
        changes, value, row, at = got[n]["changes"], 0, [], 0
        for c in range(end):
            while at < len(changes) and changes[at][0] <= c:
                value, at = changes[at][1], at + 1
            row.append(value if isinstance(value, int) else int(value, 16))
        line[n.partition("[")[0]] = row
    return line


def settled(line, size, turns):
    """The cycles of whole turns in the middle of the run: from the loop's first instruction in turn `turns` / 2 until 20 turns later."""
    starts = [c for c, (i, p) in enumerate(zip(line["issue"], line["id_pc"])) if i]
    first = next(k for k in range(len(starts)) if [line["id_pc"][c] for c in starts[k:k + size]] == [line["id_pc"][c] for c in starts[k + size:k + 2 * size]])
    a = first + size * (turns // 2)
    return starts[a], starts[a + 20 * size]


def compare(name, line):
    prog = program(name)
    turns = int(re.search(r"\.param n (\d+)", (HERE / f"{name}.tva").read_text())[1])
    a, b = settled(line, len(prog), turns)
    m = model()
    r = m.run(CHIP, None, [dict(x) for x in prog], turns, keep=(turns // 2, 1), points=10 ** 9)
    q = next(x for x in r["queues"] if x["id"] == "lq")
    start = r["life"][0]["renamed"]
    mine = [q["over"][c - 1] for c in range(start, start + b - a)]      # the model gives the end of a cycle and the signal its beginning
    real = line["lq_n"][a:b]
    why = {"wait:result": sum(line["src_busy"][a:b]), "wait:unit": sum(line["w_div"][a:b]), "back:lq": sum(line["w_lq"][a:b]) + sum(line["w_lq_bank"][a:b])}
    if mine != real:
        n = next(i for i, (x, y) in enumerate(zip(mine, real)) if x != y)
        print(f"{name}: first differs {n} cycles in: {real[n]} in the hardware, {mine[n]} in the model")
    share = (b - a) / 20
    got = {k: v_ / r["slot_total"] * r["cycles"] for k, v_ in r["slots"].items()}
    return {"name": name, "real": share, "model": r["cycles"], "same": sum(x == y for x, y in zip(mine, real)) / len(real), "most": (max(real), q["most"]), "usual": (sum(real) / len(real), sum(mine) / len(real)),
            "waits": {k: (round(x / 20, 3), round(got.get(k, 0), 3)) for k, x in why.items() if x or got.get(k)}}


def main():
    keep = HERE / "truth.json"
    if "--kept" in sys.argv:
        lines = json.loads(keep.read_text())
    else:
        lines = {n: simulated(n) for n in NAMES}
        keep.write_text(json.dumps(lines, separators=(",", ":")))
    print("program     cycles a turn        queue, on average    same in     why it waits, cycles a turn (hardware, model)")
    print("            hardware  model      hardware  model      so many cycles")
    for n in NAMES:
        c = compare(n, lines[n])
        print(f"{n:<11}{c['real']:>9.2f}{c['model']:>7.2f}{c['usual'][0]:>14.2f}{c['usual'][1]:>7.2f}{c['same']:>12.0%}      {c['waits']}")


if __name__ == "__main__":
    main()
