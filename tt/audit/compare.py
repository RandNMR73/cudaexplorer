"""Compile the docs' own functional models and ttsim's own tensix.cpp into one program, and compare them mode by mode.

The models are taken from the pages of tenstorrent/tt-isa-documentation as they stand. The only edits are the shorthands the docs
define themselves: `lanewise`, x.Bits[hi:lo], x.Bit[n], `x in {…}`.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import drawn  # noqa: E402
import ttcore  # noqa: E402

ALIAS = {"SFPSTOCHRND": "SFP_STOCH_RND"}                    # page name -> ttsim's name
SKIP = {"SFPLOADMACRO", "SFPNONLINEAR", "SFPNOP"}          # missing from ttsim, only on Quasar, does nothing
BLACKHOLE = {"SFPLE", "SFPGT", "SFPMUL24", "SFPARECIP"}
MODES = {"Mod0", "Mod1", "RoundingMode", "UseImm5", "Imm2"}
LANE = "LaneEnabled|LaneFlags|UseLaneFlagsForLaneEnable|FlagStack|LaneConfig|LoadMacroConfig|LateWritten|LateWrittenNext"


def close(text, at, pair="{}"):
    """The index just after the bracket that closes the one at `at`."""
    depth = 0
    for i in range(at, len(text)):
        depth += (text[i] == pair[0]) - (text[i] == pair[1])
        if not depth:
            return i + 1
    raise ValueError("unbalanced")


def index_lanes(body):
    out, i = "", 0
    while True:
        m = re.compile(r"\bLReg\[").search(body, i)
        if not m:
            out += body[i:]
            break
        end = close(body, m.end() - 1, "[]")
        inner = index_lanes(body[m.end():end - 1])
        out += body[i:m.end()] + inner + "]" + ("" if body[end:end + 1] == "[" else "[Lane]")
        i = end
    out = re.sub(rf"(?<![.\w])({LANE})\b(?!\[)", r"\1[Lane]", out)
    return out.replace("AdvancePRNG()", "AdvancePRNG(Lane)")


def translate(code):
    code = re.sub(r"//[^\n]*", "", code)
    i = 0
    while (m := re.compile(r"\blanewise\s*\{").search(code, i)):
        end = close(code, m.end() - 1)
        block = "for (unsigned Lane = 0; Lane < 32; ++Lane) {" + index_lanes(code[m.end():end - 1]) + "}"
        code = code[:m.start()] + block + code[end:]
        i = m.start() + len(block)
    code = re.sub(r"(?<![.\w])(LaneConfig)\.", r"\1[0].", code)
    base = r"((?:\w+(?:\[[^\[\]]*\])*\.)*\w+(?:\[[^\[\]]*\])*)"
    code = re.sub(base + r"\.Bits\[(\d+):(\d+)\]", r"BITS(\1, \2, \3)", code)
    code = re.sub(base + r"\.Bits\((\w+), (\w+)\)", r"SLICE(\1, \2, \3)", code)
    code = re.sub(base + r"\.Bit\[([^\]]*\[Lane\][^\]]*|[^\]]*)\]", r"BIT(\1, \2)", code)
    code = re.sub(r"(\w+) in \{([^}]*)\}", r"in(\1, {\2})", code)
    odd = r"(uint(?:1|2|3|4|5|10|12|18|24|25|27|28|29|48)_t)"
    code = re.sub(odd + r" (\w+) = ([^;]*);", r"\1 \2(\3);", code)
    code = re.sub(rf"^{odd} (?=\w+\()", "uint32_t ", code, flags=re.M)              # what a function returns
    return re.sub(rf"([(,] ?){odd} (\w+)(?=[,)])", r"\1uint32_t \3", code)     # a parameter


def split(code):
    """(functions defined at the left margin, the rest)"""
    funcs, i = [], 0
    while (m := re.compile(r"^(?:uint\d+_t|bool|void) \w+\([^\n]*\) \{", re.M).search(code, i)):
        end = close(code, m.end() - 1)
        funcs.append(code[m.start():end])
        code = code[:m.start()] + code[end:]
        i = m.start()
    return funcs, code


def model(docs, chip):
    drawings = drawn.diagrams(docs)
    pages = docs / "TensixTile/TensixCoprocessor"

    def code_of(name):
        text = (pages / f"{name}.md").read_text()
        part = re.search(r"^## Functional model(.*?)(?=^## |\Z)", text, re.S | re.M)[1]
        return re.findall(r"```c\n(.*?)```", part, re.S)

    out = [split(translate("\n".join(code_of("VectorUnitMAD"))))[0][0]]
    dst = "\n".join(re.findall(r"```c\n(.*?)```", (pages / "Dst.md").read_text(), re.S)).replace("Config.DEST_ACCESS", "DEST_ACCESS")
    out += [f for f in split(translate(dst))[0] if re.search(r"\b(Adj\w+|Dst(De|En)code\w+)\(", f.split("{")[0])]
    out.append("static uint32_t Dst16Read(uint32_t r, uint32_t c) { return DstBits[Adj16(r)][c]; }\n"
               "static uint32_t Dst32Read(uint32_t r, uint32_t c) { return uint32_t(DstBits[Adj32(r)][c]) << 16 | DstBits[Adj32Low(r)][c]; }\n"
               "static void Dst16Write(uint32_t r, uint32_t c, uint32_t v) { DstBits[Adj16(r)][c] = v; }\n"
               "static void Dst32Write(uint32_t r, uint32_t c, uint32_t v) { DstBits[Adj32(r)][c] = v >> 16; DstBits[Adj32Low(r)][c] = v; }")
    table, seen = ["static const Test tests[] = {"], {}
    for page in sorted(pages.glob("SFP*.md")):
        name = page.stem
        if name in SKIP or (chip == "wh" and name in BLACKHOLE):
            continue
        blocks = code_of("SFPMAD" if name in ("SFPADD", "SFPMUL") else name)
        whole = translate("\n".join(blocks))
        defines = "\n".join(f"#undef {re.split(r'[ (]', d)[1]}\n{d}" for d in re.findall(r"^#define[^\n]*", whole, re.M))
        whole = re.sub(r"^#define[^\n]*\n?", "", whole, flags=re.M)
        whole = re.sub(r"^uint32_t RingStage[^\n]*|^uint18_t LaneConfig[^\n]*", "", whole, flags=re.M)
        whole = re.sub(r"if \(TTArchitecture == Quasar\) \{\s*Quasar\w+\([^)]*\);\s*return;\s*\}", "", whole)
        if name in ("SFPLOAD", "SFPSTORE"):                  # Dst.md's definitions of the two views of DstBits
            whole = re.sub(r"Dst(16|32)b\[Row\]\[Column\] = ([^;]*);", r"Dst\1Write(Row, Column, \2);", whole)
            whole = re.sub(r"Dst(16|32)b\[Row\]\[Column\]", r"Dst\1Read(Row, Column)", whole)
        funcs, body = split(whole)
        body = body.replace("ToFP32(Imm16)", "ToFP32(Imm16)")
        if "BF16ToFP32" in body:                             # SFPADDI and SFPMULI use the definition on SFPLOADI's page
            funcs.append("uint32_t BF16ToFP32(uint32_t x) { return x << 16; }")
        base = "SFPSTOCHRNDi" if name == "SFPSTOCHRND" else name
        found = drawings.get(base + "_BH" if chip == "bh" and base + "_BH" in drawings else base)[0]
        fields = [(f[2].split()[0], f[0], f[1], "signed" in f[2]) for f in found if f[0] < 24 and not f[2][0].isdigit()]
        have = [f[0] for f in fields]
        if name == "SFPSHFT2":                               # two syntaxes: VB and Imm12 name the same bits
            fields = [f for f in fields if f[0] != "VB"] + [("Imm12", 12, 12, True)]
            body = "uint32_t VB = Imm12 & 15;\n" + body
        if name == "SFPPUSHC" and "Mod1" not in have:
            fields.append(("Mod1", 0, 4, False))             # Wormhole's diagram says 0, and the model says what the rest do
        extra = "".join(f"uint32_t {n} = 0; " for n in ("VB", "Mod1", "Imm12", "Imm16", "Imm5", "Mod1Mirror") if n not in [f[0] for f in fields]
                        and f"uint32_t {n} =" not in body and re.search(rf"\b{n}\b", body))
        takes = "".join(f"{'int32_t' if s else 'uint32_t'} {n} = v[{i}]; (void){n}; " for i, (n, _, _, s) in enumerate(fields))
        protos = "\n".join(f.split("{", 1)[0].rstrip() + ";" for f in funcs)
        op = ALIAS.get(name, name)
        out.append(f"namespace {name}_page {{\n{defines}\n{protos}\n" + "\n".join(funcs) + f"\nstatic void run(const uint32_t *v) {{ {takes}{extra}\n{body}\n}}\n}}")
        code = int(next(f[2] for f in found if f[0] == 24), 16)
        rows = ", ".join(f'{{"{n}", {lo}, {w}, {int(s)}, {int(n in MODES)}}}' for n, lo, w, s in fields)
        table.append(f'{{"{op}", {code:#x}u, {name}_page::run, {len(fields)}, {{{rows}}}, {int(name == "SFPCONFIG")}, {int(name in ("SFPPUSHC", "SFPPOPC", "SFPCOMPC", "SFPLE", "SFPGT"))}, {int(name == "SFPSWAP")}, {int(name in ("SFPLOAD", "SFPSTORE"))}}},')
        seen[op] = name
    table.append("};")
    head = ("struct Field { const char *name; int low, width; bool is_signed, mode; };\n"
            "struct Test { const char *op; uint32_t opcode; void (*f)(const uint32_t *); int n; Field fields[8]; bool config, stack, swap, dst; };\n")
    return head + "\n\n".join(out) + "\n" + "\n".join(table) + "\n", seen


PLANTED = {"rounding": ("(Norm & 0x2f)", "(Norm & 0xf)"), "sticky": ("(Norm & 0xb)", "(Norm & 0x3)"), "SFPSWAP": ("((VCVal == VDVal) &&", "(false &&"),
           "SFPLZ": ("std::countl_zero(c)", "std::countl_zero(c | 1)"), "SFPSETCC": ("(c >= 0)", "(c > 0)")}


def build(chip, where, docs, planted=False):
    where.mkdir(parents=True, exist_ok=True)
    text, seen = model(docs, chip)
    if planted:                                              # known errors, to see that the comparison can fail
        for old, new in PLANTED.values():
            if old not in text:
                sys.exit(f"{old} isn't in the model any more")
            text = text.replace(old, new)
    (where / "docs_model.inc").write_text(text)
    have = ttcore.isa(chip)
    (where / "rows.inc").write_text("".join(f'{{"{op}", tensix_decode_{op.lower()}}},\n' for op in seen if op in have and not have[op]["unsupported"]))
    src, arch = ttcore.source_dir() / "src", f"-DTT_ARCH_VERSION={0 if chip == 'wh' else 1}"
    flags = ["-std=c++20", "-O1", "-w", "-ffp-contract=off", arch, f"-I{where}", f"-I{HERE}", f"-I{src}", f"-I{src}/_out/{chip}"]
    jobs = [subprocess.Popen(["clang++", *flags, "-c", str(f), "-o", str(where / o), *more], stderr=subprocess.PIPE, text=True) for f, o, more in
            ((HERE / "sim_side.cpp", "sim_side.o", []), (HERE / "main.cpp", "main.o", []), (src / "common.cpp", "common.o", ["-Dttsim_error=ttsim_error_stops"]))]
    for job in jobs:
        _, err = job.communicate()
        if job.returncode:
            sys.exit(err[:6000])
    objects = [str(src / "_out" / chip / f"{n}.o") for n in ("tile", "pcie", "rv32", "sim", "libttsim")]
    done = subprocess.run(["clang++", *(str(where / o) for o in ("sim_side.o", "main.o", "common.o")), *objects, "-o", str(where / "run-audit")], capture_output=True, text=True)
    if done.returncode:
        sys.exit(done.stderr[:3000])
    return where / "run-audit"


def compare(chip, trials=600, planted=False):
    """{instruction: [{mode, runs, differ, refused, open, both, why, first}]}"""
    exe = build(chip, ttcore.HOME / "audit" / (chip + "-planted" * planted), ttcore.docs(), planted)
    out = {}
    for line in subprocess.run([str(exe), str(trials)], capture_output=True, text=True, check=True).stdout.splitlines():
        op, mode, runs, same, differ, refused, open_, both, why, first = line.split("\t")
        out.setdefault(op, []).append({"mode": mode, "runs": int(runs), "same": int(same), "differ": int(differ), "refused": int(refused), "open": int(open_), "both": int(both), "why": why, "first": first})
    return out


if __name__ == "__main__":
    try:
        print(json.dumps(compare(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 600, "planted" in sys.argv), indent=1))
    except drawn.NoDiagrams as err:
        sys.exit(str(err))
