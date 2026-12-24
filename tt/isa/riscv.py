"""The five baby RISC-V cores of a Tensix tile, in our words, from BabyRISCV/README.md and InstructionSet.md of the docs.

Cycles are the docs' and none was measured here. `None` where the docs give nothing for that chip.
"""
CORES = {"B": "moves data; starts the others", "T0": "issues to Tensix thread 0, usually unpacking", "T1": "issues to Tensix thread 1, usually math",
         "T2": "issues to Tensix thread 2, usually packing", "NC": "moves data"}
MARCH = {"wh": "rv32im", "bh": "rv32im_zicsr_zaamo_zba_zbb"}
README, SET = "BabyRISCV/README", "BabyRISCV/InstructionSet"

# (extension, its instructions here, cores on Wormhole, cores on Blackhole, what differs from the standard, page)
EVERY = tuple(CORES)
EXTENSIONS = [
    ("RV32I", "the base integer set", EVERY, EVERY, "Nothing ever traps. fence does nothing on Wormhole; on Blackhole it doesn't wait for stores to arrive. ebreak stops the core for a debugger; ecall does too on Wormhole and does nothing on Blackhole.", SET),
    ("M", "mul mulh mulhsu mulhu div divu rem remu", EVERY, EVERY, "", README),
    ("Zicsr", "csrrw csrrs csrrc csrrwi csrrsi csrrci", (), EVERY, "", SET),
    ("Zaamo", "amoadd.w amoswap.w amoxor.w amoor.w amoand.w amomin.w amomax.w amominu.w amomaxu.w", (), EVERY, "Only on L1. There is no lr.w or sc.w.", SET),
    ("Zba", "sh1add sh2add sh3add", (), EVERY, "", SET),
    ("Zbb", "andn clz cpop ctz max maxu min minu orc.b orn rev8 rol ror rori sext.b sext.h xnor zext.h", (), EVERY, "", SET),
    ("Other bit instructions", "pack brev8 grevi", (), EVERY, "grevi is from a draft that the final standard left out.", SET),
    ("Zicntr, in part", "cycle and instret", (), EVERY, "There is no time counter.", SET),
    ("F, in part", "single precision", (), EVERY, "Always rounds to nearest, so a C cast to an integer rounds as well. Denormals become zero, and multiply-add isn't fully fused. fdiv.s and fsqrt.s hang the core.", SET),
    ("Zfh, in part", "half precision", (), EVERY, "As for F. A control bit switches it to BF16. fdiv.h and fsqrt.h hang the core.", SET),
    ("V, in part", "vector, 16-byte registers", (), ("T2",), "No division, square root or reciprocal. On the other cores a vector instruction hangs the core.", SET),
    (".ttinsn", "pushes one fixed Tensix instruction", EVERY, EVERY, "Tenstorrent's own, in the space of the compressed instructions, which don't exist here. Up to four in a row are fused and pushed in one cycle on Blackhole's T cores.", SET),
]
# (instructions, Wormhole, Blackhole, page). Cycles in the unit that does the arithmetic.
TIMING = [
    ("integer, except those below", "1", "1", README),
    ("mul mulh mulhsu mulhu", "2, and the next instruction waits", "1, then 1 in a second stage", README),
    ("div divu rem remu", "2 when dividing by 0 or 1, else 6 to 33", "2 when dividing by 0 or 1, else 6 to 33", README),
    ("a branch predicted wrongly", "2 lost", "4 lost", README),
]
LOADS = [       # (from, Wormhole, Blackhole), cycles until the value can be used
    ("the core's own memory", "2", "2"), ("L1", "≥ 8", "2 from the small data cache, else ≥ 8"), ("L1, with an atomic instruction", None, "≥ 12"), ("mailboxes and semaphores", "≥ 3", "≥ 3"),
    ("Tensix registers and settings", "≥ 4", "≥ 4"), ("NoC registers", "≥ 7", "≥ 7"),
]
