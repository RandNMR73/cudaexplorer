"""What each Tensix instruction does, in our words, after reading tenstorrent/tt-isa-documentation at the commit in ttcore.DOCS.

One entry: (what it does, what it reads, what it writes, nearest equivalents). In the lists, "name!" is state the instruction uses
without naming it in its operands. A test compares the lists with the docs' own pseudocode.
Equivalents are {"sass" | "cpu": (instruction, what differs)}. Where nothing is close, there is none.
"""
M = "RWCs! ADDR_MOD! config!"                       # every Matrix Unit instruction that addresses rows
LANES = "LaneFlags! UseLaneFlagsForLaneEnable!"      # lanes that are off keep their old value
FMA = ("FFMA", "One product per thread lane, IEEE single precision and fully fused. This is 32 lanes, partly fused, and flushes denormals.")
IADD = ("IADD3", "Three inputs and a carry there; two here, with the lane flags in place of a predicate.")

WORDS = {
    # Matrix Unit
    "MVMUL": ("Multiplies an 8x16 block of SrcB by a 16x16 block of SrcA and adds the 8x16 product to Dst. One pass uses only some mantissa bits; HiFi2 to HiFi4 run it two to four times.",
              f"SrcA SrcB Dst {M} fidelity phase!", "Dst Dst row flags! RWCs! Src bank owner!",
              {"cpu": ("SME FMOPA, AMX TDPBF16PS", "Also a small matrix product added to a tile register, but at full precision in one pass.")}),
    "DOTPV": ("MVMUL without the option to repeat one row of SrcB. The documentation says to use MVMUL instead.", f"SrcA SrcB Dst {M} fidelity phase!", "Dst Dst row flags! RWCs! Src bank owner!", {}),
    "GAPOOL": ("MVMUL on half as much: a 4x16 block of SrcB in, a 4x16 block of Dst out. Used for sums and averages.", f"SrcA SrcB Dst {M} fidelity phase!", "Dst Dst row flags! RWCs! Src bank owner!", {}),
    "GMPOOL": ("Takes the largest value in each column of a 16x16 block of SrcA, then the larger of that and a row of Dst. It clears the next three rows. Can also keep the index of the largest.",
               f"SrcA SrcB Dst {M}", "Dst RWCs! Src bank owner!", {"cpu": ("NEON FMAXV", "The largest within one vector; this is the largest down each of 16 columns.")}),
    "ELWADD": ("Adds 8x16 blocks of SrcA and SrcB, element by element, into Dst or onto it. SrcB can repeat one row, its first column, or both.",
               f"SrcA SrcB Dst {M}", "Dst Dst row flags! RWCs! Src bank owner!", {"sass": ("FADD", "One element per thread lane, IEEE single."), "cpu": ("NEON FADD", "4 elements rather than 128.")}),
    "ELWSUB": ("Subtracts an 8x16 block of SrcB from one of SrcA, into Dst or onto it, with ELWADD's repeats.",
               f"SrcA SrcB Dst {M}", "Dst Dst row flags! RWCs! Src bank owner!", {"sass": ("FADD", "With the second input negated."), "cpu": ("NEON FSUB", "4 elements rather than 128.")}),
    "ELWMUL": ("Multiplies 8x16 blocks of SrcA and SrcB element by element and always adds to Dst, so Dst must be cleared for a plain product. Precision comes in passes, as for MVMUL.",
               f"SrcA SrcB Dst {M} fidelity phase!", "Dst Dst row flags! RWCs! Src bank owner!", {"sass": ("FFMA", "One element per thread lane, at full precision in one go."), "cpu": ("NEON FMLA", "4 elements, at full precision in one go.")}),
    "MOVA2D": ("Copies one row, or eight, from SrcA to Dst, changing the format when the two differ.", f"SrcA {M} LaneConfig!", "Dst Dst row flags! RWCs!", {}),
    "MOVDBGA2D": ("MOVA2D without the wait until the Matrix Unit owns the SrcA bank. Software has to know the data is there.", f"SrcA {M} LaneConfig!", "Dst Dst row flags! RWCs!", {}),
    "MOVB2D": ("Copies one row or four from SrcB to Dst, or one row to eight, and can repeat the first column across a row.", f"SrcB {M} LaneConfig!", "Dst Dst row flags! RWCs!", {}),
    "MOVB2A": ("Copies one row or four from SrcB to SrcA. It doesn't wait to own the SrcA bank.", f"SrcB {M} LaneConfig!", "SrcA RWCs!", {}),
    "MOVD2A": ("Copies one row or four from Dst to SrcA, so a result can be used as an input. It doesn't wait to own the SrcA bank.", f"Dst Dst row flags! {M} LaneConfig!", "SrcA RWCs!", {}),
    "MOVD2B": ("Copies one row or four from Dst to SrcB. It doesn't wait to own the SrcB bank.", f"Dst Dst row flags! {M} LaneConfig!", "SrcB RWCs!", {}),
    "TRNSPSRCB": ("Transposes the 16x16 block in rows 16 to 31 of SrcB, in place.", "SrcB", "SrcB", {}),
    "SHIFTXA": ("Moves 16 rows of SrcA one column left or right and fills with zero. The documentation doesn't promise this behaviour.", "SrcA config!", "SrcA", {}),
    "SHIFTXB": ("Rotates one row of SrcB left by one column, or shifts it and fills with zero.", f"SrcB {M}", "SrcB RWCs!", {"cpu": ("NEON EXT", "On 16 bytes, by any amount.")}),
    "ZEROACC": ("Marks rows of Dst as empty, from one row to all of them. The rows aren't written: later reads see zero, or the starting value for a maximum.", M, "Dst row flags RWCs!", {}),
    "ZEROSRC": ("Sets SrcA, SrcB or both to zero, in one bank or both. On Wormhole SrcA can be set to minus infinity.", "config! Src bank owner!", "SrcA SrcB", {}),
    "CLEARDVALID": ("Hands the Matrix Unit's SrcA or SrcB bank back to the unpackers, and by default moves on to the other bank.", "Src bank owner!", "Src bank owner", {}),
    "SETRWC": ("Sets the row counters that the Matrix and Vector Units add to every address, and can hand a source bank back at the same time.", "RWCs config!", "RWCs fidelity phase! Src bank owner", {}),
    "INCRWC": ("Adds to the row counters for SrcA, SrcB and Dst.", "RWCs", "RWCs", {}),
    "GATESRCRST": ("Empties a one-entry cache between SrcB and the Matrix Unit. Only needed if the hardware fails to do so itself.", "", "SrcB cache", {}),
    "CLREXPHIST": ("Clears the packers' count of exponents.", "", "exponent histogram", {}),
    # Vector Unit
    "SFPMAD": ("Multiplies two registers and adds a third in every lane, in FP32. The register numbers for VA and VD can come from LReg[7], lane by lane. Blackhole can negate VA and VC.",
               f"LReg LReg[7]! LaneConfig! {LANES}", "LReg", {"sass": FMA, "cpu": ("NEON FMLA, AVX FMADD", "4 to 16 lanes, IEEE and fully fused.")}),
    "SFPADD": ("SFPMAD under another name, for VA = 10, the register that always holds 1.0. So it adds.", f"LReg LReg[7]! LaneConfig! {LANES}", "LReg", {"sass": ("FADD", "IEEE rounding, denormals kept if asked."), "cpu": ("NEON FADD", "4 lanes, IEEE.")}),
    "SFPMUL": ("SFPMAD under another name, for VC = 9, the register that always holds zero. So it multiplies.", f"LReg LReg[7]! LaneConfig! {LANES}", "LReg", {"sass": ("FMUL", "IEEE rounding, denormals kept if asked."), "cpu": ("NEON FMUL", "4 lanes, IEEE.")}),
    "SFPADDI": ("Adds a 16-bit constant in BF16 to a register, in every lane.", f"LReg LaneConfig! {LANES}", "LReg", {"sass": ("FADD with an immediate", "The constant there has 32 bits.")}),
    "SFPMULI": ("Multiplies a register by a 16-bit constant in BF16, in every lane.", f"LReg LaneConfig! {LANES}", "LReg", {"sass": ("FMUL with an immediate", "The constant there has 32 bits.")}),
    "SFPMUL24": ("Multiplies the low 23 bits of two registers and keeps the low or the high 23 bits of the product. Wider integer products are built from it.", f"LReg LReg[7]! LaneConfig! {LANES}", "LReg", {"sass": ("IMAD", "32 bits, with an addition; no building needed."), "cpu": ("NEON MUL", "32 bits.")}),
    "SFPLUT": ("Evaluates a line, a times |x| plus c, with x in LReg[3]. The size of x picks one of three coefficient pairs, 8 bits each. The basis of quick sigmoid and tanh.", f"LReg! LaneConfig! {LANES}", "LReg", {}),
    "SFPLUTFP32": ("SFPLUT with finer coefficients: three pairs of 32 or 16 bits, or six of 16.", f"LReg! LaneConfig! {LANES}", "LReg", {}),
    "SFPARECIP": ("Approximates 1/x or e^x in every lane, as a start for a more exact calculation.", f"LReg {LANES}", "LReg", {"sass": ("MUFU.RCP, MUFU.EX2", "Closer to exact there."), "cpu": ("NEON FRECPE", "Also only a first estimate.")}),
    "SFPABS": ("Takes the absolute value, as FP32 or as a two's complement integer. A NaN keeps its sign.", f"LReg {LANES}", "LReg", {"sass": ("FADD with |x|, IABS", "Usually free there, as part of another instruction."), "cpu": ("NEON FABS, ABS", "4 lanes.")}),
    "SFPMOV": ("Copies a register. Other modes negate it, copy even in lanes that are off, or read the unit's settings or its random numbers.", f"LReg LaneConfig! {LANES} LoadMacroConfig! random state!", "LReg random state!", {"sass": ("MOV", "One value per lane."), "cpu": ("NEON MOV", "4 lanes.")}),
    "SFPLOADI": ("Puts a 16-bit constant in every lane: converted from BF16, FP16 or an integer, or as just the upper or lower half.", f"LReg {LANES}", "LReg", {"sass": ("MOV32I", "All 32 bits at once."), "cpu": ("NEON MOVI, DUP", "")}),
    "SFPLOAD": ("Loads up to 32 values from Dst to a register: the even or odd columns of four rows. Converts between formats on the way.", f"Dst LReg! {M} LaneConfig! {LANES}", "LReg RWCs!", {"cpu": ("NEON LD2", "Also takes every other element, but from memory.")}),
    "SFPSTORE": ("Stores up to 32 values from a register to the even or odd columns of four rows of Dst, converting on the way.", f"LReg {M} LaneConfig! {LANES}", "Dst Dst row flags! RWCs!", {"cpu": ("NEON ST2", "Also writes every other element, but to memory.")}),
    "SFPLOADMACRO": ("An SFPLOAD that also starts up to four prepared instructions over the next cycles, one for each part of the unit. It is how the Vector Unit reaches more than one instruction per cycle.",
                     f"Dst LReg! LoadMacroConfig! {M} LaneConfig! {LANES}", "LReg Dst! Dst row flags! RWCs!", {}),
    "SFPCONFIG": ("Writes the unit's own state: the constant registers 11 to 14, the lane settings, or the instructions that SFPLOADMACRO starts.", f"LReg! LaneConfig! {LANES}", "LReg LaneConfig LoadMacroConfig", {}),
    "SFPNOP": ("Does nothing for one cycle in the Vector Unit. On Wormhole it is what goes after a two-cycle instruction whose result is needed next.", "", "", {"sass": ("NOP, or a stall count", "Every SASS instruction carries its own wait.")}),
    "SFPIADD": ("Adds or subtracts 32-bit integers, or adds a 12-bit constant. Can set the lane flags from the sign.", f"LReg {LANES}", "LReg LaneFlags!", {"sass": IADD, "cpu": ("NEON ADD, SUB", "4 lanes, no flags.")}),
    "SFPAND": ("Bitwise and.", f"LReg {LANES}", "LReg", {"sass": ("LOP3.LUT", "Any function of three inputs."), "cpu": ("NEON AND", "4 lanes.")}),
    "SFPOR": ("Bitwise or.", f"LReg {LANES}", "LReg", {"sass": ("LOP3.LUT", "Any function of three inputs."), "cpu": ("NEON ORR", "4 lanes.")}),
    "SFPXOR": ("Bitwise exclusive or.", f"LReg {LANES}", "LReg", {"sass": ("LOP3.LUT", "Any function of three inputs."), "cpu": ("NEON EOR", "4 lanes.")}),
    "SFPNOT": ("Flips every bit.", f"LReg {LANES}", "LReg", {"sass": ("LOP3.LUT", "Any function of three inputs."), "cpu": ("NEON NOT", "4 lanes.")}),
    "SFPSHFT": ("Shifts each lane left, or right for a negative amount, by a register or a constant. Wormhole has no arithmetic right shift.", f"LReg {LANES}", "LReg", {"sass": ("SHF", "Can shift a pair of registers."), "cpu": ("NEON USHL, SSHL", "Also signed amounts, 4 lanes.")}),
    "SFPSHFT2": ("Shifts within lanes, or moves values between lanes: by one lane along a row, or by one whole register among four.", f"LReg LaneConfig! {LANES}", "LReg", {"cpu": ("NEON EXT, TBL", "TBL allows any order; this has a few fixed ones.")}),
    "SFPTRANSP": ("Transposes 4x4 across four registers, in every column, for registers 0 to 3 and 4 to 7 together.", f"LReg! LaneConfig! {LANES}", "LReg!", {"cpu": ("NEON TRN1, TRN2, ZIP1", "A 4x4 transpose takes several.")}),
    "SFPSWAP": ("Swaps two registers, or sorts them: the smaller value to one and the larger to the other, in a single instruction.", f"LReg LaneConfig! {LANES}", "LReg", {"sass": ("FMNMX", "The smaller or the larger; both takes two."), "cpu": ("NEON FMIN, FMAX", "One of the two each.")}),
    "SFPLZ": ("Counts leading zeros, 32 for zero. Can set the lane flags by whether the value was zero.", f"LReg {LANES}", "LReg LaneFlags!", {"sass": ("FLO", "Finds the position of the leading one."), "cpu": ("NEON CLZ", "4 lanes, no flags.")}),
    "SFPEXEXP": ("Takes the exponent out of an FP32 value as an integer, with or without the bias of 127. Can set the lane flags from its sign.", f"LReg {LANES}", "LReg LaneFlags!", {"cpu": ("AVX-512 VGETEXPPS", "Returns a float.")}),
    "SFPEXMAN": ("Takes the mantissa out of an FP32 value, with or without its hidden leading 1.", f"LReg {LANES}", "LReg", {"cpu": ("AVX-512 VGETMANTPS", "Returns a float.")}),
    "SFPSETEXP": ("Builds a value from one register's sign and mantissa and an exponent from a constant or from the destination.", f"LReg {LANES}", "LReg", {}),
    "SFPSETMAN": ("Builds a value from one register's sign and exponent and a mantissa from a constant or from the destination.", f"LReg {LANES}", "LReg", {}),
    "SFPSETSGN": ("Replaces the sign bit, from a constant or from the destination.", f"LReg {LANES}", "LReg", {"cpu": ("NEON BSL, x86 VPTERNLOG", "With a mask of the sign bit.")}),
    "SFPDIVP2": ("Adds a constant to the exponent, so it multiplies by a power of two, or sets the exponent. It wraps around instead of reaching infinity.", f"LReg {LANES}", "LReg", {"cpu": ("NEON FMUL by a power of two, AVX-512 VSCALEFPS", "Those go to infinity instead of wrapping.")}),
    "SFPCAST": ("Converts between integers and FP32, or between sign-magnitude and two's complement integers.", f"LReg LaneConfig! {LANES} random state!", "LReg random state!", {"sass": ("I2F", ""), "cpu": ("NEON SCVTF", "4 lanes.")}),
    "SFPSTOCHRND": ("Rounds to a narrower format that SFPSTORE then writes. Rounds to nearest, or up or down at random in proportion.", f"LReg LaneConfig! {LANES} random state!", "LReg random state!", {"sass": ("F2F", "Rounds to nearest, never at random."), "cpu": ("BFCVT", "Rounds to nearest, never at random.")}),
    "SFPSETCC": ("Compares each lane with zero and sets its flag. With lane flags on, later instructions leave lanes alone whose flag is clear.", f"LReg {LANES} LaneConfig!", "LaneFlags", {"sass": ("ISETP, FSETP", "Any two values, into one of seven predicates."), "cpu": ("NEON CMEQ, AVX-512 VPCMP", "Any two values.")}),
    "SFPGT": ("Compares two registers and writes the answer to the destination, the lane flags or the flag stack. FP32 values are put in one total order, NaNs included.", f"LReg {LANES} flag stack! LaneConfig!", "LReg LaneFlags! flag stack!", {"sass": ("FSETP.GT", "NaN is never greater there."), "cpu": ("NEON FCMGT", "NaN is never greater there.")}),
    "SFPLE": ("SFPGT's opposite: less than or equal.", f"LReg {LANES} flag stack! LaneConfig!", "LReg LaneFlags! flag stack!", {"sass": ("FSETP.LE", "NaN never compares true there."), "cpu": ("NEON FCMLE", "Against zero only; NaN never compares true.")}),
    "SFPENCC": ("Turns the lane flags on or off, and can set them all.", f"{LANES} LaneConfig!", "UseLaneFlagsForLaneEnable LaneFlags", {"cpu": ("SVE PTRUE", "Also sets every lane active.")}),
    "SFPPUSHC": ("Saves the lane flags on a stack: the start of an if. On Blackhole it can also change the top entry.", f"{LANES} flag stack! LaneConfig!", "flag stack LaneFlags! UseLaneFlagsForLaneEnable!", {}),
    "SFPPOPC": ("Restores the lane flags from the stack: the end of an if. Other modes look at the top without removing it.", f"{LANES} flag stack! LaneConfig!", "flag stack LaneFlags UseLaneFlagsForLaneEnable", {}),
    "SFPCOMPC": ("Flips the lane flags within the enclosing if: an else.", f"{LANES} flag stack! LaneConfig!", "LaneFlags UseLaneFlagsForLaneEnable!", {}),
    # Unpackers and packers
    "UNPACR": ("Has an unpacker read a tile, or part of one, from L1, convert it, and write it to SrcA, SrcB or Dst. Can hand the bank to the Matrix Unit when it finishes. Other modes only move the unpacker to its next context or empty its cache.",
               "L1 ADCs! config! Src bank owner!", "SrcA SrcB Dst ADCs! Src bank owner!", {}),
    "UNPACR_NOP": ("Takes a place in an unpacker's queue. By its mode it clears a source bank, hands the bank over, or does nothing.", "SrcA SrcB config! Src bank owner!", "SrcA SrcB Src bank owner", {}),
    "SETDVALID": ("Hands a source bank from the unpackers to the Matrix Unit at once, without waiting for an unpack that is still writing.", "Src bank owner! config!", "Src bank owner", {}),
    "PACR": ("Has one to four packers read values from Dst, convert them, and write them to L1.", "Dst ADCs! config!", "L1 ADCs!", {}),
    "PACR_SETREG": ("Waits until the packers have passed on what they hold, then writes a 32-bit register. Used to say that data has arrived.", "GPRs! config!", "memory-mapped registers", {}),
    # Address counters
    "SETADC": ("Sets one counter, X, Y, Z or W, that packers and unpackers build addresses from.", "", "ADCs", {}),
    "SETADCXX": ("Sets the first and last X counters, which say how many values the next pack or unpack moves.", "", "ADCs", {}),
    "SETADCXY": ("Sets the X and Y counters of both channels.", "", "ADCs", {}),
    "SETADCZW": ("Sets the Z and W counters of both channels.", "", "ADCs", {}),
    "INCADCXY": ("Adds to the X and Y counters.", "ADCs", "ADCs", {}),
    "INCADCZW": ("Adds to the Z and W counters.", "ADCs", "ADCs", {}),
    "ADDRCRXY": ("Moves the X and Y counters on from their saved values, and saves the result. Used at the end of a row.", "ADCs", "ADCs", {}),
    "ADDRCRZW": ("Moves the Z and W counters on from their saved values, and saves the result.", "ADCs", "ADCs", {}),
    # Scalar Unit
    "SETDMAREG": ("Puts a 16-bit constant in half of a Tensix register, or copies packer results into one.", "packer state!", "GPRs", {"sass": ("MOV32I", ""), "cpu": ("MOVK", "")}),
    "ADDDMAREG": ("Adds two Tensix registers, or a register and a 6-bit constant.", "GPRs", "GPRs", {"sass": ("IADD3", ""), "cpu": ("ADD", "")}),
    "SUBDMAREG": ("Subtracts two Tensix registers, or a 6-bit constant from a register.", "GPRs", "GPRs", {"sass": ("IADD3", ""), "cpu": ("SUB", "")}),
    "MULDMAREG": ("Multiplies the low 16 bits of two Tensix registers, or of one and a 6-bit constant, to 32 bits.", "GPRs", "GPRs", {"sass": ("IMAD", "All 32 bits."), "cpu": ("MUL", "All 32 bits.")}),
    "BITWOPDMAREG": ("And, or, exclusive or, of two Tensix registers or a register and a 6-bit constant.", "GPRs", "GPRs", {"sass": ("LOP3.LUT", ""), "cpu": ("AND, ORR, EOR", "")}),
    "SHIFTDMAREG": ("Shifts a Tensix register left or right by another, or by a constant.", "GPRs", "GPRs", {"sass": ("SHF", ""), "cpu": ("LSL, LSR", "")}),
    "CMPDMAREG": ("Compares two Tensix registers as unsigned numbers and writes 1 or 0.", "GPRs", "GPRs", {"sass": ("ISETP", "Writes a predicate."), "cpu": ("CMP and CSET", "")}),
    "DMANOP": ("Does nothing for one cycle in the Scalar Unit.", "", "", {}),
    "LOADIND": ("Reads 8 to 128 bits from L1 to Tensix registers. The address comes from two of them, and one can be stepped. The value arrives later.", "GPRs L1", "GPRs", {"sass": ("LD", "A scoreboard says when the value has arrived; here a STALLWAIT has to."), "cpu": ("LDR", "The CPU waits by itself when the value is used.")}),
    "STOREIND": ("Writes from Tensix registers to L1, to a memory-mapped register, or to SrcA or SrcB.", "GPRs Src bank owner!", "L1 memory-mapped registers SrcA SrcB GPRs", {"sass": ("ST", ""), "cpu": ("STR", "")}),
    "LOADREG": ("Reads a memory-mapped register to a Tensix register. The value arrives later.", "memory-mapped registers GPRs", "GPRs", {}),
    "STOREREG": ("Writes a Tensix register to a memory-mapped register.", "GPRs", "memory-mapped registers", {}),
    "REG2FLOP": ("Copies Tensix registers to unpacker or packer settings, or to the address counters.", "GPRs", "config ADCs", {}),
    "FLUSHDMA": ("Holds this thread, and any other that needs the Scalar Unit, until the chosen conditions are met. STALLWAIT does the same and holds up less.", "unit status!", "", {}),
    "ATCAS": ("Waits until 4 bits in L1 equal one value, then sets them to another, atomically. A lock in memory.", "GPRs L1", "L1", {"sass": ("ATOM.CAS", "Tries once and returns the old value; this keeps trying."), "cpu": ("CASA, LOCK CMPXCHG", "Tries once.")}),
    "ATINCGET": ("Adds to an integer of 1 to 32 bits in L1, atomically, and returns the old value to a Tensix register.", "GPRs L1", "L1 GPRs", {"sass": ("ATOM.IADD", ""), "cpu": ("LDADD, LOCK XADD", "")}),
    "ATINCGETPTR": ("Advances the read or write position of a queue in L1, atomically, after waiting until it isn't empty or full.", "GPRs L1", "L1 GPRs", {}),
    "ATSWAP": ("Writes up to 128 bits to L1, choosing which 16-bit pieces. Despite its name it returns nothing.", "GPRs", "L1", {"cpu": ("AVX-512 VMOVDQU16 with a mask", "Not atomic.")}),
    # Configuration Unit
    "SETC16": ("Writes 16 bits of the settings that each thread has for itself.", "", "config", {}),
    "WRCFG": ("Copies 32 or 128 bits from Tensix registers to the shared settings.", "GPRs config!", "config", {}),
    "RDCFG": ("Copies 32 bits of the shared settings to a Tensix register.", "config", "GPRs", {}),
    "RMWCIB": ("Changes up to 8 bits of the shared settings and leaves the rest. RMWCIB0 to RMWCIB3 are for the four bytes of a word.", "config", "config", {"cpu": ("BFI", "On a register.")}),
    "CFGSHIFTMASK": ("Rotates and masks a saved setting and combines it with another, without a trip through a register.", "config", "config", {}),
    "STREAMWRCFG": ("Copies 32 bits from a NoC overlay stream to the shared settings.", "NoC overlay config!", "config", {}),
    # Sync Unit
    "SEMINIT": ("Sets the value and the maximum of the chosen semaphores.", "", "semaphores", {}),
    "SEMPOST": ("Adds one to the chosen semaphores.", "semaphores", "semaphores", {}),
    "SEMGET": ("Takes one from the chosen semaphores. It doesn't wait: SEMWAIT comes first.", "semaphores", "semaphores", {}),
    "SEMWAIT": ("Holds the chosen kinds of instruction until the chosen semaphores aren't zero, or aren't at their maximum.", "semaphores", "wait gate", {}),
    "STALLWAIT": ("Holds the chosen kinds of instruction in this thread until the chosen units have finished or a bank is ready. The main way to put units in order.", "unit status! Src bank owner!", "wait gate", {"sass": ("the wait mask of an instruction", "Waits for single results; this waits for whole units.")}),
    "STREAMWAIT": ("Holds the chosen kinds of instruction until a NoC overlay stream reaches a phase or has enough messages.", "NoC overlay config!", "wait gate", {}),
    "ATGETM": ("Takes one of the Tensix mutexes, and waits until it is free.", "mutexes", "mutexes", {}),
    "ATRELM": ("Gives back a Tensix mutex.", "mutexes", "mutexes", {}),
    # Front of each thread, and the rest
    "MOP": ("Turns into a long programmed sequence, a loop of up to tens of thousands of instructions, so the RISC-V core doesn't push each one.", "MOP settings! MOP mask!", "", {}),
    "MOP_CFG": ("Sets the upper half of the mask for the next MOP.", "", "MOP mask", {}),
    "REPLAY": ("Records the next instructions in a 32-entry buffer, or runs what is recorded.", "replay buffer!", "replay buffer!", {}),
    "NOP": ("Does nothing, and delays this thread by a cycle. It isn't the RISC-V nop.", "", "", {"sass": ("NOP", ""), "cpu": ("NOP", "")}),
    "XMOV": ("Copies a block of L1 in the background, 16 bytes at a time: to L1, to settings or to a RISC-V core's instruction memory. It can also fill with zero.", "L1 config!", "L1 config instruction RAM", {}),
    # Left over from older chips
    **{n: ("Left over from older chips: it only adds zero to Dst. The documentation expects its opcode to be reused.", "Dst!", "Dst!", {}) for n in ("MFCONV3S1", "CONV3S1", "CONV3S2", "APOOL3S1", "APOOL3S2")},
    **{n: ("Left over from older chips: roughly GMPOOL with SrcA all zero, and not useful. The documentation expects its opcode to be reused.", "Dst!", "Dst!", {}) for n in ("MPOOL3S1", "MPOOL3S2")},
}
# In ttsim's table and in tt-metal's macros, but the documentation has no page. Nothing is claimed about these but their encoding.
UNDOCUMENTED = {"RAREB", "RSTDMA", "SETASHRMH", "SETASHRMH0", "SETASHRMH1", "SETASHRMV", "SETIBRWC", "SETPKEDGOF", "TBUFCMD", "TRNSPSRCA"}
# The documentation has these for Quasar only, though ttsim's Blackhole table has their opcodes.
QUASAR_ONLY = {"RESOURCEDECL", "MOVDBGB2D"}

# Cycles the docs give in a sentence rather than a table: (cycles, instructions per cycle, page).
TIMING = {"NOP": ("1", None, "NOP"), "ATINCGET": ("≥ 3", "≤ 1/12", "ATINCGET"), "ATSWAP": ("≥ 3", "≤ 1/12", "ATSWAP")}
# The compute API call most people reach it by. The builder keeps one only if tt-metal's headers lead from the call to the instruction.
USUAL = {
    "ELWADD": ("add_init",), "ELWSUB": ("sub_init",), "ELWMUL": ("mul_init",), "MVMUL": ("matmul_init", "matmul_block_init"), "GAPOOL": ("reduce_init", "reduce_tile"), "GMPOOL": ("reduce_init", "reduce_tile"),
    "MOVA2D": ("copy_init",), "MOVB2D": ("unary_bcast_init",), "UNPACR": ("copy_init", "matmul_tiles"), "PACR": ("pack_tile", "compute_kernel_hw_startup"), "SFPMAD": ("exp_tile",), "SFPSWAP": ("binary_max_tile",),
    "SFPLOADMACRO": ("exp_tile", "exp_tile_init"), "ZEROACC": ("tile_regs_acquire", "tile_regs_release"), "SEMPOST": ("tile_regs_commit",), "SEMGET": ("tile_regs_release",), "SEMWAIT": ("tile_regs_acquire", "tile_regs_wait"),
    "SFPCAST": ("typecast_tile",), "SFPSTOCHRND": ("typecast_tile",), "SFPMUL24": ("mul_int_tile", "mul_int_tile_init"), "SFPARECIP": ("recip_tile",), "SFPLOAD": ("typecast_tile",), "SFPSTORE": ("typecast_tile",),
    "TRNSPSRCB": ("transpose_init",),
}
