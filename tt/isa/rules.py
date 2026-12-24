"""What may follow what, in our words, from the pages named (tenstorrent/tt-isa-documentation at the commit in ttcore.DOCS).

One rule: (instructions, chips, what the hardware does, the rule, the page, (after, before, what to put between)). * is the
instruction whose page it is on; "" where the docs name nothing to put between. What the hardware does is one of
  waits   it holds the second instruction by itself, so only time is lost
  old     nothing waits, and the second instruction sees an old value or a mixture
  breaks  the result is undefined: lost writes, or a hang
  safe    said because one would expect otherwise
"""
ALL, WH, BH = ("wh", "bh"), ("wh",), ("bh",)
MATRIX = "MVMUL DOTPV ELWADD ELWSUB ELWMUL GAPOOL GMPOOL"
TWO_CYCLES = "SFPMAD SFPADD SFPMUL SFPADDI SFPMULI SFPLUT SFPLUTFP32"
TO_DST = f"{MATRIX} MOVA2D MOVB2D"

RULES = [
    # Vector Unit. tt/hazards.py checks the first three in a listing.
    (TWO_CYCLES, WH, "old", "The result takes two cycles. A Vector Unit instruction right behind that reads it gets the old value. Put SFPNOP, or anything unrelated, between them.", "SFPMAD", ("*", "a Vector Unit instruction that reads the result", "SFPNOP, or anything unrelated")),
    (TWO_CYCLES + " SFPMUL24", BH, "waits", "The result takes two cycles. An instruction right behind that reads it is held for one cycle.", "SFPMAD", ("*", "a Vector Unit instruction that reads the result", "")),
    ("SFPAND SFPOR SFPIADD SFPSHFT SFPCONFIG SFPSETEXP SFPSETMAN SFPSETSGN SFPSWAP SFPSHFT2 SFPARECIP", BH, "old",
     "Some of this instruction's reads escape that check. Right behind a two-cycle instruction that writes such a register, it gets the old value. Put SFPNOP between them.", "SFPMAD", ("a two-cycle Vector Unit instruction", "*, when it reads the result", "SFPNOP")),
    ("SFPLOADI SFPLOAD", ALL, "old", "Writing half a register keeps the other half, which is a read. Right behind a two-cycle instruction that writes the same register, the kept half is unpredictable.", "SFPLOADI", ("a two-cycle Vector Unit instruction", "*, when it writes half of the same register", "SFPNOP, or anything unrelated")),
    ("SFPSWAP", ALL, "waits", "Takes two cycles. Any other Vector Unit instruction right behind is held for one.", "SFPSWAP", ("*", "any other Vector Unit instruction", "")),
    ("SFPSWAP", WH, "breaks", "The wait isn't enough before SFPSTOCHRND, or before most modes of SFPSHFT2: both write at once and the registers are damaged. Put SFPNOP between them.", "SFPSWAP", ("*", "SFPSTOCHRND, or most modes of SFPSHFT2", "SFPNOP")),
    ("SFPSHFT2", WH, "old", "The modes that move values between lanes take two cycles. Don't use the result, or start most one-cycle instructions, right behind them. Put SFPNOP there.", "SFPSHFT2", ("*, when it moves values between lanes", "a Vector Unit instruction that reads the result, or most one-cycle ones", "SFPNOP")),
    ("SFPLOADMACRO", ALL, "old", "The hardware doesn't hold back the instructions that this starts. Leave a cycle after a two-cycle one yourself, and don't use a part of the unit that is already booked.", "SFPLOADMACRO", ("a two-cycle Vector Unit instruction", "an instruction that SFPLOADMACRO starts", "one cycle")),
    ("SFPCONFIG", ALL, "old", "An SFPLOADMACRO right behind a change to its sequence may use the old one. So may the next instruction after a change to DISABLE_BACKDOOR_LOAD. Put SFPNOP between them.", "SFPCONFIG", ("*, when it changes a sequence or DISABLE_BACKDOOR_LOAD", "SFPLOADMACRO, or the next instruction", "SFPNOP")),
    ("SFPLUTFP32", BH, "old", "The check that holds the next instruction reads a second copy of Mod1 in the word. If the two copies differ, it can miss the read of LReg[7] or the real destination.", "SFPLUTFP32", ("*", "a Vector Unit instruction that reads the result", "the same Mod1 in both places")),
    # Between the Matrix Unit, the Vector Unit and Dst
    (TO_DST + " SFPLOAD", ALL, "old", "SFPLOAD doesn't wait for the Matrix Unit's writes to Dst. Put three unrelated instructions between them, or STALLWAIT with block B8 and condition C7.", "SFPLOAD", ("a Matrix Unit write to Dst", "SFPLOAD", "three unrelated instructions, or STALLWAIT with block B8 and condition C7")),
    (TO_DST + " SFPLOAD", WH, "old", "Three instructions aren't always enough, because the Matrix Unit may still be behind with earlier work. STALLWAIT always is.", "SFPLOAD", ("a Matrix Unit write to Dst, with the unit behind", "SFPLOAD", "STALLWAIT with block B8 and condition C7")),
    ("SFPSTORE", WH, "breaks", "If it writes in the same cycle as the Matrix Unit writes the same half of Dst, a write is lost.", "SFPSTORE", ("a Matrix Unit write to Dst", "SFPSTORE to the same half of Dst, in the same cycle", "")),
    ("SFPSTORE SFPLOAD UNPACR", ALL, "old", "Nothing makes the Vector Unit wait for an unpack that goes straight to Dst.", "SFPSTORE", ("an unpack straight to Dst", "SFPLOAD or SFPSTORE", "")),
    (MATRIX, WH, "waits", "A block of Dst that was just written can't be read for five cycles. A Matrix Unit instruction that reads it is held.", "Dst", ("a write to Dst", "a Matrix Unit instruction that reads the same block", "")),
    ("MOVA2D MOVB2D", ALL, "waits", "Dst shouldn't be read for three cycles. Most Matrix Unit instructions are held; PACR and SFPLOAD aren't.", "MOVA2D", ("*", "a Matrix Unit instruction that reads Dst", "")),
    ("MOVD2A MOVB2A", WH, "waits", "In the next cycle the Matrix Unit takes only MOVD2A or MOVB2A. Others are held.", "MOVD2A", ("*", "any Matrix Unit instruction but MOVD2A and MOVB2A", "")),
    ("MOVD2A MOVB2A", BH, "waits", "For the next two cycles the Matrix Unit takes only MOVD2A or MOVB2A. Others are held.", "MOVD2A", ("*", "any Matrix Unit instruction but MOVD2A and MOVB2A", "")),
    ("MOVD2B", ALL, "waits", "For the next three cycles the Matrix Unit takes only another MOVD2B. Others are held.", "MOVD2B", ("*", "any Matrix Unit instruction but MOVD2B", "")),
    ("MOVB2A " + MATRIX, ALL, "breaks", "MOVB2A mustn't start exactly three cycles after a matrix or element-wise instruction. Later writes to Dst can then go to the wrong rows.", "MOVB2A", ("a matrix or element-wise instruction", "MOVB2A, exactly three cycles later", "any other distance")),
    ("MOVB2A MOVD2A MOVD2B", ALL, "old", "Writes a source bank even while an unpacker owns it. If the unpacker then writes that bank, the two mix.", "MOVD2A", ("*", "an unpack to the same bank", "")),
    ("SHIFTXB", ALL, "waits", "The Matrix Unit takes nothing in the next cycle.", "SHIFTXB", ("*", "any Matrix Unit instruction", "")),
    ("PACR " + MATRIX + " SFPSTORE ZEROACC", ALL, "old", "A packer waits for earlier writes to Dst, but a later write to Dst doesn't wait for the packer. Wait for the packer with STALLWAIT before reusing those rows.", "Dst", ("PACR", "a write to the same rows of Dst", "STALLWAIT for the packer")),
    ("ZEROACC PACR", WH, "safe", "A PACR after a ZEROACC in the same thread sees the cleared rows.", "Dst", None),
    ("ZEROSRC UNPACR", ALL, "old", "ZEROSRC doesn't wait for an unpack that is still writing the bank, so some of its values can land after the clear.", "ZEROSRC", ("UNPACR", "ZEROSRC on the same bank", "")),
    ("SETDVALID UNPACR", ALL, "breaks", "SETDVALID doesn't wait for an unpack that is still writing. The Matrix Unit gets a part-filled bank.", "SETDVALID", ("UNPACR", "SETDVALID on the same bank", "")),
    # Settings
    ("WRCFG", ALL, "old", "The instruction right behind may use the old setting. Put a NOP between them.", "WRCFG", ("*", "an instruction that uses the setting", "NOP")),
    ("WRCFG UNPACR", WH, "old", "An unpack needs two instructions between it and a change to a THCON setting.", "WRCFG", ("WRCFG to a THCON setting", "UNPACR", "two instructions")),
    ("CFGSHIFTMASK", BH, "old", "The instruction right behind may use the old setting, unless it belongs to the Configuration Unit. Put a NOP between them.", "CFGSHIFTMASK", ("*", "an instruction of another unit that uses the setting", "NOP")),
    ("WRCFG RMWCIB", WH, "old", "The Matrix Unit reads its formats when an instruction starts, not when it was issued. So a change can reach instructions issued before it. Use STALLWAIT with block B7 and condition C7 first.", "RMWCIB", ("a Matrix Unit instruction", "a change to its formats", "STALLWAIT with block B7 and condition C7")),
    ("RMWCIB", BH, "safe", "Matrix Unit instructions take most of these settings as they are issued, so a change needs no STALLWAIT.", "RMWCIB", None),
    ("SETC16", ALL, "safe", "Changes to the Dst offset and to the address modifiers need no STALLWAIT.", "SETC16", None),
    ("SETC16", WH, "old", "A change of configuration bank can reach a Matrix Unit instruction issued before it that is still waiting.", "SETC16", ("a Matrix Unit instruction", "SETC16 that changes the configuration bank", "")),
    ("RDCFG", WH, "breaks", "If two threads issue it in the same cycle, all but one are dropped and their registers don't change.", "RDCFG", ("RDCFG", "RDCFG from another thread, in the same cycle", "")),
    ("RDCFG", BH, "old", "The register may not be written yet for the next instruction. Use STALLWAIT.", "RDCFG", ("*", "an instruction that reads the register", "STALLWAIT")),
    ("STREAMWRCFG", BH, "old", "Later Configuration Unit instructions can overtake it. Use STALLWAIT.", "STREAMWRCFG", ("*", "another Configuration Unit instruction", "STALLWAIT")),
    ("UNPACR", ALL, "safe", "Takes its settings as it leaves the thread. They can be changed for the next one without waiting.", "UNPACR_Regular", None),
    ("UNPACR", BH, "breaks", "Two unpacks on one unpacker, where one writes BFP2 and the other doesn't: the second mustn't start before the first has finished. Values are lost, or the unpacker hangs. Use STALLWAIT with block B3.", "UNPACR_Regular", ("UNPACR", "UNPACR on the same unpacker, where only one writes BFP2", "STALLWAIT with block B3")),
    # Memory and semaphores
    ("LOADIND LOADREG ATINCGET", ALL, "old", "The value comes later and nothing waits for it. Use STALLWAIT with condition C0 before reading the register.", "LOADIND", ("*", "an instruction that reads the register", "STALLWAIT with condition C0")),
    ("SEMPOST SEMGET SEMINIT", ALL, "old", "These don't wait for earlier work to finish. To signal that it has, put STALLWAIT with block B1 before them.", "SEMWAIT", ("earlier work that the semaphore stands for", "*", "STALLWAIT with block B1")),
]
