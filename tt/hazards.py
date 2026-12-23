"""Vector Unit results read one instruction too early, which ttsim runs as if nothing were wrong.

SFPMAD and its relatives take two cycles. ttsim writes their result at once (its source says so, above TENSIX_EXECUTE_SFPMAD). On a
Wormhole chip the next Vector Unit instruction still sees the old value. A Blackhole chip waits, except for the reads its interlock
misses. The rules are the tables under "Instruction scheduling" in SFPMAD.md of tenstorrent/tt-isa-documentation.
"""

LATE = {"SFPMAD", "SFPADD", "SFPMUL", "SFPADDI", "SFPMULI", "SFPLUT", "SFPLUTFP32"}
LATE_BLACKHOLE = LATE | {"SFPMUL24"}
HIGH = {"SFPLOAD", "SFPSTORE", "SFPLOADI", "SFPLUT"}        # these hold VD in bits 23:20, the rest in 7:4


def fields(op, word):
    n = {"mod": word & 15, "vd": word >> 4 & 15, "vc": word >> 8 & 15, "vb": word >> 12 & 15, "va": word >> 16 & 15}
    if op in HIGH:
        n.update(mod=word >> 16 & 15, vd=word >> 20 & 15)
    return n


def writes(op, word):
    """The LRegs a two-cycle instruction writes, late."""
    f = fields(op, word)
    indirect = op != "SFPLUTFP32" and f["mod"] & 8
    return set(range(8)) if indirect else {f["vd"]} & set(range(8))


def reads(op, word):
    """Every LReg a Vector Unit instruction reads."""
    f = fields(op, word)
    mod, vd, vc, vb, va = f["mod"], f["vd"], f["vc"], f["vb"], f["va"]
    if op in ("SFPMAD", "SFPADD", "SFPMUL", "SFPMUL24"):
        return {va, vb, vc} | ({7} if mod & 12 else set())
    if op in ("SFPADDI", "SFPMULI"):
        return {vd} | ({7} if mod & 8 else set())
    if op == "SFPSTORE":
        return {vd}
    if op == "SFPLOAD":
        return {vd} if mod in (14, 15) else set()
    if op == "SFPLOADI":
        return {vd} if mod in (8, 10) else set()
    if op == "SFPLUT":
        return {0, 1, 2, 3}
    if op == "SFPLUTFP32":
        return set(range(7))
    if op in ("SFPIADD", "SFPSETEXP", "SFPSETMAN", "SFPSETSGN"):
        return {vc} if mod & 1 else {vc, vd}
    if op == "SFPSHFT":
        return {vc if mod & 4 else vd} if mod & 1 else {vc, vd}
    if op in ("SFPAND", "SFPOR"):
        return {vc, vb if mod & 1 else vd}
    if op in ("SFPXOR", "SFPSWAP", "SFPLE", "SFPGT"):
        return {vc, vd}
    if op == "SFPCONFIG":
        return set() if mod & 1 else {0}
    if op == "SFPTRANSP":
        return set(range(8))
    if op == "SFPSHFT2":
        return {0: {1, 2, 3}, 1: {0, 1, 2, 3}, 2: {1, 2, 3, vc}, 3: {vc}, 4: {vc}, 5: {vb, vc}, 6: {vb}}.get(mod, {vb, vc})
    if op == "SFP_STOCH_RND":
        return {vc} if mod & 8 or mod & 7 not in (4, 5) else {vc, vb}
    if op == "SFPARECIP":
        return {vc, vb} if mod == 1 else {vc}
    if op in ("SFPMOV", "SFPABS", "SFPNOT", "SFPLZ", "SFPEXEXP", "SFPEXMAN", "SFPCAST", "SFPSETCC", "SFPDIVP2"):
        return {vc}
    return set()                                            # SFPNOP, SFPENCC, SFPPUSHC, SFPPOPC, SFPCOMPC


def missed(op, word):
    """The reads Blackhole's automatic stalling doesn't see."""
    f = fields(op, word)
    mod, vd, vc, vb = f["mod"], f["vd"], f["vc"], f["vb"]
    if op in ("SFPAND", "SFPOR"):
        return {vb} if mod & 1 else set()
    if op == "SFPARECIP":
        return {vb} if mod == 1 else set()
    if op in ("SFPIADD", "SFPSETEXP", "SFPSETMAN", "SFPSETSGN"):
        return set() if mod & 1 else {vd}
    if op == "SFPSHFT":
        return set() if mod & 5 == 5 else {vd}
    if op == "SFPCONFIG":
        return set() if mod & 1 else {0}
    if op == "SFPSWAP":
        return {vc, vd} if mod else set()
    if op == "SFPSHFT2":
        return {2: {vc}, 3: {vc}, 4: {vc}, 5: {vb}, 6: {vb}}.get(mod, set())
    if op == "SFPLOADI":
        return {vd} if mod in (8, 10) else set()
    if op == "SFPLOAD":
        return {vd} if mod in (14, 15) else set()
    return set()


def early(chip, first, second):
    """The LRegs the second Vector Unit instruction reads too early. Each is (name, instruction word)."""
    if first[0] not in (LATE if chip == "wh" else LATE_BLACKHOLE):
        return []
    return sorted(writes(*first) & (reads if chip == "wh" else missed)(*second))
