"""Abacus: a small matrix accelerator to run, look inside and change. docs/CHIP.md is about using it, docs/PERF_RTL.md about what each name here means."""
import random
import re

from . import tiler

TITLE = "Abacus, a small matrix accelerator"
ABOUT = "A grid of int8 multiply-accumulate units, a scratchpad in banks, one data mover and a list of commands. Written for this tool."
SOURCE = {"files": ["types.sv", "grid.sv", "chip.sv", "top.sv"], "licence": "this repository's"}
SUFFIXES = (".matmul",)
ROW = "command"
TOP, CLOCK, RESET, DONE = "abacus", "clk", "rst", "done"
READABLE = ["abacus", "chip", "memory"]
TARGETS = {"abacus": {"name": "Abacus", "flags": []}}
MAX_CYCLES = 4_000_000
CLOCK_HZ = 1e9                              # only to draw a run in seconds; this design was never made into a chip
PARAMS = {
    "GRID": {"default": 8, "values": [2, 4, 8, 16, 32], "about": "rows and columns of multiply-accumulate units"},
    "PAD_KB": {"default": 16, "values": [1, 2, 4, 8, 16, 32, 64, 128, 256], "about": "scratchpad, in KB"},
    "BANKS": {"default": 4, "values": [1, 2, 4, 8, 16, 32, 64], "about": "banks of the scratchpad, each with one port"},
    "MEM_BW": {"default": 16, "values": [1, 2, 4, 8, 16, 32, 64, 128], "about": "main memory's most bytes in a cycle"},
    "MEM_LATENCY": {"default": 40, "about": "cycles from asking main memory to its first bytes, 1 to 1000"},
    "OVERLAP": {"default": 1, "values": [0, 1], "about": "1: a tile starts right behind the last one. 0: it waits until those sums have crossed the grid"}}
SET = {}
INDEX = {}

CHIP = ("running start start_mul g_busy g_at g_last step moving m_busy m_store m_hold m_at m_left ask ask_store room read_a have_a m_write a_ok b_ok").split()
AROUND = "at op row late who active need_load need_sums w_mover_bank w_same_bank w_command w_late w_bytes w_storing w_order w_sums w_row w_out sums_last done".split()
SIGNALS = {**{n: "abacus." + n for n in AROUND}, **{n: "abacus.chip." + n for n in CHIP}}
WINDOW = {n: "abacus.chip." + n for n in "k a_row b_row a_bank b_bank m_bank m_pad a_now b_now row_in row_out sums_in".split()} | {"ends": "abacus.ends"}       # they change every cycle: only in the window

STAGES = [{"name": "Queue", "at": "running", "tag": "at", "pc": "at"},
          {"name": "Held", "at": "m_hold", "tag": "m_at"},
          {"name": "Latency", "at": "ask and !ask_store", "tag": "at", "after": 1},
          {"name": "Move", "at": "m_busy and !late and !m_hold", "tag": "m_at"},
          {"name": "Multiply", "at": "start_mul", "tag": "at", "after": 1},
          {"name": "Done", "at": "row and m_left == 1", "tag": "m_at", "end": True, "after": 1},
          {"name": "Done", "at": "g_last", "tag": "g_at", "end": True, "after": 1},
          {"name": "Done", "at": "start and op >= 3", "tag": "at", "end": True}]

ADVICE = {
    "memory": {"try": "Raise MEM_BW for bytes that arrive too slowly, lower MEM_LATENCY for first bytes that come late, or raise PAD_KB if panels are fetched again."},
    "transfer": {"try": "The data mover takes one scratchpad row a cycle. A larger GRID makes the row wider; more PAD_KB saves loads that are repeated."},
    "sharing": {"try": "Use 4 BANKS or more, so that A, B and the panel being loaded each have their own port."},
    "dependency": {"try": "Set OVERLAP to 1, so that a tile starts right behind the last one. If it is, give each tile more steps (a larger K), or use a smaller GRID: the last step of a tile takes 2 x GRID cycles to cross it."},
    "divergence": {"try": "Use a GRID that divides M and N, or sizes that are a multiple of it."},
    "frontend": {"try": "Give each command more work: more steps for a multiply (a larger K, or more PAD_KB when K is split)."}}


def configure(s):
    """What else follows from the parameters, and which combinations can't work."""
    grid, bw = s["GRID"], s["MEM_BW"]
    rows = s["PAD_KB"] * 1024 // grid
    if rows < s["BANKS"]:
        raise ValueError(f"A scratchpad of {s['PAD_KB']} KB has {rows} rows of {grid} bytes, one byte for each row of the grid. They can't be split into {s['BANKS']} banks. "
                         f"Use {rows} banks or fewer, or a larger PAD_KB.")
    if not 1 <= s["MEM_LATENCY"] <= 1000:
        raise ValueError(f"MEM_LATENCY can't be {s['MEM_LATENCY']}: main memory can't answer in the cycle it is asked, and this follows at most 1000 cycles.")
    # what holds a row up: the memory's width, or the mover's own one row a cycle
    load = ("memory", "main memory: loading, limited by its bandwidth") if bw < grid else ("transfer", "data mover: loading, limited to one row a cycle")
    store = ("memory", "main memory: storing earlier sums, limited by its bandwidth") if bw < 4 * grid else ("transfer", "data mover: storing earlier sums, limited to one row a cycle")
    load_cycles, store_cycles = max(1, grid // bw), max(1, 4 * grid // bw)
    out = (store[0], store[1].replace("storing earlier sums", "the last tile's sums are still going out"))
    mover = ["m_busy", "m_store", "m_at", "m_left", "row"]
    return {
        "ISSUE": {
            "unit": "grid", "kind": "grid", "slot": "grid", "alive": "running", "fires": "step", "pc": "who", "tag": "who",
            "lanes": grid * grid, "active": "active", "lanes_word": "units at the grid's edge with no numbers",
            "work": [{"when": "step", "cause": "compute", "detail": "a step of a multiply"}],
            "waits": [
                {"when": "w_row", "cause": "dependency", "detail": "this tile is so short that the last one's sums aren't ready to go", "by": "m_at", "signals": ["w_row", "room", "m_hold", "moving", "step"]},
                {"when": "w_out", "cause": out[0], "detail": out[1], "by": "m_at", "signals": ["w_out", "room", *mover]},
                {"when": "w_mover_bank", "cause": "sharing", "detail": "bank conflict: the data mover writes to a bank the grid reads", "by": "m_at", "signals": ["w_mover_bank", "m_write", "a_ok", "b_ok", "m_bank", "a_bank", "b_bank"]},
                {"when": "w_same_bank", "cause": "sharing", "detail": "bank conflict: A and B are in one bank", "signals": ["w_same_bank", "read_a", "have_a", "a_bank", "b_bank"]},
                {"when": "w_command", "cause": "frontend", "detail": "command order: one command starts in a cycle", "signals": ["w_command", "start", "at", "op"]},
                {"when": "w_late", "cause": "memory", "detail": "main memory: latency, no bytes have come yet", "by": "m_at", "signals": ["w_late", "late", "need_load", *mover]},
                {"when": "w_bytes", "cause": load[0], "detail": load[1], "by": "m_at", "signals": ["w_bytes", "need_load", *mover]},
                {"when": "w_storing", "cause": store[0], "detail": store[1], "by": "m_at", "signals": ["w_storing", *mover]},
                {"when": "w_order", "cause": "frontend", "detail": "command order: a multiply that has its numbers is behind a command that waits for the mover", "by": "m_at", "signals": ["w_order", "op", "need_load", *mover]},
                {"when": "w_sums", "cause": "dependency", "detail": "the last steps are still crossing the grid", "signals": ["w_sums", "moving", "op", "need_sums", "sums_last", "ends"]}],
            "idle": [{"when": "!running", "cause": "launch", "detail": "starting and stopping", "signals": ["running", "done"]}]},
        "PARTS": [
            {"unit": "main memory", "kind": "memory", "parent": "chip", "busy": "m_busy and !late and !m_hold", "waits": [
                {"when": "late", "cause": "memory", "detail": "asked, and the first bytes are on their way", "signals": ["late"]},
                {"when": "running", "cause": "frontend", "detail": "nothing is asked of it", "signals": ["m_busy"]}]},
            {"unit": "data mover", "kind": "data mover", "parent": "chip", "busy": "m_busy and !late and !m_hold", "waits": [
                {"when": "late", "cause": "memory", "detail": "waiting for main memory's first bytes", "signals": ["late"]},
                {"when": "m_hold or op == 2 and !start and (g_busy or moving)", "cause": "dependency", "detail": "the sums it is to store aren't finished", "signals": ["m_hold", "op", "moving"]},
                {"when": "op == 1 and g_busy", "cause": "frontend", "detail": "its next command is behind a multiply", "signals": ["op", "g_busy"]},
                {"when": "running", "cause": "frontend", "detail": "commands starting", "signals": ["start"]}]},
            {"unit": "commands", "kind": "command list", "parent": "chip", "busy": "start", "waits": [
                {"when": "op == 1", "cause": "compute", "detail": "a multiply waits for the grid", "signals": ["op", "g_busy"]},
                {"when": f"op == 2 and {int(not s['OVERLAP'])} and (g_busy or moving)", "cause": "dependency", "detail": "a store waits for its sums", "signals": ["op", "moving"]},
                {"when": "m_busy", "cause": "transfer", "detail": "the next command waits for the data mover", "signals": ["op", "m_busy"]},
                {"when": "running", "cause": "launch", "detail": "the end waits for the grid", "signals": ["op"]}]},
            {"unit": "scratchpad", "kind": "scratchpad", "parent": "chip", "busy": "m_write or read_a or step"}],
        "MOVES": [
            {"from": "main memory", "to": "scratchpad", "bytes": f"{grid} * (row and !m_store)", "most": min(bw, grid)},
            {"from": "scratchpad", "to": "grid", "bytes": f"{2 * grid} * step", "most": 2 * grid},
            {"from": "grid", "to": "main memory", "bytes": f"{4 * grid} * (row and m_store)", "most": min(bw, 4 * grid)}],
        "LIMITS": [
            {"reason": f"every one of the {grid * grid} multipliers working in every cycle", "all": "active * step", "per": grid * grid},
            {"reason": "main memory and the data mover moving the bytes these commands ask for", "all": f"row * ({store_cycles} if m_store else {load_cycles})"}],
        "NOTES": [f"Main memory is a model: at most {bw} bytes in a cycle, and {s['MEM_LATENCY']} cycles to the first ones. A store waits only until its bytes are taken.",
                  "The matrices are already in panels in main memory when the run starts. Packing them isn't counted.",
                  "When the grid waits for the data mover and for its own last steps at once, the cycle is given to the one that ends later.",
                  "A cycle is named after what held the grid in that cycle. The part of a load that a multiply hides isn't counted, though it makes the load end later."]}


globals().update(configure({k: p["default"] for k, p in PARAMS.items()}))


def asked(source) -> dict:
    """{M, K, N, seed, line} from a .matmul file: one line, `matmul M K N`, and `seed S` after it if the numbers are to be others."""
    got = None
    for line, s in enumerate(source.splitlines(), 1):
        s = s.split("#")[0].strip()
        if not s:
            continue
        m = re.fullmatch(r"matmul\s+(\d+)\s+(\d+)\s+(\d+)(?:\s+seed\s+(\d+))?", s)
        if not m or got:
            raise ValueError(f"Line {line}: " + ("there is one matmul in a file already." if got else "it should be `matmul M K N`, for C (M x N) = A (M x K) x B (K x N)."))
        got = {"M": int(m[1]), "K": int(m[2]), "N": int(m[3]), "seed": int(m[4] or 1), "line": line}
    if not got:
        raise ValueError("There is no `matmul M K N` in this file.")
    return got


def load(path, function, inputs, threads):
    w = asked(path.read_text())
    for k, v in inputs.items():
        if k not in ("M", "K", "N", "seed"):
            raise ValueError(f"There is no input {k}. There are M, K, N and seed.")
        w[k] = v
    m, k, n = w["M"], w["K"], w["N"]
    p = tiler.plan(m, k, n, SET)
    rng, grid = random.Random(w["seed"]), SET["GRID"]
    a, b = ([v - 256 if v > 127 else v for v in rng.randbytes(size)] for size in (m * k, k * n))
    memory = tiler.panels(a, m, k, p["i_n"], grid, True) + tiler.panels(b, k, n, p["j_n"], grid, False)
    return {"memories": {"abacus.commands": tiler.pack(p["commands"]), "abacus.ahead": bytes(p["ahead"]), "abacus.memory.bytes": memory},
            "rows": [{"pc": i, "line": w["line"], "text": tiler.text(c)} for i, c in enumerate(p["commands"])],
            "function": "matmul", "inputs": {x: w[x] for x in ("M", "K", "N", "seed")}, "generated": True,
            "check": ["abacus.memory.bytes", "abacus.unit_n", "abacus.bank_n"], "a": a, "b": b, "plan": p, "set": dict(SET)}


def product(loaded, dumps) -> list:
    """C as the chip wrote it, row by row, out of its tiles."""
    w, p, grid, words = loaded["inputs"], loaded["plan"], loaded["set"]["GRID"], dumps["abacus.memory.bytes"]
    base, out = p["base"]["C"] // 4, []
    for r in range(w["M"]):
        for j in range(p["j_n"]):
            at = base + ((r // grid) * p["j_n"] + j) * grid * grid + r % grid * grid
            out += [v - (1 << 32) if v >> 31 else v for v in words[at:at + min(grid, w["N"] - j * grid)]]
    return out


def reference(a, b, m, k, n) -> list:
    """The product by the definition, from the matrices as they were made: it knows nothing of tiles, panels or the chip."""
    columns = [b[j::n] for j in range(n)]
    return [sum(x * y for x, y in zip(a[i * k:(i + 1) * k], col)) for i in range(m) for col in columns]


def check(loaded, dumps):
    w = loaded["inputs"]
    want, got = reference(loaded["a"], loaded["b"], w["M"], w["K"], w["N"]), product(loaded, dumps)
    bad = [i for i, (x, y) in enumerate(zip(want, got)) if x != y]
    if bad or len(want) != len(got):
        r, c = divmod(bad[0], w["N"])
        return f"{len(bad):,} of {len(want):,} results are wrong. The first is row {r}, column {c}: {got[bad[0]]}, and it should be {want[bad[0]]}."
    done, need = sum(dumps["abacus.unit_n"]), w["M"] * w["K"] * w["N"]
    return None if done == need else f"The grid did {done:,} multiplies, and this work needs {need:,}."


answer = product


def counted(loaded, dumps) -> list:
    """Units the hardware's own counters were kept for: the cycles in which each worked."""
    grid = loaded["set"]["GRID"]
    return [*({"unit": f"unit {i // grid},{i % grid}", "kind": "multiply-accumulate unit", "parent": "grid", "cycles": v} for i, v in enumerate(dumps["abacus.unit_n"])),
            *({"unit": f"bank {i}", "kind": "scratchpad bank", "parent": "scratchpad", "cycles": v} for i, v in enumerate(dumps["abacus.bank_n"]))]
