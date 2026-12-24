"""Every stage an instruction goes through in a Tensix tile, from fetch to pack, with the page each figure comes from. chip_facts.py writes it to chips/.

Two pipelines: that of each small RISC-V core, whose stores push Tensix instructions, and that of the coprocessor, which takes them.
Nothing here was measured or taken from ttsim. A figure the documents leave out is unknown, with the page that was read."""
from chip_facts import BH, C, IC, RV, T, WH, D, U, W

PUSH, ORDER, GATE, SYNC = T + "BabyRISCV/PushTensixInstruction.md", T + "BabyRISCV/MemoryOrdering.md", C + "WaitGate.md", C + "SyncUnit.md"
MU, VU, SU, CU, MISC = C + "MatrixUnit.md", C + "VectorUnit.md", C + "ScalarUnit.md", C + "ConfigurationUnit.md", C + "MiscellaneousUnit.md"
UNP, PCK, MACRO, MOVER = C + "UNPACR_Regular.md", C + "Packers/README.md", C + "SFPLOADMACRO.md", T + "Mover.md"
FIRST = {WH: "Diagrams/Out/TensixFrontend.svg", BH: "Diagrams/Out/TensixFrontend_BH.svg"}
CORE = {WH: "Diagrams/Out/BabyRISCV.svg", BH: "Diagrams/Out/BabyRISCV_BH.svg"}
UNITS = ["sync", "unpack", "fpu", "sfpu", "pack", "thcon", "cfg", "mover", "misc"]
ONE = "instructions/cycle"
LEAST, MOST = {"least": True}, {"most": True}
THREADS, THREADS_RV, ANY = (3, "threads", "The three Tensix threads."), (8, "threads and cores", "The three Tensix threads and the five RISC-V cores."), (9, "units", "Every unit.")
CORES = [{"id": "riscv", "name": "RISC-V core", "about": "Five small ones in each tile, called B, NC, T0, T1 and T2. They push the Tensix instructions."},
         {"id": "tensix", "name": "Tensix coprocessor", "about": "One in each tile, with three threads, one each for T0, T1 and T2. It does the arithmetic."}]


def stages(chip) -> list[dict]:
    wh, out = chip == WH, []

    def add(id_, stage, name, kind_of, each, users, next_, takes, about, **values):
        """each: how many one core has. For a RISC-V part, users says which of the five have it."""
        rv = id_.startswith("rv_")
        page = next((v["source"] for v in values.values() if isinstance(v, dict) and "source" in v), RV)
        count = W(each, "", RV if rv else C + "README.md", "In " + users + "." if rv else "One for each thread." if users == "one Tensix thread" else "In one coprocessor.")
        n, unit, note = (1, "", "That core alone.") if rv else users if isinstance(users, tuple) else (1, "thread", "Each thread has its own.")
        out.append({"id": id_, "core": "riscv" if rv else "tensix", "stage": stage, "name": name, "kind_of": kind_of, "count": count, "shared_by": D(n, unit, page, "", note),
                    "next": next_, "takes": takes, "about": about, **({"per": "thread"} if users == "one Tensix thread" else {}), **{k: v for k, v in values.items() if v is not None}})

    # ------------------------------------------------ the RISC-V cores
    add("rv_predict", "front", "Branch predictor", "predictor", 1, "each of the five cores", ["rv_fetch"], ["branch", "jump"],
        "Guesses every jump and branch, so fetch runs ahead. A wrong guess throws away what was fetched.",
        latency=D(2, "cycles", RV, r"mispredicted branch causes a two cycle pipeline bubble", "Lost after a wrong guess, more if the target isn't in the instruction cache.") | LEAST if wh
        else D(4, "cycles", RV, r"mispredicted branch causes a four cycle pipeline bubble", "Lost after a wrong guess, more if the target isn't in the instruction cache.") | LEAST,
        size=U(RV, "The page doesn't say how many branches it remembers, or how it guesses."))
    add("rv_prefetch", "front", "Instruction prefetcher", "queue", 1, "each of the five cores", ["rv_fetch"], ["all"],
        "Asks L1 for the lines after the current one. Off until software turns it on.",
        size=W(7 if wh else 15, "lines", IC, "The setting has 3 bits." if wh else "The setting has 4 bits.") | MOST,
        rate=D(16, "bytes/request", IC, r"requests the 16-byte cache lines after the current one"))
    add("rv_fetch", "front", "Fetch", "width", 1, "each of the five cores", ["rv_int" if wh else "rv_ex1"], ["all"],
        "Reads the instruction cache and sends on one instruction a cycle, in order. The documents draw no separate decode stage.",
        rate=D(1, ONE, RV, r"capable of sending one instruction per cycle to " + ("the Integer Unit" if wh else "EX1")),
        size=D(2 if wh else 4, "stages", CORE[chip], r"\(two stages\)" if wh else r"\(four stages\)"),
        width=W(1, "instructions", RV, "One slot, as it sends on one a cycle. The page doesn't describe decode."))
    if not wh:
        add("rv_fuse", "front", "Fusion of pushes", "width", 1, "T0, T1 and T2 only", ["rv_ex1"], ["store"],
            "The instruction cache joins neighbouring pushes of Tensix instructions into one, from the second time it runs them.",
            width=D(4, "pushes", PUSH, r"sequences of up to four adjacent `\.ttinsn` instructions can be fused together"))
    if wh:
        add("rv_int", "back", "Integer unit", "unit", 1, "each of the five cores", ["rv_lsu"], ["all"],
            "Runs one instruction at a time, once its registers are known, and checks the guess of every branch.",
            rate=D(1, ONE, RV, r"Most instructions spend _exactly_ one cycle in the Integer Unit", "A multiply takes 2 cycles. A divide takes 2, or 6 to 33."),
            latency=D(1, "cycles", RV, r"Every instruction spends at least one cycle in the Integer Unit"))
    else:
        add("rv_ex1", "back", "First stage (EX1)", "unit", 1, "each of the five cores", ["rv_ex2", "rv_lsu", "rv_retire"], ["all"],
            "Integer work, addresses and branches. An instruction waits here until its registers are known and the retire queue has room.",
            rate=D(1, ONE, RV, r"Most integer instructions spend exactly one cycle in EX1", "A divide stays 2 cycles, or 6 to 33."), latency=D(1, "cycles", RV, r"Every instruction spends at least one cycle in EX1"))
        add("rv_ex2", "back", "Second stage (EX2)", "unit", 1, "each of the five cores", ["rv_ex3", "rv_retire"], ["mul", "fp"],
            "Finishes multiplies and floating point, one cycle after EX1.", latency=D(1, "cycles", RV, r"spend exactly one cycle in EX1, and then exactly one cycle in EX2"))
        add("rv_ex3", "back", "Third stage (EX3)", "unit", 1, "T2 only", ["rv_retire"], ["simd"],
            "Only T2 has it, for vector instructions of 128 bits.", width=D(128, "bits", RV, r"Register file gains 32x 128b vector registers"))
    add("rv_lsu", "back", "Load and store unit", "unit", 1, "each of the five cores", ["rv_retire", "rv_stores"], ["load", "store"],
        "The way to all memory and every device of the tile.",
        latency=D(2, "cycles", RV, r"The minimum possible load latency is two cycles", "A load from local memory. From L1 at least 8, from Tensix registers and settings at least 4.") | LEAST,
        rate=D(1, ONE, RV, r"Throughput of sustained loads is one per cycle if the load latency is less than five cycles", "Slower loads: 4 every N - 1 cycles, for a delay of N.") if wh else None,
        size=D(8, "instructions", RV, r"up to eight instructions to sit within the Load/Store Unit", "The oldest load that waits, and the 7 instructions after it.") if wh else None)
    add("rv_stores", "back", "Store queue", "queue", 1, "each of the five cores", ["tx_in"], ["store"],
        "Stores wait here for memory while the core goes on. A push of a Tensix instruction is a store too.",
        size=D(4, "stores", ORDER, r"four-entry store queue"),
        rate=W(0.2, "stores/cycle", RV, "To L1, one store every 5 cycles" + (". Elsewhere one a cycle." if wh else ", or one joined block of 16 bytes. Elsewhere one a cycle.")))
    add("rv_retire", "end", "Retire", "width" if wh else "queue", 1, "each of the five cores", [], ["all"], "Writes results to the registers, in program order.",
        rate=D(1, ONE, RV, r"Every instruction spends exactly one cycle in the Retire Unit") if wh else D(1, ONE, RV, r"the Retire Unit can pop one queue entry per cycle"),
        size=None if wh else D(8, "instructions", RV, r"The Retire Unit contains an eight-entry retire-order queue"))

    # ------------------------------------------------ the front end of each Tensix thread
    if not wh:
        add("tx_autosync", "front", "Auto TTSync", "table", 3, "one Tensix thread", ["tx_in"], ["all"],
            "Can keep a RISC-V core's reads and writes of settings and registers in order with the instructions it pushed.",
            size=D(28, "instructions", PUSH, r"Pushes stall while it is tracking 29 or more instructions", "The most it follows before the next push may still go in."))
    add("tx_in", "front", "First queue", "queue", 3, "one Tensix thread", ["tx_mop"], ["all"], "Where a RISC-V core's pushes arrive. When it is full, the core stops.",
        size=D(16, "instructions", FIRST[chip], r"FIFO; 32x 32b[\s\S]*FIFO; 16x 32b", "Of T1 and T2. The diagram gives T0 a queue of 32.") if wh
        else D(32, "instructions", PUSH, r"the very first FIFO has a capacity of 32 instructions", "After 28 it takes no more, unless four arrive at once."),
        width=W(1, "instructions", PUSH, "A push is one store of 32 bits, and a core stores one a cycle.") if wh else D(4, "instructions", PUSH, r"this allows four Tensix instructions to be queued up per thread per cycle"))
    add("tx_mop", "front", "MOP expander", "table", 3, "one Tensix thread", ["tx_mid"], ["expand"],
        "Turns one instruction into a loop of up to thousands, from a template the program wrote. Others pass through.",
        size=D(9, "words", FIRST[chip], r"counts; 9x 32b"), rate=D(1, ONE, C + "MOPExpander.md", r"at a rate of one instruction per cycle", "Loop control is free."),
        latency=D(1, "cycles", C + "MOPExpander.md", r"there is a one cycle transition penalty", "Lost after a MOP, unless another MOP follows."))
    add("tx_mid", "front", "Second queue", "queue", 3, "one Tensix thread", ["tx_replay"], ["all"], "Between the two expanders. RISC-V B's pushes come in here.",
        size=D(8, "instructions", FIRST[chip], r"FIFO; 8x 32b"))
    add("tx_replay", "front", "Replay expander", "table", 3, "one Tensix thread", ["tx_out"], ["expand"], "Records instructions once and plays them again. Others pass through.",
        size=D(32, "instructions", FIRST[chip], r"Instruction buffer[\s\S]*?32x 32b"), rate=D(1, ONE, C + "REPLAY.md", r"it will emit one instruction per cycle from its `ReplayBuffer`"))
    add("tx_out", "front", "Third queue", "queue", 3, "one Tensix thread", ["tx_gate"], ["all"], "The last instructions before the wait gate.",
        size=D(2, "instructions", FIRST[chip], r"FIFO; 2x 32b"))

    # ------------------------------------------------ the middle: what decides whether one may start
    add("tx_gate", "middle", "Wait gate", "width", 3, "one Tensix thread", UNITS, ["all"],
        "Holds the next instruction until its unit is free, its data is there and what the program asked to wait for has happened. One held instruction holds all behind it.",
        rate=D(1, ONE, C + "README.md", r"at a rate of up to one instruction per thread per cycle"), size=D(1, "waits", FIRST[chip], r"Latched wait", "The STALLWAIT or SEMWAIT in force."))
    add("tx_sem", "middle", "Semaphores", "table", 1, THREADS_RV, [], ["sync"],
        "Counters that threads raise, lower and wait on.", size=D(8, "semaphores", FIRST[chip], r"Semaphores[\s\S]*?8x 4b", "Of 4 bits each, so a count of at most 15."))
    add("tx_mutex", "middle", "Mutexes", "table", 1, THREADS, [], ["sync"], "Locks that one thread at a time can hold.",
        size=D(7, "mutexes", FIRST[chip], r"Mutexes[\s\S]*?7x 2b") if wh else D(4, "mutexes", FIRST[chip], r"Mutexes[\s\S]*?4x 2b"))
    add("tx_banks", "middle", "Ownership of SrcA and SrcB", "table", 1, (2, "kinds of unit", "The unpackers and the matrix unit."), [], ["unpack", "matrix", "move"],
        "Each register has two banks. A unit waits until the bank it needs has been handed to it.", size=D(2, "banks", C + "SrcASrcB.md", r"2 banks of 64 rows of 16 columns of 19-bit data", "Of each register."))
    add("tx_config", "middle", "Settings", "table", 1, ANY, [], ["config"], "Formats, addresses and modes that don't fit in an instruction of 32 bits. Wormhole programs can keep two sets and switch." if wh
        else "Formats, addresses and modes that don't fit in an instruction of 32 bits.",
        size=D(354, "words", FIRST[chip], r"354x 32b") if wh else D(398, "words", FIRST[chip], r"398x 32b"))

    # ------------------------------------------------ the back end
    add("sync", "back", "Sync unit", "unit", 1, THREADS, ["tx_gate"], ["sync"], "Changes semaphores and hands waits to the wait gate.",
        rate=D(1, ONE, SYNC, r"Issue at most one of these per cycle", "For semaphores and waits. Up to 3 for different mutexes."), latency=D(1, "cycles", SYNC, r"SEMPOST</a></code>, <code><a href=\"SEMGET\.md\">SEMGET</a></code></td><td>1 cycle"))
    add("unpack", "back", "Unpackers", "unit", 2, THREADS, ["tx_banks", "fpu"], ["unpack"],
        "Read L1, convert the format and fill SrcA, SrcB or Dst. The two run side by side after a shared start.",
        rate=W(0.5, ONE, UNP, "No other unpack can start during the 2 cycles that work out an address.") | MOST,
        latency=D(2, "cycles", UNP, r"uncompressed data requires exactly two cycles", "To work out the address, more for compressed data. Then the bytes decide.") | LEAST,
        width=D(64, "bytes/cycle", UNP, r"x4 speed:\*\* Up to 64 bytes per cycle from L1", "For one unpacker at its fastest setting. Both together: 80.") | MOST)
    add("fpu", "back", "Matrix unit (FPU)", "unit", 1, THREADS, ["dst"], ["matrix", "move"],
        "One instruction a cycle from any thread. Higher precision runs it 2, 3 or 4 times, called fidelity phases.",
        rate=D(1, ONE, C + "README.md", r"which can only start executing one instruction per cycle, regardless of how many threads", "One for each fidelity phase, so 1, 1/2, 1/3 or 1/4 of the products a cycle."),
        latency=D(5, "cycles", MU, r"\|`MVMUL`, `DOTPV`, `GAPOOL`, `ELWMUL`\|1 \(†\)\|5\|", "Arithmetic. Moves take 2 to 4, bookkeeping 1."),
        width=D(8, "rows of 16", C + "MVMUL.md", r"8x16", "One product: 8 rows of SrcB by a 16 by 16 block of SrcA."))
    add("dst", "back", "Dst", "table", 1, (4, "kinds of unit", "The matrix unit, the vector unit, the packers and unpacker 0."), ["pack", "sfpu"], ["matrix", "move", "vector", "pack", "unpack"],
        "A block can't be read for 5 cycles after the matrix unit writes it, so a loop needs at least six blocks to run at full speed.",
        size=D(1024, "rows", C + "Dst.md", r"1024 rows and 16 columns of 16-bit data"), latency=D(5, "cycles", C + "Dst.md", r"for the next five cycles, the aligned 8x16 block"))
    add("sfpu", "back", "Vector unit (SFPU)", "unit", 1, THREADS, ["sfpu_load", "sfpu_simple", "sfpu_mad", "sfpu_round", "sfpu_store"], ["vector"],
        "32 lanes of 32 bits. One instruction a cycle, or up to five with SFPLOADMACRO, one for each part.",
        rate=D(1, ONE, MACRO, r"`SFPLOADMACRO` is the only mechanism for attaining more than one instruction per cycle", "Up to 5 with SFPLOADMACRO."), width=D(32, "lanes", VU, r"32 lanes of 32 bits"))
    simple = r"\| \[`SFPIADD`\]\(SFPIADD\.md\) \| 1 \| 1 cycle"
    for id_, name, takes, about, lat in (
            ("sfpu_load", "Vector unit, load part", ["vector"], "Dst or a constant into the vector registers.", D(1, "cycles", VU, r"\| \[`SFPLOAD`\]\(SFPLOAD\.md\) \| 1 \| 1 cycle")),
            ("sfpu_simple", "Vector unit, simple part", ["vector"], "Integers, bits, conditions and conversions.", D(1, "cycles", VU, simple, "SFPSWAP takes 2, and only SFPNOP can follow it at once.")),
            ("sfpu_mad", "Vector unit, MAD part", ["vector"], "Multiply and add. " + ("Wormhole doesn't wait for a result that the very next instruction reads: it gets the old value." if wh else "Blackhole waits for most reads of a result by the next instruction, but misses some."),
             D(2, "cycles", VU, r"\| \[`SFPMAD`\]\(SFPMAD\.md\) \| 1 \| 2 cycles")),
            ("sfpu_round", "Vector unit, round part", ["vector"], "Rounding, and moves between lanes.", D(1, "cycles", VU, r"\| \[`SFPSHFT2`\]\(SFPSHFT2\.md\)&nbsp;\(†\) \| 1 \| 1 cycle", "Some modes of SFPSHFT2 take 2.")),
            ("sfpu_store", "Vector unit, store part", ["vector"], "The vector registers into Dst.", D(1, "cycles", VU, r"\| \[`SFPSTORE`\]\(SFPSTORE\.md\) \| 1 \| 1 cycle"))):
        add(id_, "back", name, "unit", 1, THREADS, ["dst"] if id_ == "sfpu_store" else [], takes, about, rate=D(1, ONE, MACRO, r"and then one instruction from each of the above four columns"), latency=lat)
    add("thcon", "back", "Scalar unit (ThCon)", "unit", 1, THREADS, [], ["scalar", "atomic"],
        "Runs one instruction at a time, with no overlap. " + ("Its thread can start nothing else meanwhile." if wh else "Its thread can go on with other units meanwhile."),
        rate=W(1, ONE, SU, "Only those of 1 cycle reach it.") | MOST, latency=D(3, "cycles", SU, r"`SUBGPR`\|3 or 4\|", "Arithmetic takes 3 or 4, SETDMAREG 1, loads and stores at least 3, compare-and-swap at least 15."))
    add("cfg", "back", "Configuration unit", "unit", 1, THREADS_RV, ["tx_config"], ["config"], "Writes and reads settings.",
        rate=D(1, ONE, CU, r"\[`WRCFG`\]\(WRCFG\.md\) \| 2 cycles \| 1 \|", "Shared with the RISC-V cores' own accesses. SETC16 goes at one for each thread."), latency=D(2, "cycles", CU, r"\[`WRCFG`\]\(WRCFG\.md\) \| 2 cycles", "WRCFG. SETC16 and RMWCIB take 1."))
    add("mover", "back", "Mover", "unit", 1, THREADS_RV, [], ["memory"], "Copies or clears L1 in the background.",
        rate=D(93.1, "bits/cycle", MOVER, r"i\.e\. 93\.1 bits copied per cycle", "Copying from L1, as Tenstorrent measured it with nothing else at L1's ports. With other traffic there, 32. Clearing L1: 128, or 42.7."))
    add("misc", "back", "Miscellaneous unit", "unit", 1, THREADS, [], ["address", "nop"], "Moves the address counters of the packers and unpackers.",
        rate=D(3, ONE, MISC, r"can accept one instruction per thread per cycle", "One for each thread."), latency=D(1, "cycles", MISC, r"All Miscellaneous Unit instructions execute in a single cycle"))
    add("pack", "end", "Packers" if wh else "Packer", "unit", 4 if wh else 1, THREADS, [], ["pack"],
        "Take rows of Dst, convert the format and write L1. " + ("Four run side by side." if wh else "One packer reads Dst through four interfaces."),
        rate=D(1, ONE, PCK, r"At most one of these instructions can be started per cycle", "The thread waits until the packer has accepted the work."), latency=U(PCK, "The page draws the packer's stages without their times."),
        size=D(16, "bytes", "Diagrams/Out/PackerPipeline.svg", r"Data Buffer \(128b\)", "The buffer before L1, for each packer." if wh else "The diagram's buffer before L1."),
        width=U(PCK, "The page doesn't say how many bytes a cycle a packer writes."))
    return out


CLASSES = {"riscv": [("int", "Integer"), ("mul", "Multiply"), ("div", "Divide"), ("branch", "Branch"), ("jump", "Jump"), ("load", "Load"), ("store", "Store, and push")],
           "tensix": [("matrix", "Matrix arithmetic", "MVMUL"), ("move", "Move between SrcA, SrcB and Dst", "MOVA2D"), ("vector", "Vector", "SFPMAD"), ("scalar", "Scalar", "ADDDMAREG"),
                      ("atomic", "Atomic", "ATINCGET"), ("config", "Settings", "WRCFG"), ("sync", "Semaphores, waits and mutexes", "SEMPOST"), ("address", "Address counters", "SETADC"),
                      ("unpack", "Unpack", "UNPACR"), ("pack", "Pack", "PACR"), ("memory", "Copy by the mover", "XMOV"), ("expand", "MOP and REPLAY", "REPLAY"), ("nop", "Nothing", "NOP")]}


def work(chip) -> list[dict]:
    """What each class of instruction costs. A class whose members differ is given by the one named in `example`."""
    wh, out = chip == WH, []
    cost = {"mul": (D(2, "cycles", RV, r"occupy the Integer Unit for two cycles"), W(0.5, ONE, RV, "The next can't enter before it has finished.")) if wh
            else (W(2, "cycles", RV, "One in EX1 and one in EX2."), W(1, ONE, RV, "It leaves EX1 after one cycle.")),
            "div": (D(2, "cycles", RV, r"between six and 33 cycles are required" if wh else r"33 cycles", "2 when dividing by 0 or 1, else 6 to 33.") | LEAST, None),
            "load": (D(2, "cycles", RV, r"The minimum possible load latency is two cycles" if wh else r"L0 data cache hit \| 2", "From local memory. From L1 at least 8.") | LEAST, None),
            "int": (D(1, "cycles", RV, r"exactly_ one cycle in the Integer Unit" if wh else r"exactly one cycle in EX1"), W(1, ONE, RV, "One leaves the front end a cycle."))}
    for id_, name in CLASSES["riscv"] + ([] if wh else [("fp", "Floating point"), ("simd", "Vector, on T2")]):
        lat, rate = cost.get(id_, (None, None))
        out.append({"id": id_, "core": "riscv", "name": name, **({"latency": lat} if lat else {}), **({"rate": rate} if rate else {})})
    whole = {x["id"]: x for x in stages(chip)}
    where = {"matrix": "fpu", "vector": "sfpu_mad", "scalar": "thcon", "config": "cfg", "sync": "sync", "address": "misc", "unpack": "unpack", "pack": "pack", "memory": "mover"}
    for id_, name, example in CLASSES["tensix"]:
        part = whole.get(where.get(id_), {})
        got = {k: part[k] for k in ("latency", "rate") if k in part}
        if id_ == "move":
            got = {"latency": D(4, "cycles", MU, r"`MOVA2D`, `MOVDBGA2D`, `MOVB2D`, `MOVB2A`\|1\|4"), "rate": whole["fpu"]["rate"]}
        elif id_ == "atomic":
            got = {"latency": D(3, "cycles", SU, r"\[`ATINCGET`\]\(ATINCGET\.md\)\|Same names\|≥ 3", "To leave the unit. The old value arrives later.") | LEAST}
        out.append({"id": id_, "core": "tensix", "name": name, "example": example, **got})
    return out
