"""A multiply-accumulate grid with a list of commands and no processor: shows that a description needs no program counter, and what a change of size takes."""
import re

TITLE = "Test grid"
ABOUT = "N x N multiply-accumulate units, a scratchpad, a data mover and four commands. Only for the tests."
SOURCE = {"files": ["grid.sv"], "licence": "this repository's"}
SUFFIXES = (".grid",)
ROW = "command"
TOP, CLOCK, RESET, DONE = "grid", "clk", "rst", "done"
READABLE = ["grid"]
TARGETS = {"grid": {"name": "Test grid", "flags": []}}
PARAMS = {"N": {"default": 4, "values": [2, 4, 8], "about": "rows and columns of the grid"}, "LATENCY": {"default": 20, "about": "cycles before memory's first row"}}
CLOCK_HZ = 1e9
INDEX, SET = {}, {}
SIGNALS = {n: "grid." + n for n in "at op running start w_mover w_grid w_data w_end mover_busy mover_at mover_end wait_n row grid_busy grid_at grid_end step done".split()}
# `pc` is any number that says which line of work this is: here, the command's place in the list
ISSUE = {
    "unit": "commands", "kind": "queue", "slot": "commands", "alive": "running", "fires": "start", "pc": "at", "tag": "at",
    "work": [{"when": "start", "cause": "compute", "detail": "a command started"}],
    "waits": [{"when": "w_data", "cause": "memory", "detail": "the numbers are still being moved in", "by": "mover_at", "signals": ["w_data", "mover_busy", "wait_n", "row"]},
              {"when": "w_mover", "cause": "transfer", "detail": "the mover has another command", "by": "mover_at", "signals": ["w_mover", "mover_busy", "wait_n", "row"]},
              {"when": "w_grid", "cause": "compute", "detail": "the grid is working", "by": "grid_at", "signals": ["w_grid", "grid_busy", "step"]},
              {"when": "w_end", "cause": "transfer", "detail": "the last commands finishing", "signals": ["w_end", "mover_busy", "grid_busy"]}],
    "idle": [{"when": "!running", "cause": "launch", "detail": "starting and stopping", "signals": ["running", "done"]}]}
STAGES = [{"name": "Queue", "at": "running", "tag": "at", "pc": "at"},
          {"name": "Move", "at": "start and (op == 0 or op == 2)", "tag": "at", "after": 1},
          {"name": "Multiply", "at": "start and op == 1", "tag": "at", "after": 1},
          {"name": "Done", "at": "mover_end", "tag": "mover_at", "end": True},
          {"name": "Done", "at": "grid_end", "tag": "grid_at", "end": True},
          {"name": "Done", "at": "start and op == 3", "tag": "at", "end": True}]
PARTS = [{"unit": "grid", "kind": "MAC grid", "parent": "chip", "busy": "grid_busy"}, {"unit": "mover", "kind": "data mover", "parent": "chip", "busy": "mover_busy"}]
SIZE = 8                                        # the work is always 8 x 8 matrices, whatever the grid


def configure(settings):
    """What else follows from the parameters: a bigger grid could need more signals or units. Here only the note does."""
    return {"NOTES": [f"The grid has {settings['N'] ** 2} multipliers."]}


def load(path, function, inputs, threads):
    """`multiply` does A x B in tiles of the grid's size; every other line is a command of its own."""
    n, words, rows = SET["N"], [], []

    def put(line, op, a=0, b=0):
        rows.append({"pc": len(words), "line": line, "text": f"{('load', 'mul', 'store', 'end')[op]} {a} {b}"})
        words.append(op << 30 | a << 15 | b)
    mem = [(i * 7 + 3) % 11 for i in range(2 * SIZE * SIZE)]
    tile = lambda base, i, j: base + (i * (SIZE // n) + j) * n * n             # noqa: E731
    tiled = [mem[base + (i * n + r) * SIZE + j * n + c] for base in (0, 64) for i in range(SIZE // n) for j in range(SIZE // n) for r in range(n) for c in range(n)]
    for k, s in enumerate(path.read_text().splitlines(), 1):
        if re.match(r"\s*multiply\b", s):
            for i in range(SIZE // n):
                for j in range(SIZE // n):
                    for m in range(SIZE // n):                                  # each tile's sums are stored: the test adds them up
                        put(k, 0, 0, tile(0, i, m))
                        put(k, 0, n * n, tile(64, m, j))
                        put(k, 1, 0, n * n)
                        put(k, 2, tile(1024, i, j) + m * 64)
    put(None, 3)
    return {"memories": {"grid.commands": words, "grid.mem": tiled}, "rows": rows, "function": "work", "inputs": dict(inputs), "check": ["grid.mem"], "of": mem, "n": n}


def product(loaded, dumps):
    n, got = loaded["n"], dumps["grid.mem"]
    out = [0] * SIZE * SIZE
    for m in range(SIZE // n):
        for i in range(SIZE):
            for j in range(SIZE):
                out[i * SIZE + j] += got[1024 + m * 64 + ((i // n) * (SIZE // n) + j // n) * n * n + (i % n) * n + j % n]
    return out


def check(loaded, dumps):
    a, b = loaded["of"][:64], loaded["of"][64:]
    want = [sum(a[i * SIZE + k] * b[k * SIZE + j] for k in range(SIZE)) for i in range(SIZE) for j in range(SIZE)]
    return None if product(loaded, dumps) == want else "The product is wrong."


answer = product
