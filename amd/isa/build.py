"""Make facts.json: every instruction LLVM's assembler has for each AMD GPU here, with one encoded example of each form.

    python3 amd/isa/build.py            about two minutes, and only needed after a new LLVM

Nothing is downloaded. The names come from two places that don't share code, so each checks the other:
  the assembler     every word in LLVM's library that looks like a name is offered to it on every GPU, and it says which it knows
  the disassembler  first words of instructions are tried in bulk, and it says what each one is
A name the disassembler never prints is then assembled with the operands of the others. If the bytes read back under another name, it is an
older name for that one (an alias); if they never assemble, it goes in `unreached`, and is not presented as an instruction.
Latencies are LLVM's scheduling tables, asked through llvm-mca. They are a model for choosing an order, not a measurement.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import amdcore as a  # noqa: E402

BIN = a.core.LLVM
FORM = re.compile(r"_(e32|e64|dpp|dpp8|sdwa|e64_dpp|e64_dpp8)$")
INSIDE = re.compile(r"_(t16|fake16|op_sel|gfx\d+\w*)(_|$)")           # LLVM's own spellings, in no AMD document
# operands the bulk search doesn't meet: matrix instructions, buffers, waits
MORE = ["a[0:31], v0, v0, a[0:31]", "a[0:15], v0, v0, a[0:15]", "a[0:3], v0, v0, a[0:3]", "a[0:31], v[0:1], v[0:1], a[0:31]", "a[0:15], v[0:1], v[0:1], a[0:15]",
        "a[0:7], v[0:1], v[0:1], a[0:7]", "a[0:3], v[0:1], v[0:1], a[0:3]", "a0, v0", "v0, a0", "v0, v0, v0, v0", "v[0:1], v[0:1], v[0:1], v[0:1]",
        "v0, s[0:3], 0", "v[0:1], s[0:3], 0", "v[0:2], s[0:3], 0", "v[0:3], s[0:3], 0", "v0, v[0:1], s[0:7], s[0:3]", "v0, 0", "s0, s[0:1], 0", "s[0:1], s[0:1], 0",
        "s[0:3], s[0:1], 0", "s[0:7], s[0:1], 0", "s[0:15], s[0:1], 0", "s[0:2], s[0:1], 0", "s0, s[0:3], 0", "s[0:1], s[0:3], 0", "s[0:2], s[0:3], 0", "s[0:3], s[0:3], 0",
        "s[0:7], s[0:3], 0", "s[0:15], s[0:3], 0", "v0, v[0:1], v0", "v[0:1], v[0:1], v[0:1]", "v[0:3], v[0:1]", "v[0:2], v[0:1]", "v[0:1], v[0:1]", "v0, v[0:1]",
        "v[0:1], v0", "v[0:1], v[0:2]", "v[0:1], v[0:3]", "v0, off", "v[0:1], off", "v[0:2], off", "v[0:3], off", "off, v0", "off, v[0:1]", "off, v[0:2]", "off, v[0:3]",
        "v0, v[0:1], off", "v[0:1], v[0:1], off", "v[0:3], v[0:1], off", "v[0:2], v[0:1], off", "v[0:1], v0, off", "v[0:1], v[0:2], off", "v[0:1], v[0:3], off",
        "v[0:1], v[0:1], v0 th:TH_ATOMIC_RETURN", "v[0:1], v[0:1], v[0:1] th:TH_ATOMIC_RETURN", "v0, v[0:1], v0 th:TH_ATOMIC_RETURN", "v0, v[0:1], v[0:1] th:TH_ATOMIC_RETURN",
        "v0, v[0:1], v0, off th:TH_ATOMIC_RETURN", "v0, v0, v0", "v[0:1], v0, v[0:1]", "v0, v0, v0, v0", "v0, v0, v[0:1]", "v[0:1], v0, v[0:3]",
        "a[0:15], v[40:43], v[48:51], a[0:15]", "a[0:7], v[40:43], v[48:51], a[0:7]", "a[0:15], v[40:47], v[48:55], a[0:15], v60, v61", "a[0:7], v[40:47], v[48:55], a[0:7], v60, v61",
        "v[64:71], v[0:3], v[16:19], v[32:39]", "v[64:71], v[0:1], v[16:17], v[32:39]", "v[64:71], v0, v16, v[32:39]", "v[64:67], v[0:3], v[16:19], v[32:35]",
        "v[64:71], v[0:3], v[16:23], v32", "v[64:71], v[0:1], v[16:19], v32", "v[64:71], v0, v[16:17], v32", "v[64:67], v[0:3], v[16:23], v32",
        "v0, v0, s[0:7] dmask:0x1 dim:SQ_RSRC_IMG_1D", "v[0:3], v[4:14], s[0:3]", "v[0:3], [v[0:1], v2, v[3:5], v[6:8], v[9:11]], s[0:3]", "v[0:3], [v0, v1, v[2:4], v[5:7], v[8:10]], s[0:3]",
        "v0, vcc, v0, v0, vcc", "v0, v0, 0x1234, v0", "v[4:7], v[0:1], v0, v[8:11]", "s0, v0, s0", "v0, v0, s0, s0", "v[0:15], v[40:41], v[48:51], v60", "v[0:3], v[40:41], v[48:51], v60",
        "v[0:15], v[40:43], v[48:55], v60", "v[0:3], v[40:43], v[48:55], v60", "v0, off, s[0:3], null", "v[0:1], off, s[0:3], null", "v[0:2], off, s[0:3], null", "v[0:3], off, s[0:3], null",
        "v[0:1], v0, s[0:7] dmask:0x3", "v[0:1], v0, s[0:7] dmask:0x3 dim:SQ_RSRC_IMG_1D", "v[0:3], [v0, v1, v2], s[0:7] dmask:0x1 dim:SQ_RSRC_IMG_2D_MSAA",
        "v[0:3], v[0:2], s[0:7] dmask:0x1 dim:SQ_RSRC_IMG_2D_MSAA", "v0, v1, v2 :: v_dual_mov_b32 v1, v3",
        "v[0:9], [v[0:1], v[2:3], v[4:6], v[7:9], v10], s[0:3]", "v[0:9], [v[0:1], v[2:3], v[4:6], v[7:9], v[10:11]], s[0:3]"]


def words(*w):
    return " ".join(f"0x{x >> s & 255:02x}" for x in w for s in (0, 8, 16, 24))


def mc(chip, text, *how):
    narrow = ["-mattr=+wavefrontsize32"] if a.CHIPS[chip]["stores"] else []       # what a kernel gets there unless it asks for 64 lanes
    return subprocess.run([str(BIN / "llvm-mc"), f"-triple={a.TRIPLE}", f"-mcpu={chip}", *narrow, *how], input=text, text=True, capture_output=True)


def names():
    """Words in LLVM's library that could name an instruction. Its tables hold each name between bytes no name can have."""
    lib = next(iter(sorted((BIN.parent / "lib").glob("libLLVM*.dylib")) or sorted((BIN.parent / "lib").glob("libLLVM*.so*"))))
    found = re.findall(rb"(?<![a-zA-Z0-9_])((?:s|v|ds|flat|global|scratch|buffer|tbuffer|image|exp|lds)_[a-z0-9_]{2,60}|exp)(?![a-zA-Z0-9_])", lib.read_bytes())
    return sorted({x.decode() for x in found if not INSIDE.search(x.decode())})


def errors(text):
    out = {}
    for m in re.finditer(r"<stdin>:(\d+):\d+: error: (.*)", text):
        out.setdefault(int(m[1]), m[2])
    return out


def known(chip, words_):
    """The names the assembler has for this GPU: with no operands, it complains about the operands and not about the name."""
    err = errors(mc(chip, "\n".join(words_) + "\n", "-filetype=null").stderr)
    return {base(n) for i, n in enumerate(words_, 1) if err.get(i, "too few operands for instruction") == "too few operands for instruction"}


def base(op):
    return FORM.sub("", op)


def form(op):
    m = FORM.search(op)
    return m[1] if m else ""


def probes():
    """First words, and a second one that holds usable registers. In most families the top half has the opcode."""
    for top in range(0x10000):
        for low, second in ((0, 0), (0x100, 0), (0, 0x02020100), (0, 0x7C000000), (0, 0x007D0000), (0x7C, 0x200)):
            yield words(top << 16 | low, second, 0)
    for op in range(256):
        for first in (0xBE800000 | op << 8, 0x7E000000 | op << 9, 0x7E000100 | op << 9, 0x7E040000 | op << 9):
            yield words(first, 0, 0)
    for top in range(0xC400, 0xF800):                    # gfx12 keeps part of the opcode in the lower half
        for low in range(0x2000, 0x10000, 0x2000):
            for more in (0, 0x7C):
                yield words(top << 16 | low | more, 0, 0)


READ = re.compile(r"^\t(\S+)(?: (.*?))?\s*; encoding: \[([^\]]*)\]", re.M)


def keep(chip, got, found):
    """For each form not in `got` yet, the shortest example that the assembler turns back into the same bytes. The first in the order of the
    bytes wins a tie, so every build finds the same one. The disassembler also prints operands that the assembler rightly refuses."""
    many = {}
    for op, args, enc in found:
        if op not in got and "/*" not in args:
            many.setdefault(op, set()).add((len(enc), enc, args))
    tries = [(op, x) for op, all_ in sorted(many.items()) for x in (lambda o: o if len(o) < 40 else o[:20] + o[-20:])(sorted(all_))]
    made = {(op, enc) for op, _, enc in READ.findall(mc(chip, "\n".join(f"{op} {x[2]}" for op, x in tries) + "\n", "-show-encoding").stdout)}
    for op, x in tries:
        if op not in got and (op, x[1]) in made:
            got[op] = x


def facts(chip, every):
    have, got = known(chip, every), {}
    keep(chip, got, READ.findall(mc(chip, "\n".join(probes()), "-disassemble", "-show-encoding").stdout))
    ops = sorted({re.sub(r"\s+", " ", x[2]) for x in got.values() if len(x[2]) < 60} | set(MORE))
    alias, left = {}, sorted(have - {base(o) for o in got})
    made, i = {}, 0
    tries = [(n, x) for n in left for x in ops]          # a marker after each, since one that fails prints nothing
    for op, _, enc in READ.findall(mc(chip, "\n".join(f"{n} {x}\ns_nop 1" for n, x in tries) + "\n", "-show-encoding").stdout):
        if op == "s_nop":
            i += 1
        elif tries[i][0] not in made or (len(enc), enc) < (len(made[tries[i][0]]), made[tries[i][0]]):
            made[tries[i][0]] = enc
    order = sorted(made)
    again = READ.findall(mc(chip, "\n".join(made[n].replace(",", " ") for n in order), "-disassemble", "-show-encoding").stdout)
    if len(again) != len(order):
        raise SystemExit(f"{chip}: {len(order)} encodings were read back as {len(again)}.")
    more = []
    for n, (op, args, enc) in zip(order, again):
        more.append((op, args, enc))
        if base(op) != n:
            alias[n] = base(op)
    keep(chip, got, more)
    left = [n for n in left if n not in made]
    table = {}
    for op, (_, enc, args) in sorted(got.items()):
        table.setdefault(base(op), []).append([form(op), args, "".join(x[2:] for x in enc.split(","))])
    return {"ops": table, "alias": alias, "unreached": left, "latency": latency(chip, got)}


def latency(chip, got):
    """{instruction: cycles until its result can be used}, in LLVM's scheduling table."""
    order = [(op, x[2]) for op, x in sorted(got.items())]
    err = errors(mc(chip, "\n".join(f"{o} {x}" for o, x in order) + "\n", "-filetype=null").stderr)
    order = [t for i, t in enumerate(order, 1) if i not in err]
    out = {}

    def ask(part):
        p = subprocess.run([str(BIN / "llvm-mca"), f"-mtriple={a.TRIPLE}", f"-mcpu={chip}", "-instruction-tables", "-skip-unsupported-instructions=parse-failure"],
                           input="\n".join(f"{o} {x}" for o, x in part) + "\n", text=True, capture_output=True)
        if p.returncode:                                 # it crashes on some instructions: halve until only those are left out
            return [] if len(part) == 1 else ask(part[:len(part) // 2]) + ask(part[len(part) // 2:])
        rows = re.findall(r"^ +\d+ +(\d+) +[\d.\-]+ .{15,}?\s([a-z]\w+)(?: |$)", p.stdout.partition("Resources:")[0], re.M)
        return [(op, int(n)) for n, op in rows]
    for op, n in ask(order):
        out.setdefault(base(op), n)
    return out


def main():
    every = names()
    with ThreadPoolExecutor(3) as pool:                  # LLVM's tools do the work, each in its own process
        got = dict(zip(a.CHIPS, pool.map(lambda c: facts(c, every), a.CHIPS)))
    table = {}
    for chip, x in got.items():
        for op, forms in x["ops"].items():
            table.setdefault(op, {"kind": a.kind(op), "chips": {}})["chips"][chip] = {"forms": forms, "latency": x["latency"].get(op)}
    doc = {"llvm": a.version(), "chips": list(a.CHIPS), "instructions": dict(sorted(table.items())),
           "alias": {c: x["alias"] for c, x in got.items()}, "unreached": {c: x["unreached"] for c, x in got.items()}}
    body = ",\n".join(f"  {json.dumps(k)}: {json.dumps(v, separators=(',', ':'))}" for k, v in doc["instructions"].items())
    head = {k: v for k, v in doc.items() if k != "instructions"}
    (HERE / "facts.json").write_text(json.dumps(head, separators=(",", ":"))[:-1] + ',"instructions":{\n' + body + "\n}}\n")
    for c, x in got.items():
        print(f"{c}: {len(x['ops'])} instructions, {len(x['alias'])} older names, {len(x['unreached'])} not reached, {len(x['latency'])} latencies")


if __name__ == "__main__":
    main()
