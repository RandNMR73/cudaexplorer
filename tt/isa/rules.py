"""What may follow what, in our words, from the pages named (tenstorrent/tt-isa-documentation at the commit in ttcore.DOCS).

One rule: (instructions, chips, what the hardware does, the rule, the page). What the hardware does is one of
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
    (TWO_CYCLES, WH, "old", "The result takes two cycles. A Vector Unit instruction right behind that reads it gets the old value. Put SFPNOP, or anything unrelated, between them.", "SFPMAD"),
    (TWO_CYCLES + " SFPMUL24", BH, "waits", "The result takes two cycles. An instruction right behind that reads it is held for one cycle.", "SFPMAD"),
    ("SFPAND SFPOR SFPIADD SFPSHFT SFPCONFIG SFPSETEXP SFPSETMAN SFPSETSGN SFPSWAP SFPSHFT2 SFPARECIP", BH, "old",
     "Some of this instruction's reads escape that check. Right behind a two-cycle instruction that writes such a register, it gets the old value. Put SFPNOP between them.", "SFPMAD"),
    ("SFPLOADI SFPLOAD", ALL, "old", "Writing half a register keeps the other half, which is a read. Right behind a two-cycle instruction that writes the same register, the kept half is unpredictable.", "SFPLOADI"),
    ("SFPSWAP", ALL, "waits", "Takes two cycles. Any other Vector Unit instruction right behind is held for one.", "SFPSWAP"),
    ("SFPSWAP", WH, "breaks", "The wait isn't enough before SFPSTOCHRND, or before most modes of SFPSHFT2: both write at once and the registers are damaged. Put SFPNOP between them.", "SFPSWAP"),
    ("SFPSHFT2", WH, "old", "The modes that move values between lanes take two cycles. Don't use the result, or start most one-cycle instructions, right behind them. Put SFPNOP there.", "SFPSHFT2"),
    ("SFPLOADMACRO", ALL, "old", "The hardware doesn't hold back the instructions that this starts. Leave a cycle after a two-cycle one yourself, and don't use a part of the unit that is already booked.", "SFPLOADMACRO"),
    ("SFPCONFIG", ALL, "old", "An SFPLOADMACRO right behind a change to its sequence may use the old one. So may the next instruction after a change to DISABLE_BACKDOOR_LOAD. Put SFPNOP between them.", "SFPCONFIG"),
    ("SFPLUTFP32", BH, "old", "The check that holds the next instruction reads a second copy of Mod1 in the word. If the two copies differ, it can miss the read of LReg[7] or the real destination.", "SFPLUTFP32"),
    # Between the Matrix Unit, the Vector Unit and Dst
    (TO_DST + " SFPLOAD", ALL, "old", "SFPLOAD doesn't wait for the Matrix Unit's writes to Dst. Put three unrelated instructions between them, or STALLWAIT with block B8 and condition C7.", "SFPLOAD"),
    (TO_DST + " SFPLOAD", WH, "old", "Three instructions aren't always enough, because the Matrix Unit may still be behind with earlier work. STALLWAIT always is.", "SFPLOAD"),
    ("SFPSTORE", WH, "breaks", "If it writes in the same cycle as the Matrix Unit writes the same half of Dst, a write is lost.", "SFPSTORE"),
    ("SFPSTORE SFPLOAD UNPACR", ALL, "old", "Nothing makes the Vector Unit wait for an unpack that goes straight to Dst.", "SFPSTORE"),
    (MATRIX, WH, "waits", "A block of Dst that was just written can't be read for five cycles. A Matrix Unit instruction that reads it is held.", "Dst"),
    ("MOVA2D MOVB2D", ALL, "waits", "Dst shouldn't be read for three cycles. Most Matrix Unit instructions are held; PACR and SFPLOAD aren't.", "MOVA2D"),
    ("MOVD2A MOVB2A", WH, "waits", "In the next cycle the Matrix Unit takes only MOVD2A or MOVB2A. Others are held.", "MOVD2A"),
    ("MOVD2A MOVB2A", BH, "waits", "For the next two cycles the Matrix Unit takes only MOVD2A or MOVB2A. Others are held.", "MOVD2A"),
    ("MOVD2B", ALL, "waits", "For the next three cycles the Matrix Unit takes only another MOVD2B. Others are held.", "MOVD2B"),
    ("MOVB2A " + MATRIX, ALL, "breaks", "MOVB2A mustn't start exactly three cycles after a matrix or element-wise instruction. Later writes to Dst can then go to the wrong rows.", "MOVB2A"),
    ("MOVB2A MOVD2A MOVD2B", ALL, "old", "Writes a source bank even while an unpacker owns it. If the unpacker then writes that bank, the two mix.", "MOVD2A"),
    ("SHIFTXB", ALL, "waits", "The Matrix Unit takes nothing in the next cycle.", "SHIFTXB"),
    ("PACR " + MATRIX + " SFPSTORE ZEROACC", ALL, "old", "A packer waits for earlier writes to Dst, but a later write to Dst doesn't wait for the packer. Wait for the packer with STALLWAIT before reusing those rows.", "Dst"),
    ("ZEROACC PACR", WH, "safe", "A PACR after a ZEROACC in the same thread sees the cleared rows.", "Dst"),
    ("ZEROSRC UNPACR", ALL, "old", "ZEROSRC doesn't wait for an unpack that is still writing the bank, so some of its values can land after the clear.", "ZEROSRC"),
    ("SETDVALID UNPACR", ALL, "breaks", "SETDVALID doesn't wait for an unpack that is still writing. The Matrix Unit gets a part-filled bank.", "SETDVALID"),
    # Settings
    ("WRCFG", ALL, "old", "The instruction right behind may use the old setting. Put a NOP between them.", "WRCFG"),
    ("WRCFG UNPACR", WH, "old", "An unpack needs two instructions between it and a change to a THCON setting.", "WRCFG"),
    ("CFGSHIFTMASK", BH, "old", "The instruction right behind may use the old setting, unless it belongs to the Configuration Unit. Put a NOP between them.", "CFGSHIFTMASK"),
    ("WRCFG RMWCIB", WH, "old", "The Matrix Unit reads its formats when an instruction starts, not when it was issued. So a change can reach instructions issued before it. Use STALLWAIT with block B7 and condition C7 first.", "RMWCIB"),
    ("RMWCIB", BH, "safe", "Matrix Unit instructions take most of these settings as they are issued, so a change needs no STALLWAIT.", "RMWCIB"),
    ("SETC16", ALL, "safe", "Changes to the Dst offset and to the address modifiers need no STALLWAIT.", "SETC16"),
    ("SETC16", WH, "old", "A change of configuration bank can reach a Matrix Unit instruction issued before it that is still waiting.", "SETC16"),
    ("RDCFG", WH, "breaks", "If two threads issue it in the same cycle, all but one are dropped and their registers don't change.", "RDCFG"),
    ("RDCFG", BH, "old", "The register may not be written yet for the next instruction. Use STALLWAIT.", "RDCFG"),
    ("STREAMWRCFG", BH, "old", "Later Configuration Unit instructions can overtake it. Use STALLWAIT.", "STREAMWRCFG"),
    ("UNPACR", ALL, "safe", "Takes its settings as it leaves the thread. They can be changed for the next one without waiting.", "UNPACR_Regular"),
    ("UNPACR", BH, "breaks", "Two unpacks on one unpacker, where one writes BFP2 and the other doesn't: the second mustn't start before the first has finished. Values are lost, or the unpacker hangs. Use STALLWAIT with block B3.", "UNPACR_Regular"),
    # Memory and semaphores
    ("LOADIND LOADREG ATINCGET", ALL, "old", "The value comes later and nothing waits for it. Use STALLWAIT with condition C0 before reading the register.", "LOADIND"),
    ("SEMPOST SEMGET SEMINIT", ALL, "old", "These don't wait for earlier work to finish. To signal that it has, put STALLWAIT with block B1 before them.", "SEMWAIT"),
]
