"""Run the docs' models of the instructions outside the Vector Unit beside ttsim's own code, on the same random state.

One program per chip holds ttsim's tensix.cpp and the models, taken from the pages of tenstorrent/tt-isa-documentation. The edits
are listed in `translate` (shorthands the docs define) and in `PAGES` (places where a page describes the model in prose, or points
to another page). Where settings live comes from tt-metal's cfg_defines.h at the commits the docs link to, not from ttsim.

    python3 tt/audit/units.py wh 400
"""
import hashlib
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import drawn  # noqa: E402
import ttcore  # noqa: E402
from compare import close  # noqa: E402

CFG = {"wh": ("bc8bf6c8d8533501480d9154777749abe1ed846a/tt_metal/hw/inc/wormhole/wormhole_b0_defines/cfg_defines.h", "56cf3b1fce513ce87d690b1d1d86bf00b11b52b5607f0f05c4d69db0937d19d5"),
       "bh": ("81989dcdb8f9b340c932ae7a71a346f4f08703eb/tt_metal/hw/inc/blackhole/cfg_defines.h", "bc2636abc3ea04e6ca322923e6f2713b242857d021d8ef39b9180a14bcb1a5b8")}
OPS = {  # ttsim's name: (page, unit, the operands that pick a mode)
    "MVMUL": ("MVMUL", "Matrix", ["BroadcastSrcBRow"]), "GAPOOL": ("MVMUL", "Matrix", []), "GMPOOL": ("GMPOOL", "Matrix", ["ArgMax"]),
    "ELWADD": ("ELWADD", "Matrix", ["AddDst", "BroadcastSrcBRow", "BroadcastSrcBCol0"]), "ELWSUB": ("ELWADD", "Matrix", ["AddDst", "BroadcastSrcBRow", "BroadcastSrcBCol0"]),
    "ELWMUL": ("ELWMUL", "Matrix", ["BroadcastSrcBRow", "BroadcastSrcBCol0"]),
    "MOVA2D": ("MOVA2D", "Matrix", ["Move8Rows", "UseDst32bLo"]), "MOVB2D": ("MOVB2D", "Matrix", ["Broadcast1RowTo8", "Move4Rows", "BroadcastCol0", "UseDst32bLo"]),
    "MOVD2A": ("MOVD2A", "Matrix", ["Move4Rows", "UseDst32bLo"]), "MOVD2B": ("MOVD2B", "Matrix", ["Move4Rows", "UseDst32bLo"]), "MOVB2A": ("MOVB2A", "Matrix", ["Move4Rows"]),
    "ZEROACC": ("ZEROACC", "Matrix", ["Mode", "UseDst32b", "Revert"]), "ZEROSRC": ("ZEROSRC", "Matrix", ["ClearSrcA", "ClearSrcB", "BothBanks", "SingleBankMatrixUnit", "NegativeInfSrcA"]),
    "CLEARDVALID": ("CLEARDVALID", "Matrix", ["Reset", "KeepReadingSameSrc", "FlipSrcA", "FlipSrcB"]), "TRNSPSRCB": ("TRNSPSRCB", "Matrix", []),
    "SETRWC": ("SETRWC", "Counters", ["DstCtoCr"]), "INCRWC": ("INCRWC", "Counters", ["SrcACr", "SrcBCr", "DstCr"]),
    "SETADC": ("SETADC", "Counters", ["XYZW", "Channel"]), "SETADCXX": ("SETADCXX", "Counters", []),
    **{op: (op, "Counters", ["ThreadOverride"]) for op in ("SETADCXY", "SETADCZW", "INCADCXY", "INCADCZW", "ADDRCRXY", "ADDRCRZW")},
    "ADDGPR": ("ADDDMAREG", "Scalar", ["OpBisConst"]), "MULGPR": ("MULDMAREG", "Scalar", ["OpBisConst"]), "SETGPR": ("SETDMAREG", "Scalar", []),
    "REG2FLOP": ("REG2FLOP", "Scalar", ["SizeSel"]),
    "SETC16": ("SETC16", "Settings", []), "WRCFG": ("WRCFG", "Settings", ["Is128Bit"]), "RDCFG": ("RDCFG", "Settings", []),
    **{f"RMWCIB{i}": ("RMWCIB", "Settings", []) for i in range(4)}, "CFGSHIFTMASK": ("CFGSHIFTMASK", "Settings", ["AluMode", "MaskMode"]),
    "SEMINIT": ("SEMINIT", "Sync", []), "SEMPOST": ("SEMPOST", "Sync", []), "SEMGET": ("SEMGET", "Sync", []), "ATGETM": ("ATGETM", "Sync", []), "ATRELM": ("ATRELM", "Sync", []),
    "STALLWAIT": ("STALLWAIT", "Sync", []), "SEMWAIT": ("SEMWAIT", "Sync", ["ConditionMask"]), "GATESRCRST": ("GATESRCRST", "Matrix", []),
    "SETDVALID": ("SETDVALID", "Unpackers", ["FlipSrcA", "FlipSrcB"]), "UNPACR_NOP": ("UNPACR_NOP", "Unpackers", ["Mode", "ClearValue", "SetDvalid", "WaitLikeUnpacr"]),
    "STOREREG": ("STOREREG", "Scalar", []), "DMANOP": ("DMANOP", "Scalar", []),
}
DIAGRAM = {"SETDMAREG": "SETDMAREG_Immediate", "REG2FLOP": "REG2FLOP_Configuration"}
SEC = {"ADDR_MOD_AB_SEC": 8, "ADDR_MOD_DST_SEC": 8, "ADDR_MOD_BIAS_SEC": 8, "SCRATCH_SEC": 4}
# How often a setting a model reads is given a random value rather than 0, in 1/64ths. The rest: 8.
OFTEN = {"SCRATCH_SEC0_val": 56, "SCRATCH_SEC1_val": 56, "SCRATCH_SEC2_val": 56, "ALU_FORMAT_SPEC_REG_SrcA_override": 24, "ALU_FORMAT_SPEC_REG_SrcB_override": 24, "ALU_ACC_CTRL_Fp32_enabled": 24, "ALU_ACC_CTRL_INT8_math_enabled": 8,
         "FP16A_FORCE_Enable": 1, "DEST_REGW_BASE_Base": 1, "ALU_ACC_CTRL_Zero_Flag_disabled_src": 2, "ALU_ACC_CTRL_Zero_Flag_disabled_dst": 1, "SrcAIncr": 64, "SrcBIncr": 64,
         "DestIncr": 64, "FidelityIncr": 32, "SrcACR": 16, "SrcBCR": 16, "DestCR": 16, "FIDELITY_BASE_Phase": 16, "BiasIncr": 4, "BiasClear": 1, "BiasCntIncr": 0, "BiasCntClear": 0, "DestClear": 6, "DestCToCR": 6,
         "DISABLE_IMPLIED_SRCA_FMT_Base": 32, "DISABLE_IMPLIED_SRCB_FMT_Base": 32, "SRCA_SET_Base": 2, "SRCB_SET_Base": 2, "DEST_TARGET_REG_CFG_MATH_Offset": 32, "val": 64,
         "THCON_SEC0_REG0_TileDescriptor": 48, "THCON_SEC1_REG0_TileDescriptor": 48, "THCON_SEC0_REG2_Out_data_format": 48, "THCON_SEC1_REG2_Out_data_format": 48, "DEST_ACCESS_CFG_remap_addrs": 24, "DEST_ACCESS_CFG_swizzle_32b": 24, "DEST_ACCESS_CFG_zeroacc_absolute_tile_mode": 24}


def settings(chip):
    """{name: (word, shift, mask, per thread?)} and the plain numbers, from tt-metal's cfg_defines.h."""
    path, digest = CFG[chip]
    file = ttcore.HOME / f"cfg_defines-{chip}-{path[:12]}.h"
    if not file.exists():
        with urllib.request.urlopen("https://raw.githubusercontent.com/tenstorrent/tt-metal/" + path, timeout=60) as r:
            file.write_bytes(r.read())
    raw = file.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        sys.exit(f"{file} isn't the file this comparison was written with")
    out, thread, part = {}, False, {}
    numbers = {}
    for line in raw.decode().split("\n"):
        if m := re.match(r"// Registers for (\w+)", line):
            thread = m[1] == "THREAD"
        elif m := re.match(r"#define (\w+) (0x[0-9a-fA-F]+|\d+)$", line):
            numbers[m[1]] = int(m[2], 0)
            if n := re.match(r"(\w+)_(ADDR32|SHAMT|MASK)$", m[1]):
                part.setdefault(n[1], {"thread": thread})[n[2]] = int(m[2], 0)
    for name, x in part.items():
        if len(x) == 4:
            out[name] = (x["ADDR32"], x["SHAMT"], x["MASK"], x["thread"])
    return out, numbers


def without_quasar(code):
    while (m := re.search(r"if \(TTArchitecture == Quasar\) ?\{", code)):
        rest = code[close(code, m.end() - 1):]
        other = re.match(r"\s*else ", rest)
        code = code[:m.start()] + (rest[other.end():] if other else rest)
    return code


UINT = r"uint(?!8_|16_|32_|64_)(\d+)_t"


def translate(code):
    """The docs' shorthands as C++. A narrow integer stays narrow wherever it is stored, passed or returned."""
    code = without_quasar(re.sub(r"//[^\n]*", "", code))
    code = re.sub(r"if \(maybe\) \{ wait; \}", "", code)
    code = re.sub(r"while \(([^{}]*)\) \{\s*wait;\s*\}", r"if (\1) { throw Waits{}; }", code)
    code = re.sub(r"\bAllowedClient (==|!=) (?=MatrixUnit|Unpackers)", r"AllowedClient \1 SrcClient::", code)
    code = re.sub(r"\batomic \{", "{", code)
    code = re.sub(r"\bConfig\.(?=\w)", "Config[0].", code)
    base = r"((?:\w+(?:\[[^\[\]]*\])*\.)*\w+(?:\[[^\[\]]*\])*)"
    code = re.sub(base + r"\.Bits\[(\d+):(\d+)\]", r"BITS(\1, \2, \3)", code)
    code = re.sub(base + r"\.Bits\(([^,()]+), (\w+)\)", r"SLICE(\1, \2, \3)", code)
    code = re.sub(base + r"\.Bit\[([^\]]*)\]", r"BIT(\1, \2)", code)
    code = re.sub(r"(\w+) in \{([^}]*)\}", r"in(\1, {\2})", code)
    # auto& binds to a setting's section, which is read as a whole here
    code = re.sub(r"auto& (\w+) = (ThreadConfig\[\w+\]\.\w+_SEC\[)", r"auto \1 = \2", code)

    def declare(m):                                          # uint9_t A[8], B = 0;  ->  Small<9> A[8], B(0);
        parts, depth = [""], 0
        for c in m[3]:
            depth += (c in "([{") - (c in ")]}")
            if c == "," and not depth:
                parts.append("")
            else:
                parts[-1] += c
        return f"{m[1]}Small<{m[2]}> " + ",".join(re.sub(r"^(\s*\w+)\s+= (.*)$", r"\1(\2)", x, flags=re.S) for x in parts) + ";"
    code = re.sub(rf"(^|[\s{{;]){UINT} ([^;(){{}}]*=[^;{{]*);", lambda m: declare(m) if "\n" not in m[3].split("=")[0] else m[0], code)
    # functions: narrow parameters are narrowed on the way in, and narrow results on the way out
    at = 0
    head = re.compile(rf"^((?:static )?)({UINT}|\w+) (\w+)\(([^\n;{{}}]*)\) \{{", re.M)
    while (m := head.search(code, at)):
        end = close(code, m.end() - 1)
        body, narrow = code[m.end():end - 1], []

        def param(p):
            q = re.match(rf"\s*{UINT} (\w+)$", p)
            if not q:
                return p
            narrow.append(f"Small<{q[1]}> {q[2]}({q[2]}_given);")
            return f" uint32_t {q[2]}_given"
        params = ",".join(param(p) for p in re.split(r",(?![^<]*>)", m[5])) if m[5].strip() else ""
        result = m[2]
        if m[3]:
            result = f"Small<{m[3]}>"
            body = re.sub(r"\breturn ([^;]+);", rf"return {result}(\1);", body)
        text = f"{result} {m[4]}({params}) {{ {' '.join(narrow)}{body}}}"
        code = code[:m.start()] + text + code[end:]
        at = m.start() + len(text)
    code = re.sub(rf"\b{UINT}\b", r"Small<\1>", code)

    def struct(m):                                           # {a, b, c} narrows each field too
        fields = re.findall(r"^\s*([\w<>]+) ([\w, ]+);", m[2], re.M)
        names = [n.strip() for _, group in fields for n in group.split(",")]
        types = ", ".join(f"class T{i}" for i in range(len(names)))
        args = ", ".join(f"T{i} a{i}" for i in range(len(names)))
        return f"struct {m[1]} {{{m[2]}  {m[1]}() = default;\n  template <{types}> {m[1]}({args}) : {', '.join(f'{n}(a{i})' for i, n in enumerate(names))} {{}}\n}};"
    return re.sub(r"\bstruct (\w+) \{([^{}]*)\};", struct, code)


def top_level(code):
    """(definitions at the left margin: functions and structs, the rest)"""
    kept, at = [], 0
    while (m := re.compile(r"^(?:[\w<>]+ \w+\([^\n;]*\) \{|struct \w+ \{)", re.M).search(code, at)):
        end = close(code, m.end() - 1)
        end += code[end:end + 1] == ";"
        kept.append(code[m.start():end])
        code = code[:m.start()] + code[end:]
        at = m.start()
    return kept, code


class Changed(SystemExit):
    pass


def swap(text, old, new, count=1):
    """Replace text that must be there: a page that changed has to be read again."""
    if text.count(old) != count:
        raise Changed(f"expected {count} of this in the model, found {text.count(old)}: {old}")
    return text.replace(old, new)


def page(docs, name, heading=r"unctional model", say=""):
    """The ```c blocks of a page under the headings that match, Quasar's own sections left out."""
    text = (docs / f"TensixTile/TensixCoprocessor/{name}.md").read_text()
    out = []
    for m in re.finditer(r"```c\n(.*?)```", text, re.S):
        above = re.findall(r"^#+ (.*)$", text[:m.start()], re.M)
        before = text[:m.start()].rstrip().split("\n")[-1]
        if above and re.search(heading, above[-1]) and "yntax" not in above[-1] and not re.match(r"On Quasar|`\w+DI`", before) and re.search(say, before):
            out.append(m[1])
    if not out:
        raise Changed(f"no model on {name}.md")
    return out


FLOAT = {  # the exact arithmetic of MatrixUnitArithmetic.md in place of the pages' `float`, which they call a rough guide
    "ELW": """{
      LaneControl c(false, @ADD@, @ADDDST@, UseDst32b, SrcAStyle != FP16, FidelityPhase, !FlushDenormals, false);
      DstOperand d = ReadDstOperand(DstRow + i, j, UseDst32b, SrcAStyle);
      WriteDstResult(DstRow + i, j, UseDst32b, SrcAStyle, ElementwiseDatum(c, SrcAVal, @SUB@, d));
    }""",
    "MVMUL": """{
      LaneControl c(true, false, true, UseDst32b, SrcAStyle != FP16, FidelityPhase, !FlushDenormals, false);
      Small<19> ACol[16], BRow[16];
      for (unsigned k = 0; k < 16; ++k) {
        ACol[k] = TruncateSrc(SrcA[MatrixUnit.SrcABank][SrcARow + k][j], SrcAFmt);
        BRow[k] = TruncateSrc(SrcB[MatrixUnit.SrcBBank][SrcBRow + (BroadcastSrcBRow ? 0 : i)][k], SrcBFmt);
      }
      DstOperand d = ReadDstOperand(DstRow + i, j, UseDst32b, SrcAStyle);
      WriteDstResult(DstRow + i, j, UseDst32b, SrcAStyle, SumOfProductsDatum(c, ACol, BRow, d));
    }"""}


def arithmetic(body, op):
    """An arithmetic instruction's body with the exact floating point, and with rows ZEROACC left undefined read as 0."""
    start = body.index("float x = Multiplied" if op in ("MVMUL", "GAPOOL") else "float SrcAValFP")
    opening = body.rindex("{", 0, start)
    new = FLOAT["MVMUL" if op in ("MVMUL", "GAPOOL") else "ELW"].replace("@ADD@", str(op != "ELWMUL").lower())
    new = new.replace("@ADDDST@", "true" if op == "ELWMUL" else "AddDst").replace("@SUB@", "SrcBVal ^ 0x40000" if op == "ELWSUB" else "SrcBVal")
    body = body[:opening] + new + body[close(body, opening):]
    body = swap(body, "DstDecodeInt32(Dst32b[DstRow + i][j])", "DstDecodeInt32(ReadMath32b(DstRow + i, j))")
    body = re.sub(r"\bDst32b\[", "Dst32bUnmarked[", body)
    return swap(body, "bool DstRowBit2 = DstRow & 4;", "bool DstRowBit2 = DstRow & 4; if (DstRowBit2) NonContractualBehavior();")


def body_of(op, docs, chip):
    """One instruction's model: (definitions, body), after what its page says in prose has been applied."""
    name = OPS[op][0]
    if op == "REG2FLOP":
        text = page(docs, name)[-1]                          # to THCON configuration; the counters' form is a separate mode
    elif op == "SETGPR":
        text = page(docs, name)[0]
    elif op == "UNPACR_NOP" and chip == "wh":                # one model for each of the forms the low bits pick
        clear, give = page(docs, name, r"unctional model \(Wormhole")[0], page(docs, name, r"^Functional model$")[0]
        text = f"if (Mode == 1 || Mode == 5) {{\n{clear}\n}} else if (Mode == 7) {{\n{give}\n}} else if (Mode != 2) {{\n  NonContractualBehavior();\n}}\n"
    elif op == "UNPACR_NOP":
        text = "auto& ConfigState = Config[ThreadConfig[CurrentThread].CFG_STATE_ID_StateID];\n" + page(docs, name, r"unctional model \(Blackhole")[0]
        text = text.replace("ConfigState.THCON_SEC[WhichUnpacker].REG0_TileDescriptor.InDataFormat", "(WhichUnpacker ? ConfigState.THCON_SEC1_REG0_TileDescriptor : ConfigState.THCON_SEC0_REG0_TileDescriptor)")
        text = text.replace("ConfigState.THCON_SEC[WhichUnpacker].REG2_Out_data_format", "(WhichUnpacker ? ConfigState.THCON_SEC1_REG2_Out_data_format : ConfigState.THCON_SEC0_REG2_Out_data_format)")
    elif op == "STALLWAIT":
        text = page(docs, name, r"^Functional model$", "once the following happens")[0]
    else:
        text = "\n".join(page(docs, name))
    text = re.sub(r"^(void ApplyTo\(ADC& ADC_\)) \{(.*?)^\}", "", text, flags=re.S | re.M) if "void ApplyTo" not in text else text
    lambdas = ""
    if m := re.search(r"^void ApplyTo\(ADC& ADC_\) \{.*?^\}", text, re.S | re.M):
        lambdas = m[0].replace("void ApplyTo(ADC& ADC_)", "auto ApplyTo = [&](ADC& ADC_)") + ";\n"
        text = text[:m.start()] + text[m.end():]
        if "ThreadOverride = NewValue" in text:
            lambdas = "\n" + lambdas
    defines = "\n".join(re.findall(r"^#define[^\n]*", text, re.M))
    code = translate(re.sub(r"^#define[^\n]*\n?", "", text, flags=re.M))
    funcs, body = top_level(code)
    body = translate(lambdas) + body
    if op == "GAPOOL":                                       # GAPOOL.md: MVMUL's model with these three changes
        body = swap(body, "uint32_t NumRows = BroadcastSrcBRow ? 7 : 8;", "const bool BroadcastSrcBRow = false; uint32_t NumRows = 4;")
        body = swap(body, "bool DstRowBit2 = DstRow & 4;", "bool DstRowBit2 = false;")
        body = body.replace("[NumRows][16]", "[8][16]")
        start = body.index("bool DstRowBit2 = false;")
        body = body[:start] + "bool DstRowBit2 = DstRow & 4;" + body[start + len("bool DstRowBit2 = false;"):]
        body = arithmetic(body, op)
        body = swap(body, "bool DstRowBit2 = DstRow & 4; if (DstRowBit2) NonContractualBehavior();", "bool DstRowBit2 = false;")
    elif op == "MVMUL":
        body = arithmetic(body.replace("[NumRows][16]", "[8][16]"), op)
    elif op.startswith("ELW"):
        if op == "ELWSUB":
            body = swap(body, "int32_t Result = SrcAValInt + SrcBValInt;", "int32_t Result = SrcAValInt - SrcBValInt;")
        body = arithmetic(body, op)
    elif op in ("MOVA2D", "MOVB2D"):                         # they mark rows as valid themselves
        body = re.sub(r"\bDst(16|32)b\[", r"Dst\1bUnmarked[", body)
    elif op == "GMPOOL":                                     # ZEROACC.md: an undefined row reads as negative infinity here
        body = swap(body, "DstVal = Dst32b[DstRow][j];", "DstVal = Defined ? uint32_t(Dst32b[DstRow][j]) : 0x80ff0000;")
        body = swap(body, "DstVal = Dst16b[DstRow][j] << 16;", "DstVal = Defined ? Dst16b[DstRow][j] << 16 : 0x80ff0000;")
        body = swap(body, "DstRow &= 0x3fc;", "DstRow &= 0x3fc; const bool Defined = DstRowValid[UseDst32b ? Adj32NoSwizzle(DstRow) : Adj16(DstRow)];")
    elif op == "SETRWC":                                     # operands named like registers
        body = re.sub(r"(?<![.\w])(SrcA|SrcB|Dst)\b(?!\[)", r"\1Set", body)
        if chip == "wh":                                     # Wormhole has no Sp counter
            body = re.sub(r"if \(TTArchitecture == Blackhole && Sp\) \{[^{}]*\}", "", body)
    elif op == "WRCFG":                                      # BackendConfiguration.md: a write's immediate effects
        body = re.sub(r"Config\[StateID\]\[([^=]*)\] = ([^;]*);", r"ConfigWrite(StateID, \1, \2);", body)
    elif op == "STOREREG":
        body = swap(body, "*(uint32_t*)Addr =", "MmioWrite{Addr} =")
    elif op in ("STALLWAIT", "SEMWAIT"):                     # ttsim makes the thread wait at the instruction, the docs behind it
        body += "\nif (!WaitConditionsMet(WaitGate[CurrentThread].LatchedWaitInstruction)) { WaitGate[CurrentThread].LatchedWaitInstruction = {}; throw Waits{}; }"
    elif op == "REG2FLOP":
        body = swap(body, "uint32_t* ThConCfgBase = &Config[StateID][THCON_CFGREG_BASE_ADDR32];", "")
        body = swap(body, "memcpy(&ThConCfgBase[ThConCfgIndex & ~3], &GPRs[CurrentThread][InputReg & ~3], 16);",
                    "for (int i = 0; i < 4; ++i) Config[StateID][THCON_CFGREG_BASE_ADDR32 + (ThConCfgIndex & ~3) + i] = GPRs[CurrentThread][(InputReg & ~3) + i];")
        body = swap(body, "ThConCfgBase[ThConCfgIndex] =", "Config[StateID][THCON_CFGREG_BASE_ADDR32 + ThConCfgIndex] =")
    return defines, funcs, body


def operands(op, docs, chip):
    """[(name, low bit, width)] from the docs' encoding diagram."""
    name = DIAGRAM.get(OPS[op][0], op if op in ("GAPOOL", "ELWSUB") else OPS[op][0])
    if op == "UNPACR_NOP" and chip == "wh":                  # the clear's bit 2 is part of the other forms' mode
        return [("Mode", 0, 3), ("NegativeInfSrcA", 2, 1), ("BothBanks", 3, 1), ("WaitLikeUnpacr", 4, 1), ("WhichUnpacker", 23, 1)]
    if op == "UNPACR_NOP" and chip == "bh":                  # in the page's text, not in a diagram
        text = (docs / "TensixTile/TensixCoprocessor/UNPACR_NOP.md").read_text()
        line = re.search(r"^On Blackhole, `Mode` is bits 1:0.*$", text, re.M)[0]
        out = [(n, int(lo or hi), int(hi) - int(lo or hi) + 1) for n, hi, lo in re.findall(r"`(\w+)` (?:is )?bits? (\d+)(?::(\d+))?", line)]
        return out + [(n, int(lo), {"StreamId": 6, "MsgClrCnt": 3}[n]) for n, lo in re.findall(r"`(\w+)` (?:is placed )?from bit (\d+)", line)]
    name += "_BH" * (chip == "bh" and name + "_BH" in drawn.diagrams(docs))
    out = [(f[2].split()[0], f[0], f[1]) for f in drawn.diagrams(docs)[name][0] if f[0] < 24 and not f[2][0].isdigit()]
    if op in ("ADDGPR", "MULGPR"):                           # the …i diagram: the same bits, with bit 23 set
        out += [("RightImm6", 6, 6), ("OpBisConst", 23, 1)]
    if op == "SETRWC":
        out = [(n + "Set" * (n in ("SrcA", "SrcB", "Dst")), lo, w) for n, lo, w in out] + [("Sp", 4, 1)] * (chip == "bh")      # in the prose only
    return out


def shared(docs, chip):
    """What the instructions' pages lean on: the counters, Dst's views, and the helpers."""
    out = []
    dst = [f for f in top_level(translate("\n".join(page(docs, "Dst", "Dst|seudocode"))))[0] if re.match(r"\S+ (Adj\w+|Dst(De|En)code\w+)\(", f)]
    rwcs = "\n".join(page(docs, "RWCs", "RWCs"))
    adcs = "\n".join(page(docs, "ADCs", "ADCs"))
    strip = lambda t: re.sub(r"uint_t<TTArchitecture == (\w+) \? (\d+) : (\d+)>", lambda m: f"uint{m[2] if m[1] == {'wh': 'Wormhole', 'bh': 'Blackhole'}[chip] else m[3]}_t", t)
    rwcs = strip(rwcs)
    struct = re.search(r"^struct \{(.*?)^\} RWCs\[.*?\];", rwcs, re.S | re.M)
    fields = re.sub(r"if \(TTArchitecture (== Wormhole|>= Blackhole)\) \{([^}]*)\}", lambda m: m[2] if (m[1] == "== Wormhole") == (chip == "wh") else "", struct[1])
    out.append(translate("struct RWCsT {" + fields + "};").replace("  RWCsT() = default;", "  AbsentCounter ExtraAddrModBit;\n  RWCsT() = default;" if chip == "bh" else "  RWCsT() = default;") + "\nstatic RWCsT RWCs[3];")
    adc = re.search(r"^struct \{.*?^\} ADCs\[3\];", strip(adcs), re.S | re.M)[0]
    inner = re.search(r"struct \{[^{}]*\} Channel\[2\];", adc)[0]
    out.append(re.sub(rf"\b{UINT}\b", r"Small<\1>", f"struct ADC {{{inner}}};\nstatic struct {{ ADC Unpacker[2], Packers; }} ADCs[3];"))
    funcs = dst + top_level(translate(rwcs[struct.end():]))[0]
    math = top_level(translate("\n".join(page(docs, "MatrixUnitArithmetic"))))[0]
    funcs += [f for f in top_level(translate("\n".join(page(docs, "MatrixUnit", "seudocode helpers"))))[0]]
    write = next(b for b in page(docs, "BackendConfiguration", "Special cases") if "void ConfigWrite" in b)
    funcs += top_level(translate(write).replace("Config[0][j] = Value;\n    Config[1][j] = Value;", "Config[0][j] = Value;"))[0]
    structs = [f for f in math if f.startswith("struct")]
    funcs += [f for f in math if not f.startswith("struct")]
    funcs = list({re.match(r"\S+ (\w+)", f)[1]: f for f in funcs}.values())
    protos = "\n".join(re.sub(r" = [^,)]*", "", f.split("{", 1)[0]) .rstrip() + ";" if "=" not in f.split("{", 1)[0] else f.split("{", 1)[0].rstrip() + ";" for f in funcs)
    funcs = [re.sub(r" = [\w]+(?=[,)])", "", f.split("{", 1)[0]) + "{" + f.split("{", 1)[1] for f in funcs]
    gate = page(docs, "WaitGate", "Wait Gate")
    out.append(translate(gate[0][:gate[0].index("struct {\n")]) + "static struct { struct LatchedWaitInstruction LatchedWaitInstruction; } WaitGate[3];")
    funcs += top_level(translate(next(b for b in gate if "bool WaitConditionsMet" in b)))[0]
    funcs += [f for f in top_level(translate("\n".join(page(docs, "STALLWAIT", "Block mask"))))[0] if "BlockMaskBits" in f]
    protos += "\nbool KeepWaiting(unsigned c); Small<9> BlockMaskBits(uint8_t Opcode);\nbool WaitConditionsMet(const LatchedWaitInstruction& Wait);"
    text = (docs / "TensixTile/TensixCoprocessor/STALLWAIT.md").read_text()
    tables = re.split(r"^\|Condition mask[^\n]*\n|^\|\*\*C0\*\*\|The Scalar Unit \(ThCon\) is still", text, flags=re.M)[1:3]
    rows = re.findall(r"^\|\*\*C(\d+)\*\*\|`(Src[AB]\[[^`]*)`\|$", tables[chip == "bh"], re.M)
    if [int(c) for c, _ in rows] != ([5, 6, 7, 8] if chip == "bh" else [8, 9, 10, 11]):
        raise Changed(f"STALLWAIT's conditions on the banks aren't where they were: {rows}")
    # the other conditions are about work still under way, and there is none in one instruction on its own
    funcs.append("bool KeepWaiting(unsigned c) { switch (c) {\n" + "\n".join(f"  case {c}: return {t};" for c, t in rows) + "\n  default: return false; } }")
    return out + structs, protos, funcs


VIEWS = """
struct Dst16Cell { uint32_t r, c; bool mark; operator uint32_t() const { return DstBits[Adj16(r)][c]; }
  void operator=(uint32_t v) { DstBits[Adj16(r)][c] = v; if (mark) DstRowValid[Adj16(r)] = true; } };
struct Dst32Cell { uint32_t r, c; bool mark; operator uint32_t() const { return uint32_t(DstBits[Adj32(r)][c]) << 16 | DstBits[Adj32Low(r)][c]; }
  void operator=(uint32_t v) { DstBits[Adj32(r)][c] = v >> 16; DstBits[Adj32Low(r)][c] = v; if (mark) DstRowValid[Adj32NoSwizzle(r)] = true; } };
template <class C, bool Mark> struct DstView { struct Row { uint32_t r; C operator[](uint32_t c) { return {r, c, Mark}; } }; Row operator[](uint32_t r) { return {r}; } };
static DstView<Dst16Cell, true> Dst16b; static DstView<Dst32Cell, true> Dst32b;
static DstView<Dst16Cell, false> Dst16bUnmarked; static DstView<Dst32Cell, false> Dst32bUnmarked;
// How the Matrix Unit's arithmetic takes a datum from Dst and puts one back: MatrixUnitArithmetic.md works in FP32's layout, FP16's
// five exponent bits at the bottom of the exponent field. This glue is ours. ZEROACC.md: an undefined row reads as 0.
static uint32_t ReadMath32b(uint32_t r, uint32_t c) { return DstRowValid[Adj32NoSwizzle(r)] ? uint32_t(Dst32b[r][c]) : 0; }
static DstOperand ReadDstOperand(uint32_t r, uint32_t c, bool Use32b, uint32_t Style) {
  if (Use32b) { uint32_t x = DstDecodeFP32(ReadMath32b(r, c)); return DstOperand(x >> 31, x >> 23, x); }
  uint32_t x = DstRowValid[Adj16(r)] ? uint32_t(Dst16b[r][c]) : 0;
  if (Style == FP16) { x = DstDecodeFP16(x); return DstOperand(x >> 15, x >> 10 & 31, x << 13); }
  x = DstDecodeBF16(x); return DstOperand(x >> 15, x >> 7, x << 16);
}
static void WriteDstResult(uint32_t r, uint32_t c, bool Use32b, uint32_t Style, uint32_t v) {
  if (Use32b) Dst32bUnmarked[r][c] = DstEncodeFP32(v);
  else if (Style == FP16) Dst16bUnmarked[r][c] = DstEncodeFP16((v >> 31) << 15 | (v >> 23 & 31) << 10 | (v >> 13 & 0x3ff));
  else Dst16bUnmarked[r][c] = DstEncodeBF16(v >> 16);
}
"""


def banks(chip, used, text):
    """ConfigBank and ThreadBank: raw words, and the names the models in `text` read them by. A name this chip lacks can only be read
    in another chip's branch; if a model did read one, the run would be left out."""
    names, numbers = settings(chip)
    sizes = {False: numbers["CFG_STATE_SIZE"] * 4, True: numbers["THD_STATE_SIZE"]}
    keep = {t: [0] * sizes[t] for t in sizes}
    for a, s, m, t in names.values():
        while m:                                             # a 128-bit field spans four words
            keep[t][a] |= m & 0xffffffff
            a, m = a + 1, m >> 32
    out = []
    for thread, struct in ((False, "ConfigBank"), (True, "ThreadBank")):
        out.append(f"static const uint32_t {struct}Keeps[{sizes[thread]}] = {{{', '.join(f'{x:#x}u' for x in keep[thread])}}};")
        fields = [f"  Setting<{a}, {s}, {m & 0xffffffff:#x}u> {n};" for n, (a, s, m, t) in names.items() if t == thread and n in used]
        fields += [f"  Absent {n};" for n in sorted(set(re.findall((r"\bThreadConfig\[\w+\]" if thread else r"\b(?:ConfigState|Config\[\w+\])") + r"\.(\w+)", text))) if n not in names and n + "_SEC" not in SEC and n not in SEC]
        for sec, count in SEC.items():
            mine = {n[len(sec) + 1:] for n, x in names.items() if n.startswith(sec + "0_") and x[3] == thread}
            if not mine:
                continue
            each = sorted({re.sub(r"^\d+_", "", n[len(sec):]) for n in names if n.startswith(sec + "0_")})
            rows = ", ".join("{" + ", ".join("{%d, %d, %#xu}" % names[f"{sec}{i}_{f}"][:3] for f in each) + "}" for i in range(count) if f"{sec}{i}_{each[0]}" in names)
            count = sum(f"{sec}{i}_{each[0]}" in names for i in range(count))
            out.append(f"struct {sec}_view {{ struct Row {{ Value {', '.join(each)}; }};\n  Row operator[](unsigned i) const {{ static const uint32_t at[{count}][{len(each)}][3] = {{{rows}}};\n"
                       f"    auto f = [&](int k) {{ const uint32_t *q = at[i % {count}][k]; return Value{{(((const uint32_t *)this)[q[0]] & q[2]) >> q[1]}}; }}; return {{{', '.join(f'f({k})' for k in range(len(each)))}}}; }} }};")
            fields.append(f"  {sec}_view {sec};")
        cell = "Word" if not thread else "ThreadWord"
        out.append(f"struct {struct} {{ union {{ uint32_t raw[{sizes[thread]}];\n" + "\n".join(fields) + f"\n  }}; {struct}() {{}} {cell} operator[](unsigned j); }};")
    globals_ = numbers["GLOBAL_CFGREG_BASE_ADDR32"]
    head = "struct ConfigBank; struct ThreadBank;\nstruct Word { ConfigBank *b; unsigned j; operator uint32_t() const; void operator=(uint32_t v); void operator=(const Word &w) { *this = uint32_t(w); } };\nstruct ThreadWord { struct V { ThreadBank *b; unsigned j; void operator=(uint32_t v); } Value; };\n"
    tail = f"""static ConfigBank Config[2]; static ThreadBank ThreadConfig[3];
Word ConfigBank::operator[](unsigned j) {{ return {{this, j}}; }}
ThreadWord ThreadBank::operator[](unsigned j) {{ return {{{{this, j}}}}; }}
Word::operator uint32_t() const {{ return j < {sizes[False]} ? b->raw[j] : 0; }}
// BackendConfiguration.md: only bits which belong to a field are kept, and words from GLOBAL_CFGREG_BASE on are one for both banks
void Word::operator=(uint32_t v) {{ if (j >= {sizes[False]}) return; if (v & ~ConfigBankKeeps[j]) NonContractualBehavior(); v &= ConfigBankKeeps[j]; if (j >= {globals_}) Config[0].raw[j] = Config[1].raw[j] = v; else b->raw[j] = v; }}
void ThreadWord::V::operator=(uint32_t v) {{ if (v & ~ThreadBankKeeps[j]) NonContractualBehavior(); b->raw[j] = v & ThreadBankKeeps[j]; }}
"""
    tail += f"enum {{ GLOBAL_WORDS = {globals_}, THCON_WORDS = {numbers['THCON_CFGREG_BASE_ADDR32']} }};\n"
    return head + "\n".join(out) + "\n" + tail, names, numbers


PLANTED = {  # known errors to put in the docs' side, one for each instruction: {instruction: (text in its model, what replaces it)}
    "MVMUL": ("SrcARow + k][j]", "SrcARow + (k ^ (k == 15))][j]"), "GAPOOL": ("RWCs[CurrentThread].SrcA & 0x30", "RWCs[CurrentThread].SrcA & 0x20"),
    "GMPOOL": ("MatrixUnit.SrcABank ^= 1", "MatrixUnit.SrcABank ^= 0"), "ELWADD": ("i < 8", "i < 7"), "ELWSUB": ("i < 8", "i < 7"), "ELWMUL": ("i < 8", "i < 7"),
    "MOVA2D": ("SrcRow &= 0x38", "SrcRow &= 0x30"), "MOVB2D": ("Column < 16", "Column < 15"), "MOVD2A": ("Column < 16", "Column < 15"), "MOVD2B": ("Column < 16", "Column < 15"),
    "MOVB2A": ("[SrcARow + i][Column] = SrcVal", "[SrcARow + i][Column ^ 1] = SrcVal"), "ZEROACC": ("i < 16", "i < 15"), "ZEROSRC": ("SrcB[Bank][i][j] = 0u", "SrcB[Bank][i][j] = i == 63"),
    "CLEARDVALID": ("if (!KeepReadingSameSrc)", "if (KeepReadingSameSrc)"), "TRNSPSRCB": ("RowBase(16)", "RowBase(0)"),
    "SETRWC": ("RWC.SrcB_Cr = RWC.SrcB;", ""), "INCRWC": ("RWC.Dst = RWC.Dst_Cr;", ""), "SETADC": ("Ch.Z_Cr = NewValue", "Ch.Z_Cr = 0"), "SETADCXX": ("ADC_.Channel[1].X_Cr = X1Val", "ADC_.Channel[1].X_Cr = X0Val"),
    "SETADCXY": ("ADC_.Channel[1].Y_Cr = Y1Val", "ADC_.Channel[1].Y_Cr = Y0Val"), "SETADCZW": ("ADC_.Channel[0].W_Cr = W0Val", "ADC_.Channel[0].W_Cr += W0Val"), "INCADCXY": ("X1Inc", "X0Inc"), "INCADCZW": ("W1Inc", "W0Inc"),
    "ADDRCRXY": ("ADC_.Channel[0].Y = ADC_.Channel[0].Y_Cr", "ADC_.Channel[0].Y += Y0Inc"), "ADDRCRZW": ("ADC_.Channel[1].Z = ADC_.Channel[1].Z_Cr", "ADC_.Channel[1].Z += Z1Inc"),
    "ADDGPR": ("LeftVal + RightVal", "LeftVal + RightVal + !RightVal + (LeftVal >> 31)"), "MULGPR": ("(RightVal & 0xFFFFu)", "(RightVal & 0x7FFFu)"), "SETGPR": ("(OldValue & 0xffff0000)", "(OldValue & 0xfffe0000)"),
    "REG2FLOP": ("GPRs[CurrentThread][InputReg]", "GPRs[CurrentThread][InputReg ^ 1]"), "STOREREG": ("AddrLo << 2", "(AddrLo ^ 1) << 2"), "DMANOP": ("", "GPRs[CurrentThread][0] ^= 1;"),
    "SETC16": (".Value = NewValue", ".Value = NewValue ^ 1"), "WRCFG": ("ConfigWrite(StateID, CfgIndex, GPRs[CurrentThread][InputReg])", "ConfigWrite(StateID, CfgIndex, GPRs[CurrentThread][InputReg ^ 1])"),
    "RDCFG": ("= Config[StateID][CfgIndex];", "= Config[StateID][CfgIndex] | 1;"), **{f"RMWCIB{i}": ("NewValue32 & Mask32", "NewValue32") for i in range(4)},
    "CFGSHIFTMASK": ("ScratchIndex < 3 ? ScratchIndex : CurrentThread", "ScratchIndex & 1"),
    "SEMINIT": (".Max = NewMax", ".Max = NewValue"), "SEMPOST": ("+= 1", "+= 2"), "SEMGET": ("-= 1", "-= 2"), "ATGETM": ("HeldBy = CurrentThread;", "HeldBy = Nobody;"), "ATRELM": ("HeldBy = Nobody", "HeldBy = CurrentThread"),
    "STALLWAIT": ("BlockMask ? BlockMask :", "BlockMask ? BlockMask & 0xff :"), "SEMWAIT": (".SemaphoreMask = SemaphoreMask", ".SemaphoreMask = SemaphoreMask & 0x7f"),
    "GATESRCRST": ("", "SrcB[0][5][3] = 1;"), "SETDVALID": ("Unpackers[1].SrcBank ^= 1", "Unpackers[1].SrcBank ^= 0"), "UNPACR_NOP": ("i < 64", "i < 63"),
}
UNREACHED = {"wh": set(), "bh": {"REG2FLOP", "SETDVALID"}}              # the docs call every use of these non-contractual on Blackhole


def opcodes(docs, chip):
    """An enum of the instruction names BlockMaskBits lists, numbered by the docs' encodings (by ttsim's table where there is no diagram)."""
    text = next(b for b in page(docs, "STALLWAIT", "Block mask") if "BlockMaskBits" in b)
    known = {}
    for name, (fields, *_) in drawn.diagrams(docs).items():
        for f in fields:
            if f[0] == 24 and f[1] == 8 and re.fullmatch("0x[0-9A-Fa-f]+", f[2]):
                known.setdefault(name.split("_BH")[0], int(f[2], 16))
    alias = {"ADDDMAREG": "ADDGPR", "SUBDMAREG": "SUBGPR", "MULDMAREG": "MULGPR", "BITWOPDMAREG": "BITWOPGPR", "SHIFTDMAREG": "SHIFTGPR", "CMPDMAREG": "CMPGPR", "SETDMAREG": "SETGPR", "SFPSTOCHRND": "SFP_STOCH_RND"}
    here = ttcore.isa(chip)
    out, listed = [], []
    for i, name in enumerate(dict.fromkeys(re.findall(r"case (\w+):", text))):
        theirs = here.get(alias.get(name, name))
        code = known.get(name, theirs and theirs["opcode"])
        if theirs and theirs["opcode"] == code:
            listed.append(code)
        out.append(f"{name} = {code if theirs else 1000 + i}")
    return f"enum Opcodes {{ {', '.join(out)} }};\nstatic const uint8_t Listed[] = {{{', '.join(map(str, listed))}}};\n"


def model(docs, chip, planted=()):
    have = ttcore.isa(chip)
    ops = [op for op in OPS if op in have and not have[op]["unsupported"]]
    parts = {op: body_of(op, docs, chip) for op in ops}
    structs, protos, funcs = shared(docs, chip)
    names = settings(chip)[0]
    by_name = {re.match(r"\S+ (\w+)", f)[1]: f for f in funcs}

    def reads(text, seen):
        for f in by_name:
            if f not in seen and re.search(rf"\b{f}\(", text):
                seen.add(f)
                reads(by_name[f], seen)
        return seen
    whole, rows, tables = [], [], []
    used = set()
    for op in ops:
        defines, own, body = parts[op]
        for old, new in [PLANTED[op][:2]] if op in planted else []:
            body = swap(body, old, new, body.count(old) or 1) if old else new + "\n" + body
        text = body + "\n".join(own)
        closure = text + "\n".join(by_name[f] for f in reads(text, set()))
        if re.search(r"Dst(16|32)b|DstOperand", text):
            closure += "\n".join(by_name[f] for f in ("Adj16", "Adj32"))
        mine = {n for n in names if re.search(rf"\.{n}\b", closure)}
        for sec in SEC:
            if re.search(rf"\.{sec}\[", closure):
                mine |= {n for n in names if re.match(rf"{sec}\d+_", n)}
        used |= mine
        ops_ = operands(op, docs, chip)
        takes = " ".join(f"{'bool' if w == 1 and n not in ('Channel',) else f'Small<{w}>'} {n}({f'word >> {lo} & {(1 << w) - 1}'}); (void){n};" for n, lo, w in ops_ if f"bool {n} =" not in body)
        if op.startswith("RMWCIB"):
            takes += f" const uint32_t Index1 = {op[-1]};"
        mask = sum(((1 << w) - 1) << lo for _, lo, w in ops_)
        fixed = have[op]["opcode"] << 24 | (1 << 19 if op in ("GAPOOL", "GMPOOL") else 0)
        undef = "\n".join(f"#undef {re.split(r'[ (]', d)[1]}" for d in defines.split("\n") if d)
        whole.append(f"namespace {op}_page {{\n{undef}\n{defines}\n" + "\n".join([f for f in own if f.startswith("struct")] + [f.split("{", 1)[0].rstrip() + ";" for f in own if not f.startswith("struct")] + [f for f in own if not f.startswith("struct")])
                     + f"\nstatic void run(uint32_t word) {{ {takes}\n{body}\n}}\n}}")
        knobs = []
        for n in sorted(mine):
            a, s, m, t = names[n]
            m &= 15 if n.endswith("TileDescriptor") else 0xffffffff      # the models read its data format only
            often = next((v for k, v in OFTEN.items() if n == k or (re.match(r"[A-Z_]+_SEC\d+_", n) and n.endswith("_" + k))), 8)
            kind = 1 if re.search(r"FORMAT_SPEC_REG\w*_Src[AB](_val)?$", n) else 2 if n == "ALU_ACC_CTRL_INT8_math_enabled" else 3 if n == "DEST_TARGET_REG_CFG_MATH_Offset" else 4 if n == "CFG_STATE_ID_StateID" else 0
            knobs.append(f"{{{a}, {s}, {m:#x}u, {int(t)}, {64 if kind == 1 else often}, {kind}}}")
        tables.append(f"static const Knob {op}_knobs[] = {{{', '.join(knobs) or '{}'}}};")
        modes = [(n, lo, w) for want in OPS[op][2] for n, lo, w in ops_ if n == want]
        listed = lambda x: "{" + ", ".join(f'{{"{n}", {lo}, {w}}}' for n, lo, w in x) + "}"
        align = sum(7 << lo for n, lo, w in ops_ if n in ("DstRow", "SrcRow", "SrcARow", "SrcBRow", "Imm10") and OPS[op][1] == "Matrix")
        rows.append(f'{{"{op}", {fixed:#x}u, {mask:#x}u, {align:#x}u, docs::{op}_page::run, tensix_decode_{op.lower()}, docs::{op}_knobs, {len(knobs)}, "{OPS[op][1]}", {len(modes)}, {listed(modes)}}},')
    text, _, numbers = banks(chip, used, "\n".join(whole + funcs))
    literal = lambda t: re.sub(r"\b\w+_(?:ADDR32|SHAMT|MASK)\b|\b(?:CFG|THD)_STATE_SIZE\b", lambda m: str(numbers[m[0]]), t)
    names_ = {n: numbers[n] for n in ("GLOBAL_CFGREG_BASE_ADDR32",)}
    text = opcodes(docs, chip) + text
    out = "namespace docs {\n#include \"units_docs.h\"\n" + text + "\n".join(structs) + "\n" + literal(protos) + VIEWS + literal("\n\n".join(funcs)) + "\n" + literal("\n\n".join(whole))
    return out + "\nstruct Knob { uint16_t word, shift; uint32_t mask; uint8_t thread, often, kind; };\n" + "\n".join(tables) + "\n}\n", "\n".join(rows)


def stored(chip):
    """C++ that reads each settings word where ttsim keeps it, found from the writes in its source, so that a mask it got wrong shows."""
    src = ttcore.source_dir() / "src"
    text = (src / "tensix.cpp").read_text()
    text = text[text.index("void tensix_cfg_wr32("):]
    text = text[:text.index("#undef CFG_REG_BANKED_WR")]
    first, rest = text.split("#if TT_ARCH_VERSION == 0\n        CFG", 1)
    mine = first + "CFG" + rest.split("#elif TT_ARCH_VERSION == 1")[chip == "bh"]
    out = [f"case {i}: v = s.config[b].cfg{i}; return true;" for i in re.findall(r"CFG_REG_BANKED_WR\((\d+)\)|case \d+: p_tensix->config\[bank\]\.cfg(\d+) =", mine) for i in i if i]
    out += [f"case {i}: v = s.cfg{i}; return true;" for i in re.findall(r"CFG_REG_WR\((\d+)\)", mine)]
    numbers = settings(chip)[1]
    out.append(f"case {numbers['RISC_PREFETCH_CTRL_Enable_Trisc_ADDR32']}: v = g_t_tiles[0].risc_prefetch_ctrl; return true;")
    for name, field in re.findall(r"case (\w+_ADDR32): p_tile->(\w+) = data;", mine):
        out.append(f"case {numbers[name]}: v = g_t_tiles[0].{field}; return true;")
    regs = (src / "_out" / chip / "tensix_regs.h").read_text()
    threads = sorted({int(i) for i in re.findall(r"uint16_t thread_cfg(\d+);", regs)})
    cases = "\n    ".join(f"case {i}: v = s.thread[t].thread_cfg{i}; return true;" for i in threads)
    fields = re.findall(r"case \w+_ADDR32: p_tile->(\w+) = data;", mine) + ["risc_prefetch_ctrl"]
    return (f"static void clear_tile_words() {{ auto &t = g_t_tiles[0]; {' '.join(f't.{f} = 0;' for f in fields)} }}\n"
            "static bool stored(const TensixState &s, int b, uint32_t w, uint32_t &v) { switch (w) {\n    " + "\n    ".join(out) + "\n    default: return false; } }\n"
            "static bool stored_thread(const TensixState &s, int t, uint32_t w, uint32_t &v) { switch (w) {\n    " + cases + "\n    default: return false; } }\n")


def build(chip, where, docs, planted=()):
    where.mkdir(parents=True, exist_ok=True)
    text, rows = model(docs, chip, planted)
    (where / "units_model.inc").write_text(text)
    (where / "units_rows.inc").write_text(rows)
    (where / "units_words.inc").write_text(stored(chip))
    src, arch = ttcore.source_dir() / "src", f"-DTT_ARCH_VERSION={0 if chip == 'wh' else 1}"
    flags = ["-std=c++20", "-O2", "-w", "-ffp-contract=off", "-fno-strict-aliasing", arch, f"-I{where}", f"-I{HERE}", f"-I{src}", f"-I{src}/_out/{chip}"]
    for file, out, more in ((src / "common.cpp", "units_common.o", ["-Dttsim_error=ttsim_error_stops"]), (HERE / "units_main.cpp", "units_main.o", [])):
        done = subprocess.run(["clang++", *flags, "-c", str(file), "-o", str(where / out), *more], capture_output=True, text=True)
        if done.returncode:
            sys.exit("\n".join(x[:400] for x in done.stderr.splitlines() if "error:" in x)[:9000])
    objects = [str(src / "_out" / chip / f"{n}.o") for n in ("tile", "pcie", "rv32", "sim", "libttsim")]
    done = subprocess.run(["clang++", str(where / "units_main.o"), str(where / "units_common.o"), *objects, "-o", str(where / "run-units")], capture_output=True, text=True)
    if done.returncode:
        sys.exit(done.stderr[:3000])
    return where / "run-units"


GLUE = ("Where the page writes the arithmetic as ordinary float, we put in the bit-exact functions of MatrixUnitArithmetic.md, and a Dst row marked undefined reads as 0 (negative infinity in GMPOOL). "
        "That part is our reading of the pages, so agreement there is weaker evidence.")
NOT_HELD = "The unpackers' own row counters and WriteThread aren't in ttsim, so they weren't compared."
WAITS = "What it latches was compared, and whether it waits on a semaphore or a source bank. That the other conditions, on work still under way, hold with nothing under way is our reading. When it waits for real work was not compared."
LEFT = {  # what the comparison of an instruction leaves out or takes on our reading: {instruction or unit: text}
    **{op: GLUE for op in ("MVMUL", "GAPOOL", "GMPOOL", "ELWADD", "ELWSUB", "ELWMUL")},
    **{op: "A Dst row marked undefined reads as 0, which is our reading of ZEROACC.md. BLOCK_DEST_MOV was always 0." for op in ("MOVD2A", "MOVD2B")},
    **{op: "BLOCK_DEST_MOV was always 0." for op in ("MOVA2D", "MOVB2D", "MOVB2A")},
    "STALLWAIT": WAITS + " Which opcodes each block bit holds back was compared for the instructions both sides list.", "SEMWAIT": WAITS,
    "SETGPR": "Only the immediate form was compared.", "REG2FLOP": "Only the form that writes configuration was compared, not the one for the Scalar Unit's counters.",
    "SETDVALID": NOT_HELD, "UNPACR_NOP": NOT_HELD, "ATGETM": "One instruction at a time: threads queueing for a mutex were not compared.", "ATRELM": "One instruction at a time: threads queueing for a mutex were not compared.",
    "STOREREG": "The address and data it hands to the tile were compared, not what the register does with them.",
    **{op: "Only settings that ttsim keeps were compared; it stops at the others. Seeding the random generators was left out." for op in ("SETC16", "WRCFG", "RMWCIB0", "RMWCIB1", "RMWCIB2", "RMWCIB3", "CFGSHIFTMASK")},
    "RDCFG": "Only settings that ttsim keeps were compared; it stops at the others.",
}
BIAS = "ttsim turns on a bias bit when an address mode's BiasIncr is odd, and stops at the next instruction that uses an address mode. RWCs.md says only Wormhole has that bit. Everything else those runs changed was the same."
WHY_NOT = {  # why an instruction ttsim has wasn't compared
    "NOP": "Its page describes no change of state, so there is nothing to compare.", "SFPNOP": "It changes nothing on its page or in ttsim, so there is nothing to compare.",
    **{op: "Not compared: it changes which instructions the thread sends on, not registers. That needs the docs' expander models run on whole programs against ttsim's instruction queue, which we haven't built." for op in ("MOP", "MOP_CFG", "REPLAY")},
    "UNPACR": "Not compared: its model reads tiles from L1 through descriptors, address counters and format conversions spread over several pages, and we haven't put those together.",
    "PACR": "Not compared: its model is spread over the packers' address, edge-mask, ReLU, format and compression pages and writes streams to L1, and we haven't put those together.",
    "SFPLOADMACRO": "Not compared: ttsim stops at every use of it, on purpose.",
    "REG2FLOP": "Not compared: the docs call every use of it on Blackhole non-contractual, so they promise no result.",
    "SETDVALID": "Not compared: the docs call every use of it on Blackhole non-contractual, so they promise no result.",
}

COLUMNS = ["op", "mode", "runs", "same", "waited", "differ", "refused", "open", "both", "bias", "why", "first"]


def compare(chip, trials=400, planted=(), only=""):
    """{instruction: [{mode, runs, same, waited, differ, refused, open, both, why: [reasons], first}]}"""
    exe = build(chip, ttcore.HOME / "audit" / (chip + "-units" + "-planted" * bool(planted)), ttcore.docs(), planted)
    out = {}
    fields = {op: [[n, lo, w] for want in OPS[op][2] for n, lo, w in operands(op, ttcore.docs(), chip) if n == want] for op in OPS if op in ttcore.isa(chip)}
    for line in subprocess.run([str(exe), str(trials), only], capture_output=True, text=True, check=True).stdout.splitlines():
        x = dict(zip(COLUMNS, line.split("\t")))
        x.update({k: int(x[k]) for k in COLUMNS[2:10]}, why=[w for w in x["why"].split(" | ") if w], fields=fields[x["op"]])
        out.setdefault(x.pop("op"), []).append(x)
    return out


if __name__ == "__main__":
    try:
        got = compare(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 400, only=sys.argv[3] if len(sys.argv) > 3 else "")
    except drawn.NoDiagrams as err:
        sys.exit(str(err))
    for op_, rows_ in got.items():
        for r in rows_:
            print(f"{op_:13}{r['mode']:60} runs {r['runs']:6} same {r['same']:6} (waited {r['waited']}) differ {r['differ']:5} refused {r['refused']:6} open {r['open']:5} both {r['both']:5} bias {r['bias']:2}  {r['first']}")
        for w in list(dict.fromkeys(w for r in rows_ for w in r["why"]))[:12]:
            print("     ", w)
