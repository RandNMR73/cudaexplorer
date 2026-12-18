"""ktime exit block — the store tiers (256 / 128 / 64 / 32 bits), sites,
guards."""
import dataclasses
import re

import pytest

from lineinfo_split.inline_sass.matcher import FunctionRows
from lineinfo_split.ktime import epilogue as epi, plan as plan_mod
from lineinfo_split.ktime.driver import exitkit
from lineinfo_split.ktime.model import (
    Home, KtimeError, KtimePlan, PlannedPoint, Point, META_WORDS,
    STORAGE_STORE, SmemRingPlan, WarpFilter)


def _plan(slots, param=0x398):
    return KtimePlan(arch="sm_100a", kernel="k", function="k", points=[],
                     shards=1, warp_slots=4, words_per_warp=META_WORDS + slots,
                     param_slot=param)


def _pt(pid, reg, slot):
    return PlannedPoint(point=Point(pid=pid, kind="region", row=1, pc="0x10"),
                        home=Home(storage="UR" if reg.startswith("UR") else "R",
                                  regs=(reg,), slots=(slot,)))


KIT = epi.EpilogueKit(r_tmp=8, ur_base=2, ur_t=6, ur_one=7, up=3, sb=5,
                      ur_exit=9, ur_clk=11, r_banks=((16,), (20,)),
                      store_bits=128, r_addr=10, p=2, r_rank=24, r_aux=25)
KIT256 = dataclasses.replace(KIT, r_banks=((16, 20), (24, 28)), store_bits=256,
                             desc_bank=0x358)
WAIT = {"stall": 1, "yield": 0, "wr_barrier": 7, "rd_barrier": 7,
        "wait_mask": 1 << 5}


_FMA_MOVE = re.compile(r"^IMAD\.MOV\.U32 (R\d+), RZ, RZ, (.+)$")
_FMA_UR_MOVE = re.compile(r"^IMAD\.U32 (R\d+), RZ, RZ, (UR\d+)$")


def _mov(text):
    """A gather move in its MOV spelling: the tests below check WHAT is
    gathered where; the pipe alternation has its own test."""
    m = _FMA_MOVE.match(text) or _FMA_UR_MOVE.match(text)
    return f"MOV {m.group(1)}, {m.group(2)}" if m else text


def _texts(rows):
    return [_mov(r["sass"]) for r in rows]


def _raw(rows):
    return [r["sass"] for r in rows]


def _one_warp_exit(kit, plan, points, **options):
    """Build the single-warp launch used by the store-tier tests."""
    return epi.build_exit_block(kit, plan, points, (1, 1, 1), (32, 1, 1),
                                **options)


def test_word_imm_has_bit5_set_for_every_word():
    for w in range(0, 64):
        assert epi.word_imm(w) & 0x20, w
        assert -0x20 <= epi.word_imm(w) <= 0x1c


def test_exit_block_rows(monkeypatch):
    # two homed stamps at words 4, 5; the exit words start at word 6; the
    # slot is 8 words (two 16-byte stores from the two quads)
    pts = [_pt(0, "R5", 0), _pt(1, "UR12", 1)]
    rows = epi.build_exit_block(KIT, _plan(4), pts, (2, 1, 1), (64, 1, 1),
                                exit_word0=META_WORDS + 2, n_exits=2)
    t = _texts(rows)
    assert not any(x.startswith("NANOSLEEP") for x in t)
    # the exit stamp first, pinned so nothing reads it early (its UR
    # courier follows at the feed floor: this kit has no exit-clock R);
    # everything else is SCHED (the scheduler of record sets the store
    # barriers and the MOV -> STG spacing)
    assert t[0] == "CS2R.32 R8, SR_CLOCKLO" and t[1] == "R2UR UR11, R8"
    assert rows[0]["control"]["stall"] == epi.EXIT_STAMP_STALL
    assert all(r["control"] is None for r in rows[1:])
    # THE CRITICAL PATH (2026-09-26): every variable-latency read issues
    # first — the thread index, the block index (a 1-D block: its read
    # waits for nothing), the buffer parameter — and only then the lane
    # election and the math that waits on them
    assert t[2:6] == ["S2R R8, SR_TID.X", "S2UR UR7, SR_CTAID.X",
                      "LDCU.64 UR2, c[0x0][0x398]", "ELECT P2, URZ, PT"]
    # one ACTIVE lane is elected to store: lane 0 may have left at a
    # partial early exit
    assert t.index("ELECT P2, URZ, PT") < t.index("R2UR UR6, R8")
    # stride = 8 words * 4; the slot base carries NO lead (header 32)
    assert "UIMAD.WIDE.U32 UR2, UR6, 0x20, UR2" in t
    assert "UIMAD.WIDE.U32 UR2, UR7, 0x20, UR2" in t
    assert not any(x.startswith("LDCU.64 UR2, c[0x0][0x358]") for x in t)
    assert "MOV R10, UR2" in t and "MOV R11, UR3" in t
    # the site wrote the exit ID (1-based; 0 stays the unfired
    # sentinel) into UR9: meta word 1 is a plain move of it, no UIADD3
    assert not any(x.startswith("UIADD3") for x in t)
    # THE META WORDS: quad A is free at the block's start, so the first
    # group is gathered during the slot math — the smid read and the
    # exit id and flags moves right behind the reads, the warp index
    # once the slot math made it
    g0 = ["S2R R16, SR_VIRTUALSMID", "MOV R17, UR9", "MOV R18, 0x1"]
    i0 = t.index(g0[0])
    assert t[i0:i0 + 3] == g0 and i0 == t.index("ELECT P2, URZ, PT") + 1
    assert t.index("MOV R19, UR6") < t.index("MOV R10, UR2") + 3
    # group 0 from quad A; then THE FRAGMENT GATHER (round 7): a lone R
    # home fills no window, so the block gathers it like the UR home
    # beside it, one MOV each, and both go out as ONE 64-bit store from
    # quad B (in place it took a store of its own); the two exit words
    # are zero and the buffer is zero-seeded, so nothing is stored there
    i_g = t.index("@P2 STG.E.128 [R10.64], R16")
    assert t[i_g + 1:i_g + 4] == ["MOV R20, R5", "MOV R21, UR12",
                                  "@P2 STG.E.64 [R10.64+0x10], R20"]
    assert not any(x.endswith(", RZ") for x in t)
    # six gathers: the meta words, the R home and the UR home
    assert sum(1 for r in rows if r.get("gather")) == 6
    # a kit with no exit-clock R keeps the fired exit's stamp LAST, from
    # its UR courier; the address pair is consumed in place, the id
    # rides the store immediate (word 6 - 1 + id)
    assert t[-4:] == ["MOV R8, UR9", "IMAD.WIDE.U32 R10, R8, 0x4, R10",
                      "MOV R8, UR11", "@P2 STG.E [R10.64+0x14], R8"]
    # TERMINAL: no branch, no EXIT of its own (D5); every SCHED row
    # carries the yield policy's attr, the pinned stamp none
    assert not any(x.startswith(("BRA", "EXIT")) or "`(" in x for x in t)
    assert all(r.get("attrs") == "YIELD1" for r in rows if r["control"] is None)
    assert "attrs" not in rows[0]
    assert not any(x.startswith(epi.USTGR) for x in t)
    assert not any(x.startswith("@P0") or x.startswith("@UP") for x in t)
    # the assembler takes [R10.64+0x10]; nvdisasm prints the implicit
    # URZ, and the identity gate compares the redump against THAT
    led = [r.get("ledger", r["sass"]) for r in rows]
    assert "@P2 STG.E.128 [R10.64+URZ], R16" in led
    assert "@P2 STG.E.64 [R10.64+URZ+0x10], R20" in led
    assert "@P2 STG.E [R10.64+URZ+0x14], R8" in led
    assert not any("+URZ" in x for x in t)
    # POSITIVE CONTROL: the shape before (GATHER_FRAGMENTS off) stores
    # the R home in place from its own register, first, with no MOV
    monkeypatch.setattr(epi, "GATHER_FRAGMENTS", False)
    t = _texts(epi.build_exit_block(KIT, _plan(4), pts, (2, 1, 1),
                                    (64, 1, 1), exit_word0=META_WORDS + 2,
                                    n_exits=2))
    i_ip = t.index("@P2 STG.E [R10.64+0x10], R5")
    assert t[i_ip + 1] == "@P2 STG.E.128 [R10.64], R16"
    assert "MOV R20, R5" not in t


def test_a_register_rich_block_forms_its_slot_in_r_and_stores_the_exit_early():
    """THE CRITICAL PATH and THE EXIT STAMP'S STORE (2026-09-26): with
    slot 0 folded into the store immediates, an exit-clock register,
    an exit address pair and a timer register of its own, the warp
    index is formed in R (``LEA.HI`` onto the uniform ``cta x
    warps_per_block``) and the address by one ``IMAD.WIDE.U32`` from the
    parameter loaded straight into the R pair — no R2UR, no MOV pair —
    and the fired exit's stamp goes out with the block's start pair,
    before the gathers."""
    kit = dataclasses.replace(KIT, address_bias=epi.FILE_HEADER,
                              r_exit_clock=12, r_exit_addr=26, r_timer=13)
    pts = [_pt(0, "R5", 0), _pt(1, "UR12", 1)]
    words = dict(block_start_word=META_WORDS + 4, block_end_word=META_WORDS + 5,
                 timer_start_word=META_WORDS + 6, timer_end_word=META_WORDS + 7)
    plan = _plan(12)
    rows = epi.build_exit_block(kit, plan, pts, (2, 1, 1), (64, 1, 1),
                                exit_word0=META_WORDS + 2, n_exits=2,
                                skip_words=[META_WORDS + w for w in range(4, 8)],
                                **words)
    t = _texts(rows)
    assert t[0] == "CS2R.32 R12, SR_CLOCKLO"
    assert rows[0]["control"]["stall"] == 1          # no courier reads it
    assert not any(x.startswith("R2UR") for x in t)
    # the block index is a vector read into a spare R (the exit pair's
    # high word, free until the exit address): no S2UR <-> LDC spacing
    assert t[1:5] == ["S2R R8, SR_TID.X", "S2R R27, SR_CTAID.X",
                      "LDC.64 R10, c[0x0][0x398]", "ELECT P2, URZ, PT"]
    # 2 warps per CTA; the warp index forms straight in meta word 3 (R19), no copy
    i = t.index("IMAD R19, R27, 0x2, R8")
    assert t[i - 1] == "SHF.R.U32.HI R8, RZ, 0x5, R8"
    assert t[i + 1] == "IMAD.WIDE.U32 R10, R19, 0x40, R10"
    assert "MOV R19, R8" not in t
    assert not any(x.startswith(("MOV R10, UR", "MOV R11, UR")) for x in t)
    # the exit id moves once, into meta word 1 (R17) in the reads' shadow; the
    # stamp's address reads it there after the slot's, the stamp's store goes
    # with the block's start pair
    assert t.index("MOV R17, UR9") < i
    assert "MOV R26, UR9" not in t
    j = t.index("IMAD.WIDE.U32 R26, R17, 0x4, R10")
    assert j > i                              # after R27's last read
    k = t.index("@P2 STG.E [R26.64+0x34], R12")          # 0x20 + 4 * (6 - 1)
    stores = [n for n, x in enumerate(t) if "STG" in x]
    assert j < stores[0] and k == stores[2]
    # the start pair: clock into the scratch, the timer directly via CS2R.32;
    # the end pair reuses them, no S2UR/MOV and no wait on the exit store
    assert t[stores[0]] == "@P2 STG.E [R10.64+0x40], R8"
    assert t.count(f"CS2R.32 R13, {epi.GLOBALTIMER_SR}") == 2
    assert "MOV R13, UR7" not in t
    assert t[-2:] == ["@P2 STG.E [R10.64+0x44], R8",
                      "@P2 STG.E [R10.64+0x4c], R13"]
    # the gathers never write the exit words (the stamp is already out)
    assert not any("+0x38]" in x or "+0x3c]" in x for x in t[k + 1:])


def test_a_held_record_is_stored_through_as_it_is():
    """D17 THE HELD RECORD: a direct capture holds the warp's record address to every EXIT,
    so the block reads no parameter and forms no address. An R pair is used as it is; a UR
    pair, which includes slot 0, is moved into the block's pair, and the store immediates
    drop slot 0's offset. Every other row stays as it was."""
    kit = dataclasses.replace(KIT, address_bias=epi.FILE_HEADER,
                              r_exit_clock=12, r_exit_addr=26, r_timer=13)
    pts = [_pt(0, "R5", 0), _pt(1, "UR12", 1)]
    kw = dict(exit_word0=META_WORDS + 2, n_exits=2,
              skip_words=[META_WORDS + w for w in range(4, 8)],
              block_start_word=META_WORDS + 4, block_end_word=META_WORDS + 5,
              timer_start_word=META_WORDS + 6, timer_end_word=META_WORDS + 7)

    def texts(k):
        return _texts(epi.build_exit_block(k, _plan(12), pts, (2, 1, 1), (64, 1, 1), **kw))
    formed = texts(kit)
    ldc, wide = "LDC.64 R10, c[0x0][0x398]", "IMAD.WIDE.U32 R10, R19, 0x40, R10"
    assert ldc in formed and wide in formed
    assert texts(dataclasses.replace(kit, record_held=True)) == [
        x for x in formed if x not in (ldc, wide)]
    # 0x20 less on every store through the record (the exit stamp's address reads it too)
    lower = {"@P2 STG.E [R10.64+0x40], R8": "@P2 STG.E [R10.64+0x20], R8",
             "@P2 STG.E [R26.64+0x34], R12": "@P2 STG.E [R26.64+0x14], R12"}
    ur = texts(dataclasses.replace(kit, record_held=True, record_ur=40, address_bias=0))
    assert ur[ur.index("MOV R10, UR40") + 1] == "MOV R11, UR41"
    assert ldc not in ur and wide not in ur
    assert all(x in formed and lower[x] in ur for x in lower)
    # a 3-D block with no spare register for its thread index takes the uniform slot math,
    # which still loads no parameter and forms no address; a UR record goes to the pair the
    # stores read, the uniform base when the kit has no R pair
    def uniform(k):
        return _texts(epi.block_slot_rows(k, _plan(12), (2, 1, 1), (32, 2, 2)))
    assert "LDCU.64 UR2, c[0x0][0x398]" in uniform(kit)
    ur = dict(record_ur=40, address_bias=0)
    for k, moves in ((dict(), []),
                     (ur, ["MOV R10, UR40", "MOV R11, UR41"]),
                     (dict(ur, r_addr=None), ["UMOV UR2, UR40", "UMOV UR3, UR41"])):
        u = uniform(dataclasses.replace(kit, record_held=True, **k))
        assert not any("c[0x0][0x398]" in x or "UIMAD.WIDE" in x for x in u), u
        assert any("SR_TID.Y" in x for x in u) and u[len(u) - len(moves):] == moves


def test_quads_alternate_and_words_come_out_in_order():
    pts = [_pt(i, f"UR{20 + i}", i) for i in range(14)]  # words 4..17
    rows = _one_warp_exit(KIT, _plan(20), pts, exit_word0=META_WORDS + 14, n_exits=1)
    t = _texts(rows)
    stores = [x for x in t if x.startswith("@P2 STG.E.128")]
    # 24 words: four full groups; group 4 (words 16..19) carries two
    # homes, an exit word and a pad word, so it goes out word by word;
    # group 5 is all padding: nothing is stored (the buffer is zero)
    assert len(stores) == 4
    assert stores[0] == "@P2 STG.E.128 [R10.64], R16"
    assert stores[1] == "@P2 STG.E.128 [R10.64+0x10], R20"
    assert stores[2] == "@P2 STG.E.128 [R10.64+0x20], R16"
    assert stores[-1] == "@P2 STG.E.128 [R10.64+0x30], R20"
    # two banks rotate: gather g into bank g mod 2 and store it at once,
    # so a bank is written again a whole group later
    order = [x[:3] if x.startswith("MOV") or x.startswith("S2R") else x
             for x in t[t.index("S2R R16, SR_VIRTUALSMID"):]]
    seq = [x for x in order if x.startswith("@P2 STG.E.128")]
    assert seq == stores
    # the meta group was gathered during the slot math (its last word,
    # the warp index, right before the first store); every later group
    # is four moves and its store
    i0 = t.index("MOV R19, UR6")
    assert t[i0 + 1] == stores[0] and t[i0 + 6] == stores[1]
    assert t.index("S2R R16, SR_VIRTUALSMID") < t.index("MOV R10, UR2")
    # word 4 (the first home) is in group 1 -> quad B; word 17 (the last
    # home) is in group 4 -> quad A, register 1 of the quad
    moves = [x for x in t if re.match(r"MOV R\d+, UR(2\d|3\d)$", x)]
    assert moves[0] == "MOV R20, UR20" and moves[-1] == "MOV R17, UR33"
    # group 4: its two homes are gathered and go out one by one, after
    # group 3's store; the exit word (18) and the pad words (19..23)
    # are never written and never gathered
    i = t.index("MOV R17, UR33")
    assert t[i + 1] == "@P2 STG.E.64 [R10.64+0x40], R16"
    assert t[i - 2] == stores[-1]
    assert not any(x.endswith(", RZ") for x in t)
    assert not any("+0x48]" in x or "+0x50]" in x for x in t[:-2])


def test_256_bit_stores_take_two_quads_and_the_descriptor():
    # 16 words = two 256-bit stores; the base pair becomes the memory
    # descriptor once the address is in R; the ledger text is the
    # assembler text (nvdisasm prints the desc form as is)
    pts = [_pt(i, f"UR{20 + i}", i) for i in range(6)]      # words 4..9
    rows = _one_warp_exit(KIT256, _plan(12), pts, exit_word0=META_WORDS + 6, n_exits=2)
    t = _texts(rows)
    assert KIT256.store_bits == 256 and KIT256.wide
    i_mov = t.index("MOV R11, UR3")
    i_desc = t.index("LDCU.64 UR2, c[0x0][0x358]")
    stores = [x for x in t if "STG.E.ENL2.256" in x]
    assert i_mov < i_desc < t.index(stores[0])
    # group 0 (four meta words, four homes) is one 256-bit store; group
    # 1 carries two homes, two exit words and four pad words: the two
    # homes go out one by one, the zeros are not written
    assert stores == ["@P2 STG.E.ENL2.256 desc[UR2][R10.64], R16, R20"]
    assert [x for x in t if x.startswith("@P2 STG.E.64")] == [
        "@P2 STG.E.64 [R10.64+0x20], R24"]
    assert all(r.get("ledger") is None for r in rows if "ENL2" in r["sass"])
    # group 0 goes out right after its gather, before group 1's two MOVs
    assert t[t.index("MOV R25, UR25") - 2] == stores[0]
    # a bank's two quads need not be consecutive: the store names BOTH
    # (B200 2026-09-09: "R24, R28" for the bank (24, 8) read R28..R31,
    # above the declared count, and faulted)
    kit_split = dataclasses.replace(KIT256, r_banks=((24, 8), (12, 16)))
    pts8 = [_pt(i, f"UR{20 + i}", i) for i in range(12)]    # words 4..15
    t3 = _texts(_one_warp_exit(kit_split, _plan(12), pts8, exit_word0=META_WORDS + 12,
                               n_exits=1))
    assert [x for x in t3 if "ENL2" in x] == [
        "@P2 STG.E.ENL2.256 desc[UR2][R10.64], R24, R8",
        "@P2 STG.E.ENL2.256 desc[UR2][R10.64+0x20], R12, R16"]
    assert "MOV R8, UR20" in t3 and "MOV R11, UR23" in t3
    assert "MOV R27, UR6" in t3                    # word 3 -> quad 24 + 3
    # group 0 -> R16..R23 (its meta quad gathered during the slot math)
    # and its 256-bit store at once, then group 1's two homes -> R24,
    # R25 and their pair store
    i0 = t.index("MOV R20, UR20")
    assert t.index("S2R R16, SR_VIRTUALSMID") < t.index("MOV R10, UR2")
    assert t[i0:i0 + 4] == ["MOV R20, UR20", "MOV R21, UR21",
                            "MOV R22, UR22", "MOV R23, UR23"]
    assert t[i0 + 4] == stores[0]
    assert t[i0 + 5:i0 + 7] == ["MOV R24, UR24", "MOV R25, UR25"]
    assert t[i0 + 7] == "@P2 STG.E.64 [R10.64+0x20], R24"
    assert not any(x.endswith(", RZ") for x in t)
    assert not any("STG.E.128" in x for x in t)
    # the exit id rides the stamp store's immediate (word 10 - 1 + id)
    assert t[-2:] == ["MOV R8, UR11", "@P2 STG.E [R10.64+0x24], R8"]


def test_ring_words_are_skipped_and_their_group_goes_word_by_word():
    # a D8 ring occupies words 6..9 (slots 2..5): written during the
    # run, so the block must not zero them. Group 1
    # (words 4..7) and group 2 (words 8..11) hold ring words: their
    # other words go out one by one; groups 0 and 3 stay wide stores
    pts = [_pt(0, "UR20", 0), _pt(1, "UR21", 1), _pt(2, "UR22", 6)]
    ring = [META_WORDS + w for w in range(2, 6)]
    rows = _one_warp_exit(KIT, _plan(12), pts, exit_word0=META_WORDS + 7, n_exits=1,
                          skip_words=ring)
    t = _texts(rows)
    stores = [x for x in t if x.startswith("@P2 STG")]
    assert stores[0] == "@P2 STG.E.128 [R10.64], R16"
    # group 1: words 4, 5 (homes) stored singly; 6, 7 (ring) untouched
    assert "@P2 STG.E.64 [R10.64+0x10], R20" in t
    assert not any("+0x14]" in x for x in stores)
    assert not any("+0x18]" in x or "+0x1c]" in x for x in stores)
    # group 2: 8, 9 ring; 10 (home) singly; 11 (exit word) is zero and
    # not written; group 3 (words 12..15) is all zero: no store at all
    assert "@P2 STG.E [R10.64+0x28], R18" in t
    assert not any(x.endswith(", RZ") for x in t)
    assert not any("+0x20]" in x or "+0x24]" in x or "+0x2c]" in x
                   or "+0x30]" in x for x in stores[:-1])
    assert not any("STG.E.128 [R10.64+0x10]" in x for x in stores)
    # no MOV feeds a ring word's register: group 0 goes out right after
    # its own gather, before group 1's two words
    assert t[t.index("MOV R21, UR21") - 2] == stores[0]
    # the 256-bit form does the same around the ring
    t2 = _texts(_one_warp_exit(KIT256, _plan(12), pts, exit_word0=META_WORDS + 7,
                               n_exits=1, skip_words=ring))
    assert not any("ENL2" in x for x in t2)         # both groups hold ring words
    assert "@P2 STG.E.64 [R10.64+0x10], R20" in t2
    assert "@P2 STG.E [R10.64+0x28], R26" in t2     # word 10 -> quad 24 + 2


def test_one_bank_stores_each_group_right_after_it():
    # a register-tight kernel (k_ldg: regcount 12) has ONE quad free at
    # its exits: gather, store, gather, store
    kit = dataclasses.replace(KIT, r_banks=((4,),), r_addr=2)
    pts = [_pt(i, f"UR{20 + i}", i) for i in range(12)]     # words 4..15
    rows = _one_warp_exit(kit, _plan(12), pts, exit_word0=META_WORDS + 12, n_exits=1)
    t = _texts(rows)
    assert kit.store_bits == 128
    stores = [i for i, x in enumerate(t) if x.startswith("@P2 STG.E.128")]
    assert len(stores) == 4
    assert [t[i] for i in stores] == [
        f"@P2 STG.E.128 [R2.64{'+' + hex(16 * g) if g else ''}], R4"
        for g in range(4)]
    # the meta group was gathered during the slot math (its last move
    # right before its store); every later group right before its own
    assert t[stores[0] - 1] == "MOV R7, UR6"
    assert all(t[i - 4].startswith("MOV R4,") for i in stores[1:])
    # a 4-quad kit without the descriptor rotates four 128-bit banks
    kit4 = dataclasses.replace(KIT, r_banks=((16,), (20,), (24,), (28,)))
    assert kit4.store_bits == 128
    pts = [_pt(i, f"UR{20 + i}", i) for i in range(20)]     # words 4..23
    t4 = _texts(_one_warp_exit(kit4, _plan(20), pts, exit_word0=META_WORDS + 20,
                               n_exits=1))
    s4 = [x for x in t4 if x.startswith("@P2 STG.E.128")]
    assert [x.split(", ")[-1] for x in s4] == ["R16", "R20", "R24", "R28",
                                               "R16", "R20"]


def test_an_exit_point_owns_no_register_and_no_word_of_its_own():
    # the block writes the exit word as zero with its group and stores
    # the fired exit's stamp on top, last; an exit point rides in
    # shard_points with an empty home
    ex = PlannedPoint(point=Point(pid=3, kind="exit", row=9, pc="0x90"),
                      home=Home(storage="block", regs=(), slots=(2,)))
    rows = _one_warp_exit(KIT, _plan(4), [_pt(0, "UR12", 0), ex],
                          exit_word0=META_WORDS + 2, n_exits=1, settle_ns=300_000)
    t = _texts(rows)
    assert sum(x.startswith("@P2 STG") for x in t) == 2 + 1
    # word 6 = the exit word: zero, never gathered, never written here
    assert "@P2 STG.E [R10.64+0x10], R20" in t
    assert not any(x.endswith(", RZ") for x in t)
    assert not any("+0x18]" in x for x in t[:-2])
    # the settle chain follows the stamp, the lane election and the slot
    # math: the exit time is read and stored before it (D11)
    k = t.index("NANOSLEEP 0x20000")
    assert t[k:k + 2] == ["NANOSLEEP 0x20000"] * 2
    assert t.index("MOV R10, UR2") < k and t.index("ELECT P2, URZ, PT") < k
    assert rows[k]["control"] == {"stall": 11, "yield": 1, "wr_barrier": 7,
                                  "rd_barrier": 7, "wait_mask": 0}


def test_an_unaligned_slot_is_a_driver_bug():
    with pytest.raises(KtimeError) as ei:
        _one_warp_exit(KIT, _plan(3), [], exit_word0=META_WORDS + 2, n_exits=1)
    assert ei.value.code == "ktime_sched_verify"


def test_exit_site_rows():
    plain = epi.exit_site_rows(KIT, 7, None)
    assert _texts(plain) == ["UMOV UR9, 0x7", f"BRA `({epi.EXIT_BLOCK_LABEL})"]
    # the EXIT the block sits in front of: the exit word alone, no branch
    ft = epi.exit_site_rows(KIT, 7, None, fallthrough=True)
    assert _texts(ft) == ["UMOV UR9, 0x7"] and ft[0]["control"] is None
    with pytest.raises(KtimeError) as ei:
        epi.exit_site_rows(KIT, 7, "@P0", fallthrough=True)
    assert ei.value.code == "ktime_exit_block"
    voted = epi.exit_site_rows(KIT, 8, "@!P0")
    # a guarded site keeps the word BETWEEN the vote and the branch,
    # pinned: THE VOTE SPACER holds the BRA.U >= 12 cycles
    # behind the VOTEU.ALL that writes its UP
    assert _texts(voted) == ["VOTEU.ALL UP3, !P0", "UMOV UR9, 0x8",
                             f"BRA.U UP3, `({epi.EXIT_BLOCK_LABEL})"]
    assert all(r["control"] is None for r in plain + voted[::2])
    assert voted[1]["control"] == epi.EXIT_VOTE_SPACER_CTRL


def _spacers(rows):
    """The rows between a site's UP writer and the BRA.U that reads it."""
    up = next(r["sass"].split()[1].rstrip(",") for r in rows
              if r["sass"].startswith(("VOTEU.ALL UP", "ULOP3.LUT UP")))
    w = next(i for i, r in enumerate(rows)
             if r["sass"].startswith(("VOTEU.ALL", "ULOP3.LUT")) and f" {up}," in r["sass"])
    b = next(i for i, r in enumerate(rows) if r["sass"].startswith("BRA.U"))
    assert up in rows[b]["sass"] and w < b
    return rows[w + 1:b]


@pytest.mark.parametrize("arch", [None, "sm_89", "sm_90a", "sm_100a",
                                  "sm_103a", "sm_120a"])
@pytest.mark.parametrize("guard,uniform", [("@P0", True), ("@!P1", True),
                                           (None, False), ("@P0", False)])
def test_every_vote_site_pins_its_spacer_for_12_cycles(arch, guard, uniform):
    """THE VOTE SPACER: at every site whose BRA.U reads an UP a
    row of ours wrote (the guarded VOTEU.ALL form, the counted ULOP3
    form), the one row between writer and branch is the exit-word UMOV,
    PINNED at stall 11, yield 1, no barrier, no wait: with the writer's
    own stall >= 1 the branch reads the UP >= 12 cycles on, the shape
    an H100 bisect proved (6 cycles hung, 12 passed). SCHED, the
    probe build's exact gave it S03 on sm_90a (4 cycles)."""
    kit = dataclasses.replace(KIT, ur_rem=40)
    rows = epi.exit_site_rows(kit, 5, guard, uniform=uniform, arch=arch)
    (sp,) = _spacers(rows)
    assert sp["sass"] == "UMOV UR9, 0x5" and sp.get("spacer")
    c = sp["control"]
    assert c is not None and 1 + c["stall"] >= 12 and c["yield"] == 1
    assert (c["wr_barrier"], c["rd_barrier"], c["wait_mask"]) == (7, 7, 0)
    assert "attrs" not in sp
    # the writer and the branch stay the scheduler's; a counted site's
    # VOTEU.ANY is pinned at S6 (THE COUNTED VOTE: its ULOP3 reads URt 6
    # cycles on, the silicon-proven shape; sm_90a's exact gave S02)
    votes = [r for r in rows if r.get("vote")]
    if uniform:
        assert not votes
    else:
        (v,) = votes
        assert v is rows[0] and v["sass"].startswith("VOTEU.ANY UR6, UPT, ")
        assert v["control"] == {"stall": 6, "yield": 1, "wr_barrier": 7,
                                "rd_barrier": 7, "wait_mask": 0}
        assert "attrs" not in v
    assert all(r["control"] is None for r in rows
               if r is not sp and not r.get("vote"))
    # each site gets its own control word (no dict shared between rows)
    again = _spacers(epi.exit_site_rows(kit, 5, guard, uniform=uniform,
                                        arch=arch))[0]
    assert again["control"] is not c


def test_guarded_exit_without_up_refuses():
    kit = dataclasses.replace(KIT, up=None)
    with pytest.raises(KtimeError) as ei:
        epi.exit_site_rows(kit, 7, "@P0")
    assert ei.value.code == "ktime_no_budget"
    assert _texts(epi.exit_site_rows(kit, 7, None))[0] == "UMOV UR9, 0x7"


def test_a_kit_without_the_block_registers_refuses():
    kit = epi.EpilogueKit(r_tmp=8, ur_base=2, ur_t=6, ur_one=7, up=3)
    with pytest.raises(KtimeError) as ei:
        epi.exit_site_rows(kit, 7, None)
    assert ei.value.code == "ktime_no_budget"
    with pytest.raises(KtimeError):
        _one_warp_exit(kit, _plan(4), [], exit_word0=META_WORDS, n_exits=1)


def test_3d_launch_shape_bakes_immediates():
    rows = epi.slot_math_rows(KIT, _plan(1), (3, 2, 2), (32, 2, 2), 0x400)
    t = _texts(rows)
    assert "UIMAD UR6, UR7, 0x20, UR6" in t          # tid.y * bx
    assert "UIMAD UR6, UR7, 0x40, UR6" in t          # tid.z * bx*by
    assert "S2UR UR7, SR_CTAID.X" in t
    assert "UIMAD UR6, UR7, 0x4, UR6" in t           # ctaid.x * wpb(4)
    assert "UIMAD UR6, UR7, 0xc, UR6" in t           # ctaid.y * gx*wpb
    assert "UIMAD UR6, UR7, 0x18, UR6" in t          # ctaid.z * gx*gy*wpb


def test_the_r_side_slot_math_spells_a_factor_of_one_as_nvdisasm_does():
    """A block one thread wide bakes ``tid.y * 1`` into the exit block's R-side slot
    math, which nvdisasm prints as IMAD.IADD; the plain IMAD text has no encoding to assemble
    (test_ktime_spell)."""
    from lineinfo_split.ktime.model import slot0_offset
    plan = _plan(1)
    kit = dataclasses.replace(KIT, address_bias=slot0_offset(plan.table_words))
    t = _raw(epi.block_slot_rows(kit, plan, (4, 1, 1), (1, 64, 1), spare_r=(30, 31)))
    assert "S2R R30, SR_TID.Y" in t                  # the R-side slot math ran
    assert "IMAD.IADD R8, R30, 0x1, R8" in t         # tid.y * bx
    assert "IMAD R8, R31, 0x2, R8" in t              # ctaid.x * wpb keeps IMAD
    assert not [x for x in t if re.match(r"IMAD R\d+, R\d+, 0x1,", x)]


def test_missing_param_slot_refuses():
    with pytest.raises(KtimeError) as ei:
        _one_warp_exit(KIT, _plan(4, param=None), [], exit_word0=META_WORDS, n_exits=1)
    assert ei.value.code == "ktime_param_append_unsupported"


def test_group_bases_tile_the_slot_contiguously():
    # word w must land at slot_base + 4*w: base_g + imm(w) == 4*w + lead
    for w in range(0, 40):
        g = w // epi.WORDS_PER_BASE
        assert epi.BASE_LEAD + g * epi.BASE_STEP + epi.word_imm(w) == 4 * w


def test_64_and_32_bit_banks_for_register_tight_exits():
    # k_ldg-like: an address pair and one more pair -> 64-bit, one bank
    kit64 = dataclasses.replace(KIT, r_banks=((8,),), store_bits=64,
                                r_addr=6)
    pts = [_pt(0, "UR20", 0), _pt(1, "UR21", 1)]
    t = _texts(_one_warp_exit(kit64, _plan(4), pts, exit_word0=META_WORDS + 2,
                              n_exits=2))
    stores = [x for x in t if x.startswith("@P2 STG.E.64")]
    # three pairs carry values; the last pair (the exit words) is zero
    assert stores == [f"@P2 STG.E.64 [R6.64{'+' + hex(8 * g) if g else ''}], R8"
                      for g in range(3)]
    # each pair is gathered then stored (one bank): word 1 = the exit
    # id the site wrote into UR9
    i = t.index("MOV R9, UR9")
    assert t[i - 1] == "S2R R8, SR_VIRTUALSMID" and t[i + 1] == stores[0]
    assert "MOV R8, UR20" in t and "MOV R9, UR21" in t
    assert t[-3:] == ["IMAD.WIDE.U32 R6, R8, 0x4, R6", "MOV R8, UR11",
                      "@P2 STG.E [R6.64+0x14], R8"]
    # k_mbar-like: the address pair and ONE R -> 32-bit, one bank
    kit32 = dataclasses.replace(KIT, r_banks=((4,),), store_bits=32,
                                r_addr=6)
    t = _texts(_one_warp_exit(kit32, _plan(4), pts, exit_word0=META_WORDS + 2,
                              n_exits=2))
    stores = [x for x in t if x.startswith("@P2 STG.E ")]
    assert stores[:6] == [f"@P2 STG.E [R6.64{'+' + hex(4 * w) if w else ''}], R4"
                          for w in range(6)]
    assert len(stores) == 6 + 1                   # + the exit stamp
    assert t[t.index("MOV R4, UR20") + 1] == stores[4]
    assert t[t.index("S2R R4, SR_VIRTUALSMID") + 1] == stores[0]
    # two 32-bit banks rotate like any other width
    kit32b = dataclasses.replace(kit32, r_banks=((4,), (5,)))
    t = _texts(_one_warp_exit(kit32b, _plan(4), pts, exit_word0=META_WORDS + 2,
                              n_exits=2))
    assert [x.split(", ")[-1] for x in t if x.startswith("@P2 STG.E ")][:4] \
        == ["R4", "R5", "R4", "R5"]
    assert t[t.index("MOV R5, UR9") - 1] == "@P2 STG.E [R6.64], R4"


# ---------------------------------------------------------------------------
# the warp filter (D11): which warps store, and where
# ---------------------------------------------------------------------------

def _fplan(slots, **warps):
    return dataclasses.replace(_plan(slots), warps=WarpFilter(**warps),
                               warp_slots=warps.get("max_warps") or 4)


def _block(plan, kit=KIT):
    pts = [_pt(0, "R5", 0), _pt(1, "UR12", 1)]
    # a counted plan needs the block's end word and the two rank words
    # (D11 THE RING LAW): one more 8-word group past the exit words
    extra = {}
    if plan.warps.counted:
        plan = dataclasses.replace(plan, words_per_warp=plan.words_per_warp + 8)
        extra = dict(block_start_word=META_WORDS + 4,
                     block_end_word=META_WORDS + 5,
                     rank_word=META_WORDS + 6)          # the tail is + 7
    return _texts(epi.build_exit_block(kit, plan, pts, (64, 1, 1),
                                       (64, 1, 1), exit_word0=META_WORDS + 2,
                                       n_exits=2, **extra))


def test_no_filter_is_the_dense_slot_and_no_atomic():
    t = _block(_plan(4))
    assert not any("ATOM" in x or "ISETP" in x for x in t)
    assert "UIMAD.WIDE.U32 UR2, UR6, 0x20, UR2" in t     # slot = warp index
    assert "MOV R19, UR6" in t                          # meta word 3 = warp


def test_a_ctas_range_slots_by_index_inside_the_range():
    t = _block(_fplan(4, ctas=(8, 15)))
    # index inside the range = warp - lo * wpb (wpb 2); in range <=> it
    # is below the range's warp count (16), folded into the ELECT
    # predicate; the address comes from that index, so the buffer
    # holds the range only; no atomic
    i = t.index("UIADD3 UR7, UPT, UPT, UR6, -0x10, URZ")
    assert t[i + 1:i + 3] == ["MOV R8, UR7",
                              "ISETP.LT.U32.AND P2, PT, R8, 0x10, P2"]
    assert "UIMAD.WIDE.U32 UR2, UR7, 0x20, UR2" in t
    assert not any("ATOM" in x for x in t)
    assert t.index("ELECT P2, URZ, PT") < i
    # the record still carries the GLOBAL warp index
    assert "MOV R19, UR6" in t
    # a range from block 0 needs no subtraction: the warp index itself
    t0 = _block(_fplan(4, ctas=(0, 7)))
    assert not any(x.startswith("UIADD3 UR7, UPT, UPT, UR6") for x in t0)
    assert "MOV R8, UR6" in t0 and "ISETP.LT.U32.AND P2, PT, R8, 0x10, P2" in t0
    assert "UIMAD.WIDE.U32 UR2, UR6, 0x20, UR2" in t0


def test_an_smid_range_alone_is_the_dense_slot_and_the_host_filters():
    """D11 (round 5): ``smids`` without ``max_warps`` is CAPTURED mode —
    every warp stores at its dense slot, the runner keeps the SM range
    from each record's own smid word. No atomic, no predicate check."""
    t = _block(_fplan(4, smids=(2, 5)))
    assert not any("ATOM" in x or "ISETP" in x for x in t)
    # the smid is read once, for the record's word 0 (gathered in the
    # slot math's shadow), never for a filter
    assert sum("SR_VIRTUALSMID" in x for x in t) == 1
    assert "S2R R16, SR_VIRTUALSMID" in t
    assert "UIMAD.WIDE.U32 UR2, UR6, 0x20, UR2" in t
    assert "MOV R19, UR6" in t


def test_an_smid_range_with_a_cap_counts_per_sm():
    """COUNTED mode on an SM range: one counter per SM in a table right
    after the header (slot 0 moves past it), the SM id checked on the
    register the record's smid word reads, the slot ``(smid - lo) *
    cap + count``, so the first ``cap`` warps to finish on EACH SM of
    the range store and no other."""
    plan = dataclasses.replace(_plan(4), warps=WarpFilter(smids=(2, 5),
                                                          max_warps=3),
                               warp_slots=4 * 3, table_words=8)
    t = _block(plan)
    # slot 0 sits past the 32-byte header AND the 8-word table
    assert "UIMAD.WIDE.U32 UR2, UR7, 0x40, UR2" in t
    i = t.index("S2R R8, SR_VIRTUALSMID")
    assert t[i + 1:i + 3] == ["ISETP.GE.U32.AND P2, PT, R8, 0x2, P2",
                              "ISETP.LE.U32.AND P2, PT, R8, 0x5, P2"]
    # s = smid - lo rides UR7 across the atomic; the address walks
    # slot0 -> +4s (the counter, -0x20 back into the table) -> +count *
    # stride -> +s * (cap * stride - 4)
    assert t[i + 3:i + 6] == ["R2UR UR7, R8",
                              "UIADD3 UR7, UPT, UPT, UR7, -0x2, URZ",
                              "MOV R8, UR7"]
    j = t.index("IMAD.WIDE.U32 R10, R8, 0x4, R10")
    assert t[j + 1:j + 7] == [
        "MOV R8, 0x1",
        "@P2 ATOM.E.ADD.STRONG.GPU PT, R24, [R10.64+-0x20], R8",
        "ISETP.LT.U32.AND P2, PT, R24, 0x3, P2",
        "IMAD.WIDE.U32 R10, R24, 0x40, R10",
        "MOV R8, UR7",
        "IMAD.WIDE.U32 R10, R8, 0xbc, R10"]     # 3 * 0x40 - 4
    assert t.index("MOV R10, UR2") < i
    # the header counter is not touched: no -0xc atomic
    assert not any("+-0xc]" in x for x in t)
    # every store stays behind the one predicate
    assert all(x.startswith("@P2") for x in t if "STG" in x)
    # a range from SM 0 needs no subtraction and no lower check
    plan0 = dataclasses.replace(plan, warps=WarpFilter(smids=(0, 3),
                                                       max_warps=3))
    t0 = _block(plan0)
    assert not any(x.startswith("ISETP.GE")
                   or x.startswith("UIADD3 UR7, UPT, UPT, UR7,") for x in t0)
    k = t0.index("R2UR UR7, R8")
    assert t0[k + 1] == "IMAD.WIDE.U32 R10, R8, 0x4, R10"
    # a table too small for the range is a driver bug, refused by name
    with pytest.raises(KtimeError) as ei:
        _block(dataclasses.replace(plan, table_words=0))
    assert "table_words" in str(ei.value)
    assert "fault in ktime, not in your kernel" in str(ei.value)


def test_the_timer_is_read_beside_each_block_stamp_before_any_store():
    """D5 timebase (round 6): the global timer (the one time base across
    SMs) is a ``CS2R.32`` into the first bank register, right after
    each block stamp's clock read and BEFORE either store, so no
    store-queue backlog delays it; the gather skips both words. The
    start pair is the D11 exit time; ``timebase: off`` gives neither."""
    plan = _plan(12)
    pts = [_pt(0, "R5", 0), _pt(1, "UR12", 1)]
    words = dict(block_start_word=META_WORDS + 3, block_end_word=META_WORDS + 4,
                 timer_start_word=META_WORDS + 5, timer_end_word=META_WORDS + 6)
    rows = epi.build_exit_block(KIT, plan, pts, (64, 1, 1), (64, 1, 1),
                                exit_word0=META_WORDS + 2, n_exits=1,
                                skip_words=[META_WORDS + w for w in (3, 4, 5, 6)],
                                settle_ns=1000, **words)
    t = _texts(rows)
    i = t.index(f"S2UR UR7, {epi.GLOBALTIMER_SR}")
    assert t[i - 1] == "CS2R.32 R8, SR_CLOCKLO"          # right after the clock
    assert t[i + 1] == "@P2 STG.E [R10.64+0x1c], R8"    # block_start
    assert t[i + 2] == "MOV R8, UR7"                    # the timer to the scratch
    assert t[i + 3] == "@P2 STG.E [R10.64+0x24], R8"    # timer_start
    stores = [k for k, x in enumerate(t) if "STG" in x]
    assert stores[0] == i + 1                      # the first store
    assert t.index("MOV R10, UR2") < i - 1         # after the slot math
    assert i < t.index("NANOSLEEP 0x20000")        # before the settle
    # the end pair: clock, timer, then the two LAST stores of the block
    assert t[-5:] == ["CS2R.32 R8, SR_CLOCKLO",
                      f"S2UR UR7, {epi.GLOBALTIMER_SR}",
                      "@P2 STG.E [R10.64+0x20], R8",
                      "MOV R8, UR7",
                      "@P2 STG.E [R10.64+0x28], R8"]
    # two reads, one per pair, both into the free UR (the slot math's
    # own S2UR form); the gather never touches the words
    assert sum(1 for x in t if "GLOBALTIMER" in x) == 2
    assert not any(x.startswith("S2R ") and "GLOBALTIMER" in x for x in t)
    assert not any(any(o in x for o in ("+0x1c]", "+0x20]", "+0x24]", "+0x28]"))
                   for x in t[i + 4:-5] if "STG" in x)
    # timebase off: no read, no store — two rows and two stores fewer
    t0 = _texts(epi.build_exit_block(
        KIT, plan, pts, (64, 1, 1), (64, 1, 1), exit_word0=META_WORDS + 2,
        n_exits=1, settle_ns=1000, skip_words=[META_WORDS + 3, META_WORDS + 4],
        block_start_word=META_WORDS + 3, block_end_word=META_WORDS + 4))
    assert not any("GLOBALTIMER" in x for x in t0)
    assert len(t) == len(t0) + 6
    # a timer word without its block word, or one timer word alone, is a
    # driver bug and refuses by name
    for bad in (dict(timer_start_word=META_WORDS + 5,
                     timer_end_word=META_WORDS + 6),
                dict(words, timer_end_word=None)):
        with pytest.raises(KtimeError) as ei:
            epi.build_exit_block(KIT, plan, pts, (64, 1, 1), (64, 1, 1),
                                 exit_word0=META_WORDS + 2, n_exits=1, **bad)
        assert ei.value.code == "ktime_sched_verify"


def test_the_clock_is_read_before_the_timer_at_both_ends():
    """At the block's start and end pairs the clock is read first and the global
    timer right after it, so the timer's fixed offset cancels in every difference. Both pairs
    keep their reads before their stores."""
    plan = _plan(12)
    pts = [_pt(0, "R5", 0)]
    words = dict(exit_word0=META_WORDS + 2, n_exits=1,
                 block_start_word=META_WORDS + 3, block_end_word=META_WORDS + 4,
                 timer_start_word=META_WORDS + 5, timer_end_word=META_WORDS + 6)
    clk, tmr = "CS2R.32 R8, SR_CLOCKLO", f"S2UR UR7, {epi.GLOBALTIMER_SR}"
    t = _texts(epi.build_exit_block(KIT, plan, pts, (64, 1, 1), (64, 1, 1), **words))
    i = t.index(tmr)
    start = t[i - 1:i + 3] if t[i - 1] == clk else t[i:i + 4]
    assert start[:2] == [clk, tmr]
    assert t[-5:-3] == [clk, tmr]


def test_max_warps_caps_the_counter_and_ands_with_a_ctas_range():
    t = _block(_fplan(4, ctas=(8, 15), max_warps=5))
    # the ctas check narrows the predicate BEFORE the atomic, so a warp
    # outside the range never takes a slot; the cap is the ISETP bound
    i = t.index("ISETP.LT.U32.AND P2, PT, R8, 0x10, P2")
    j = t.index("@P2 ATOM.E.ADD.STRONG.GPU PT, R24, [R10.64+-0xc], R8")
    assert i < j
    assert t[j + 1] == "ISETP.LT.U32.AND P2, PT, R24, 0x5, P2"
    # every store stays behind the one predicate
    assert all(x.startswith("@P2") for x in t if "STG" in x)
    # the nvdisasm ledger of the atomic carries the implicit URZ
    rows = epi.build_exit_block(
        KIT, _fplan(12, max_warps=5), [_pt(0, "R5", 0)], (64, 1, 1),
        (64, 1, 1), exit_word0=META_WORDS + 1, n_exits=2,
        block_start_word=META_WORDS + 4, block_end_word=META_WORDS + 5,
        rank_word=META_WORDS + 6)
    led = [r.get("ledger", r["sass"]) for r in rows]
    assert "@P2 ATOM.E.ADD.STRONG.GPU PT, R24, [R10.64+URZ+-0xc], R8" in led


def test_the_ring_setup_keeps_the_dense_slot_math():
    """D8 rings need the slot at kernel entry; the driver refuses a
    filter with them, and their slot math is the dense form."""
    t = _texts(epi.slot_math_rows(KIT, _plan(4), (2, 1, 1), (64, 1, 1),
                                  0x398))
    assert "UIMAD.WIDE.U32 UR2, UR6, 0x20, UR2" in t
    assert "UIMAD.WIDE.U32 UR2, UR7, 0x40, UR2" in t     # header + lead
    assert not any("ATOM" in x or "ISETP" in x for x in t)


def test_a_kit_needs_the_block_registers():
    for bad in (dict(r_banks=()), dict(r_addr=None), dict(p=None),
                dict(store_bits=96), dict(r_banks=((16,),), store_bits=256),
                dict(desc_bank=None, r_banks=((16, 20),), store_bits=256),
                dict(ur_clk=None)):
        kit = dataclasses.replace(KIT, **bad)
        with pytest.raises(KtimeError) as ei:
            _one_warp_exit(kit, _plan(4), [], exit_word0=META_WORDS, n_exits=1)
        assert ei.value.code == "ktime_no_budget", bad


# ---------------------------------------------------------------------------
# the gather chain (D5, 2026-09-10): two pipes, yield points, the policy
# ---------------------------------------------------------------------------

def test_gather_moves_alternate_the_alu_and_fma_pipes():
    # 12 UR homes (words 4..15) + the meta words: the moves alternate
    # MOV (ALU pipe) and the FMA-pipe form. A UR source takes IMAD.U32
    # Rd, RZ, RZ, URx (no register holds a constant); an immediate takes
    # IMAD.MOV.U32
    pts = [_pt(i, f"UR{20 + i}", i) for i in range(12)]
    rows = _one_warp_exit(KIT, _plan(12), pts, exit_word0=META_WORDS + 12, n_exits=1)
    raw = _raw(rows)
    moves = [x for x in raw if re.match(r"(MOV|IMAD\.MOV\.U32|IMAD\.U32) R", x)
             and x not in ("MOV R10, UR2", "MOV R11, UR3")
             and not x.startswith(("MOV R8, UR9", "MOV R8, UR11"))]
    assert len(moves) == 15                    # 3 meta + 12 homes
    # the meta words are gathered during the slot math (THE META WORDS):
    # the exit id and the flags right behind the reads, the warp index
    # once it exists, each on its own pipe; then the homes' chain
    # alternates from its first move
    assert [x.split()[0] for x in moves] == [
        "MOV", "IMAD.MOV.U32", "IMAD.U32"] + ["MOV", "IMAD.U32"] * 6
    assert moves[1] == "IMAD.MOV.U32 R18, RZ, RZ, 0x1"
    assert moves[4] == "IMAD.U32 R21, RZ, RZ, UR21"
    # no row sets a constant for the UR gathers (round 5's MOV Rt, 0x1)
    assert not any(x.startswith("MOV R") and x.endswith(", 0x1") for x in raw)
    assert not any(re.match(r"IMAD\.U32 R\d+, R\d+, UR", x) for x in raw)
    # the normalised view is the old group, word for word
    i0 = raw.index("S2R R16, SR_VIRTUALSMID")
    assert _texts(rows)[i0:i0 + 3] == [
        "S2R R16, SR_VIRTUALSMID", "MOV R17, UR9", "MOV R18, 0x1"]
    assert "MOV R19, UR6" in _texts(rows)
    # the gather count is unchanged (driver._block_movs)
    assert sum(1 for r in rows if r.get("gather")) == 16


def test_ur_gathers_need_no_constant_register():
    # the form IMAD.U32 Rd, RZ, RZ, URx. A
    # k_mbar-like kit whose scratch doubles as the one 32-bit bank (round
    # 5 kept its UR gathers on MOV: no register was free for a 1) and a
    # block with few UR gathers (round 5: too few to pay for the MOV)
    # both alternate the pipes now
    kit = dataclasses.replace(KIT, r_banks=((8,),), store_bits=32, r_addr=10)
    pts = [_pt(0, "UR20", 0), _pt(1, "UR21", 1)]
    raw = _raw(_one_warp_exit(kit, _plan(4), pts, exit_word0=META_WORDS + 2, n_exits=1))
    assert "IMAD.U32 R8, RZ, RZ, UR20" in raw
    assert "IMAD.MOV.U32 R8, RZ, RZ, 0x1" in raw
    assert not any(x.startswith("MOV R") and x.endswith(", 0x1") for x in raw)
    few = _raw(_one_warp_exit(KIT, _plan(4), [_pt(0, "UR20", 0)],
                              exit_word0=META_WORDS + 1, n_exits=1))
    # the meta words ride the slot math: the flags on the FMA pipe, the
    # warp index's UR on it too, the one home on the ALU pipe
    assert "IMAD.U32 R19, RZ, RZ, UR6" in few and "MOV R20, UR20" in few
    assert "IMAD.MOV.U32 R18, RZ, RZ, 0x1" in few
    assert not any(x.startswith("MOV R") and x.endswith(", 0x1") for x in few)
    assert not hasattr(epi, "one_register")
    # the k-th move: even MOV, odd FMA pipe, by source kind
    assert epi.gather_move(5, "UR4", 0) == "MOV R5, UR4"
    assert epi.gather_move(5, "UR4", 1) == "IMAD.U32 R5, RZ, RZ, UR4"
    assert epi.gather_move(5, "R7", 1) == "IMAD.MOV.U32 R5, RZ, RZ, R7"
    assert epi.gather_move(5, "RZ", 3) == "IMAD.MOV.U32 R5, RZ, RZ, RZ"


def test_yield_points_every_eight_moves_under_work_first_only():
    # 20 UR homes: 20 moves in groups of four (the meta group rides the
    # slot math) -> a yield point is due at moves 8 and 16, both a
    # group's last move, so each rides the next move instead; each is
    # {S2 Y0}, never a group's last move (its store needs the move's
    # feed floor), and the row after it is a gather too
    pts = [_pt(i, f"UR{20 + i}", i) for i in range(20)]
    rows = _one_warp_exit(KIT, _plan(20), pts, exit_word0=META_WORDS + 20, n_exits=1,
                          exit_yield="work-first")
    pinned = [i for i, r in enumerate(rows) if r.get("gather")
              and r["control"] is not None]
    assert len(pinned) == 2
    for i in pinned:
        assert rows[i]["control"] == epi.YIELD_POINT_CTRL
        assert rows[i + 1].get("gather") and "attrs" not in rows[i]
    assert all(r.get("attrs") == "YIELD0" for r in rows
               if r["control"] is None)
    # a yield point that would land on a group's last move is skipped:
    # one 32-bit bank stores every word right after its move
    kit32 = dataclasses.replace(KIT, r_banks=((4,),), store_bits=32,
                                r_addr=6)
    rows32 = _one_warp_exit(kit32, _plan(20), pts, exit_word0=META_WORDS + 20,
                            n_exits=1, exit_yield="work-first")
    assert not any(r.get("gather") and r["control"] is not None
                   for r in rows32)
    # free-warp (default): no yield point, and every SCHED row asks to keep issuing
    default_rows = _one_warp_exit(KIT, _plan(20), pts, exit_word0=META_WORDS + 20, n_exits=1)
    free = _one_warp_exit(KIT, _plan(20), pts, exit_word0=META_WORDS + 20, n_exits=1,
                          exit_yield="free-warp")
    assert default_rows == free
    assert not any(r.get("gather") and r["control"] is not None for r in free)
    assert all(r.get("attrs") == "YIELD1" for r in free if r["control"] is None)
    assert _texts(free) == _texts(rows)
    with pytest.raises(KtimeError) as ei:
        _one_warp_exit(KIT, _plan(20), pts, exit_word0=META_WORDS + 20, n_exits=1,
                       exit_yield="never")
    assert ei.value.code == "ktime_sched_verify"


def test_the_block_stores_its_own_start_and_end_stamps():
    """D5: the block stores the clock at its start and end as the final
    timeslice. block_start: a CS2R right after the
    slot math, stored before any other store. block_end: a CS2R just
    before the last store rows, which store it — so the end stamp
    misses only those stores. The timer (round 6 timebase) rides a
    ``S2UR`` right after each, into ``UR one``. This kit has no
    exit-clock R and no exit address pair: the fired exit's stamp goes
    out last from its UR courier, through the slot base moved to its
    word and back (the late shape, THE EXIT STAMP'S STORE)."""
    pts = [_pt(0, "R5", 0), _pt(1, "UR12", 1)]
    rows = epi.build_exit_block(KIT, _plan(12), pts, (2, 1, 1), (64, 1, 1),
                                exit_word0=META_WORDS + 2, n_exits=2,
                                block_start_word=META_WORDS + 5,
                                block_end_word=META_WORDS + 6,
                                timer_start_word=META_WORDS + 7,
                                timer_end_word=META_WORDS + 8)
    t = _texts(rows)
    # start: after the slot math (the address pair is set), before the
    # global timer read and every other store
    i_addr = t.index("MOV R11, UR3")
    i_bs = t.index("CS2R.32 R8, SR_CLOCKLO", 1)
    # right behind the slot math (its last row gathers the warp index)
    assert i_bs == i_addr + 2 and t[i_addr + 1] == "MOV R19, UR6"
    assert t[i_bs + 1] == f"S2UR UR7, {epi.GLOBALTIMER_SR}"
    assert t[i_bs + 2] == "@P2 STG.E [R10.64+0x24], R8"
    assert t[i_bs + 3] == "MOV R8, UR7"
    assert t[i_bs + 4] == "@P2 STG.E [R10.64+0x2c], R8"
    assert not any(x.startswith("@P2 STG") for x in t[:i_bs + 2])
    # end: the last stores store it; the exit stamp's store consumes
    # the pair as before, two rows move the pair back to the slot base
    assert t[-11:] == ["MOV R8, UR9", "IMAD.WIDE.U32 R10, R8, 0x4, R10",
                       "MOV R8, UR11", "@P2 STG.E [R10.64+0x14], R8",
                       "MOV R8, UR9", "IMAD.WIDE R10, R8, -0x4, R10",
                       "CS2R.32 R8, SR_CLOCKLO",
                       f"S2UR UR7, {epi.GLOBALTIMER_SR}",
                       "@P2 STG.E [R10.64+0x28], R8",
                       "MOV R8, UR7",
                       "@P2 STG.E [R10.64+0x30], R8"]
    # every stamp is SCHED (the scheduler of record sets the CS2R ->
    # STG spacing and the S2UR -> MOV wait); the exit stamp at row 0
    # stays pinned
    assert all(rows[k]["control"] is None for k in (i_bs, i_bs + 1, -5, -4))
    assert rows[0]["control"]["stall"] == epi.EXIT_STAMP_STALL
    # the gather never touches the four block-owned words
    assert not any(any(o in x for o in ("+0x24]", "+0x28]", "+0x2c]", "+0x30]"))
                   for x in t[i_bs + 5:-11] if "STG" in x)
    # without the words the older pair-consuming tail is kept
    old = _texts(epi.build_exit_block(KIT, _plan(4), pts, (2, 1, 1),
                                      (64, 1, 1), exit_word0=META_WORDS + 2,
                                      n_exits=2))
    assert old[-4:] == ["MOV R8, UR9", "IMAD.WIDE.U32 R10, R8, 0x4, R10",
                        "MOV R8, UR11", "@P2 STG.E [R10.64+0x14], R8"]


def test_a_counted_exit_site_takes_the_leaving_lanes_off_the_remaining_set():
    """D5 "which EXIT ends the warp": an EXIT that is not warp-uniform
    gets five SCHED rows — the ballot of the lanes leaving (under the
    guard), remaining &= ~leaving, none-left?, the exit word, the
    uniform branch — and the entry row reads the launched lanes off
    the active mask. The cheap forms are untouched; a counted EXIT
    never falls through; a kit without the UR or the UP refuses."""
    kit = dataclasses.replace(KIT, up=3, ur_rem=40)
    rows = epi.exit_site_rows(kit, META_WORDS + 2, None, uniform=False)
    assert _raw(rows) == ["VOTEU.ANY UR6, UPT, PT",
                          "ULOP3.LUT UP3, UR40, UR40, UR6, URZ, 0x30, !UPT",
                          "UMOV UR9, 0x6",
                          "BRA.U !UP3, `(ktime_exit_block)"]
    # the SCHED rows keep the yield bit; the pinned spacer issues at
    # yield 1 by its own control word
    assert all(r["control"] is None and r["attrs"] == "YIELD1"
               for i, r in enumerate(rows) if i in (1, 3))
    assert rows[2]["control"] == epi.EXIT_VOTE_SPACER_CTRL \
        and "attrs" not in rows[2]
    assert rows[0]["control"] == epi.EXIT_COUNT_VOTE_CTRL \
        and "attrs" not in rows[0]
    guarded = _raw(epi.exit_site_rows(kit, META_WORDS + 2, "@!P1",
                                      uniform=False))
    assert guarded[0] == "VOTEU.ANY UR6, UPT, !P1" and guarded[1:] == _raw(rows)[1:]
    assert _raw(epi.entry_mask_rows(kit)) == ["VOTEU.ANY UR40, UPT, PT"]
    assert epi.entry_mask_rows(KIT) == []
    # the cheap forms, unchanged
    assert _raw(epi.exit_site_rows(kit, META_WORDS + 2, None)) == [
        "UMOV UR9, 0x6", "BRA `(ktime_exit_block)"]
    assert _raw(epi.exit_site_rows(kit, META_WORDS + 2, "@P1")) == [
        "VOTEU.ALL UP3, P1", "UMOV UR9, 0x6", "BRA.U UP3, `(ktime_exit_block)"]
    assert _raw(epi.exit_site_rows(kit, META_WORDS + 2, None,
                                   fallthrough=True)) == ["UMOV UR9, 0x6"]
    with pytest.raises(KtimeError) as ei:
        epi.exit_site_rows(kit, META_WORDS + 2, None, fallthrough=True,
                           uniform=False)
    assert ei.value.code == "ktime_exit_block"
    for bad in (dict(ur_rem=None), dict(up=None)):
        with pytest.raises(KtimeError) as ei:
            epi.exit_site_rows(dataclasses.replace(kit, **bad),
                               META_WORDS + 2, None, uniform=False)
        assert ei.value.code == "ktime_no_budget"


def test_a_copy_under_two_guards_counts_the_lanes_both_let_leave():
    """The copy in front of a guarded branch to a guarded EXIT
    takes off the remaining set only the lanes that take the branch AND
    leave there. A PLOP3 joins the two guards in the site's join P, a
    vector P dead there, which another group of the warp cannot change,
    and the one-guard site ballots it (a second ballot in a UR could be
    overwritten by another group's exit word). A warp-uniform site has
    no second guard, and a site with no join P refuses (C8)."""
    kit = dataclasses.replace(KIT, up=3, ur_rem=40)
    rows = epi.exit_site_rows(kit, META_WORDS + 2, ("@!P1", "@P0"), uniform=False, join=5)
    one = epi.exit_site_rows(kit, META_WORDS + 2, "@P5", uniform=False)
    assert _raw(rows) == ["PLOP3.LUT P5, PT, P1, P0, PT, 0xc, 0x0"] + _raw(one), _raw(rows)
    assert rows[0]["control"] is None and rows[1]["vote"]
    # without a uniform branch (sm_80) the same join feeds the vector-P site
    old = _raw(epi.exit_site_rows(kit, META_WORDS + 2, ("@!P1", "@P0"), uniform=False, join=5,
                                  arch="sm_80"))
    assert old[:2] == ["PLOP3.LUT P5, PT, P1, P0, PT, 0xc, 0x0", "VOTEU.ANY UR6, UPT, P5"], old
    # PLOP3's LUT bit (a << 2 | b << 1 | c) is the result for inputs a, b, c, whatever c is
    for g, h in (("@P1", "@P0"), ("@!P1", "@P0"), ("@P1", "@!P0"), ("@!P1", "@!P0")):
        lut = epi._plop3_and(g, h)
        for i in range(8):
            a, b = bool(i & 4), bool(i & 2)
            assert bool(lut >> i & 1) == ((a != g.startswith("@!")) and (b != h.startswith("@!")))
    for bad in (dict(uniform=True, join=5), dict(uniform=False, join=None)):
        with pytest.raises(KtimeError) as ei:
            epi.exit_site_rows(kit, META_WORDS + 2, ("@!P1", "@P0"), **bad)
        assert ei.value.code == "ktime_exit_block"
    # any number of guards chain, P and UP alike: the second PLOP3 reads the first's P
    many = _raw(epi.exit_site_rows(kit, META_WORDS + 2, ("@P0", "@!P1", "@P2", "@!UP3"),
                                   uniform=False, join=5))
    assert many[:3] == ["PLOP3.LUT P5, PT, P0, P1, UP3, 0x10, 0x0",
                        "PLOP3.LUT P5, PT, P5, P2, PT, 0xc0, 0x0",
                        "VOTEU.ANY UR6, UPT, P5"], many


def test_the_skip_list_keeps_a_wide_gather_off_the_blocks_words():
    """The driver passes the four block-owned words (block_start,
    block_end, the two timer words) as ``skip_words``. Under a 256-bit
    kit a group with five UR homes and those four words would otherwise
    be gathered WHOLE (zeros as ``MOV R, RZ``) and its 256-bit store
    would land on the stamps after they were written. With the skip
    list the group goes out as one 128-bit store and one 32-bit store,
    and the four words are never touched."""
    pts = [_pt(i, f"UR{20 + i}", i) for i in range(3)]        # words 4..6
    pts += [_pt(7 + i, f"UR{30 + i}", 7 + i) for i in range(5)]  # words 11..15
    kw = dict(exit_word0=META_WORDS + 12, n_exits=1,
              block_start_word=META_WORDS + 3, block_end_word=META_WORDS + 4,
              timer_start_word=META_WORDS + 5, timer_end_word=META_WORDS + 6)
    owned = ("+0x1c]", "+0x20]", "+0x24]", "+0x28]")
    t = _texts(_one_warp_exit(KIT256, _plan(20), pts,
                              skip_words=[META_WORDS + w for w in (3, 4, 5, 6)], **kw))
    i_gt = t.index(f"S2UR UR7, {epi.GLOBALTIMER_SR}")
    stores = [x for x in t[i_gt + 4:-7] if "STG" in x]  # the gathers
    assert not any(any(o in x for o in owned) for x in stores), stores
    assert any(x.startswith("@P2 STG.E ") and "+0x2c]" in x
               for x in stores)                               # word 11 alone
    assert any(x.startswith("@P2 STG.E.128 ") and "+0x30]" in x
               for x in stores)                               # words 12..15
    assert not any("STG.E.ENL2.256" in x and "+0x20]" in x for x in stores)
    # the positive control: the same block with no skip list gathers the
    # group whole and its 256-bit store covers the three words
    bad = _texts(_one_warp_exit(KIT256, _plan(20), pts, **kw))
    assert any("STG.E.ENL2.256" in x and "+0x20]" in x for x in bad)


@pytest.mark.parametrize('cache,modifier', [('normal','ENL2'),('evict-last','ELL2'),('evict-first','EF.EFL2')])
def test_rotating_quads_join_without_requiring_consecutive_banks(cache, modifier):
    """``store_width: "256"`` (``join_banks``): a 256-bit join takes the
    two least recently read quads (THE BANK ROTATION), any two: with
    four quads the second join re-enters no quad the first one read."""
    kit=dataclasses.replace(KIT, r_banks=((24,), (12,), (16,), (4,)),
                            desc_bank=0x358, store_cache=cache, join_banks=2)
    pts=[_pt(i,f'UR{20+i}',i) for i in range(12)]
    texts=_texts(epi.build_exit_block(kit,_plan(20),pts,(1,),(32,),
                                     exit_word0=16,n_exits=1))
    joins = [x for x in texts if '.256 ' in x]
    assert joins == [
        f'@P2 STG.E.{modifier}.256 desc[UR2][R10.64], R24, R12',
        f'@P2 STG.E.{modifier}.256 desc[UR2][R10.64+0x20], R16, R4']
    assert 'MOV R12, UR20' in texts and 'MOV R16, UR24' in texts
    assert 'MOV R4, UR28' in texts
    assert texts.index('LDCU.64 UR2, c[0x0][0x358]') < texts.index(joins[0])
    assert not any(x.endswith(', RZ') for x in texts)


def test_the_default_block_never_joins_gathered_quads():
    """THE BANK ROTATION (B300, 2026-09-26): with three quads joined in
    pairs every joined store waited on the one before (sgemm 1609 cy
    against 863 as 128-bit stores), and with four or more quads the
    joins bought nothing, so the default kit rotates 128-bit stores and
    joins only on request (``join_banks``, store_width "256"). Three
    quads rotate: a quad is written again two groups after its store."""
    kit=dataclasses.replace(KIT, r_banks=((24,), (12,), (16,), (4,)),
                            desc_bank=0x358)
    assert kit.join_banks == 0
    pts=[_pt(i,f'UR{20+i}',i) for i in range(12)]
    texts=_texts(epi.build_exit_block(kit,_plan(20),pts,(1,),(32,),
                                     exit_word0=16,n_exits=1))
    assert not any('.256 ' in x for x in texts)
    assert [x.split(', ')[-1] for x in texts if 'STG.E.128' in x] == [
        'R24', 'R12', 'R16', 'R4']
    kit3 = dataclasses.replace(kit, r_banks=((24,), (12,), (16,)))
    texts=_texts(epi.build_exit_block(kit3,_plan(20),pts,(1,),(32,),
                                     exit_word0=16,n_exits=1))
    assert [x.split(', ')[-1] for x in texts if 'STG.E.128' in x] == [
        'R24', 'R12', 'R16', 'R24']


@pytest.mark.parametrize('cache,op', [('evict-last','STG.E'),('evict-first','STG.E.EF')])
def test_descriptor_is_loaded_only_if_a_store_uses_it(cache, op):
    """Evict-last reaches only a 256-bit store's L2 field, so a narrow block's stores stay plain;
    evict-first marks every store of the block `.EF`, the exit stamp's too."""
    kit=dataclasses.replace(KIT, desc_bank=0x358, store_cache=cache)
    pts=[_pt(0,'UR20',0),_pt(1,'UR21',1)]
    texts=_texts(epi.build_exit_block(kit,_plan(12),pts,(1,),(32,),
                                     exit_word0=6,n_exits=1))
    assert f'@P2 {op}.64 [R10.64+0x10], R20' in texts
    assert not any('0x358' in x or '.256' in x for x in texts)
    stores = [x for x in texts if ' STG' in x]
    assert stores and all((' STG.E.EF' in x) == (cache == 'evict-first') for x in stores), stores


def test_spare_registers_keep_exit_clock_and_timer_out_of_the_scratch():
    kit=dataclasses.replace(KIT,r_timer=26,r_exit_clock=27,r_exit_addr=28,address_bias=32)
    kw=dict(exit_word0=6,n_exits=2,block_start_word=9,block_end_word=10,
             timer_start_word=11,timer_end_word=12,skip_words=[9,10,11,12])
    rows=epi.build_exit_block(kit,_plan(12),[_pt(0,'UR20',0)],(2,),(32,),**kw)
    t=_texts(rows)
    assert t[0] == 'CS2R.32 R27, SR_CLOCKLO'
    assert not any(x.startswith('R2UR UR11,') for x in t)
    assert t.count(f'CS2R.32 R26, {epi.GLOBALTIMER_SR}') == 2
    assert 'MOV R26, UR7' not in t
    # the exit id's move in the reads' shadow, the address once the
    # slot's exists, and the stamp stored with the start pair (early);
    # the block index rides the timer register until the start timer
    # (one warp per CTA: the index is ctaid + (tid >> 5), one LEA.HI;
    # the block index rides the exit pair's high word until the pair; the
    # index forms straight in meta word 3, the exit id moves once, into word 1)
    i_lea = t.index('LEA.HI R19, R8, R29, RZ, 0x1b')
    assert t.index('MOV R17, UR9') < i_lea
    assert 'MOV R28, UR9' not in t
    assert 'S2R R29, SR_CTAID.X' in t
    assert i_lea < t.index('IMAD.WIDE.U32 R28, R17, 0x4, R10')
    i_x = t.index('@P2 STG.E [R28.64+0x34], R27')    # 0x20 + 4 * (6 - 1)
    assert i_x < t.index('@P2 STG.E.128 [R10.64+0x20], R16')
    assert not any(x.startswith('IMAD.WIDE R10,') for x in t)
    # Header offset is carried by all store immediates, eliminating the
    # constant-one and every uniform address multiply: the slot forms
    # in R from the parameter loaded straight into the pair
    assert not any(x == 'UMOV UR7, 0x1' for x in t)
    assert not any(x.startswith('UIMAD.WIDE') for x in t)
    assert 'LDC.64 R10, c[0x0][0x398]' in t
    assert 'IMAD.WIDE.U32 R10, R19, 0x40, R10' in t
    assert '@P2 STG.E [R10.64+0x44], R8' in t  # block start word 9 + header
    assert '@P2 STG.E [R10.64+0x50], R26' in t  # end timer word 12 + header


def test_inplace_bank_read_order_drives_gather_reuse():
    kit=dataclasses.replace(KIT,r_banks=((8,),(12,),(16,)),desc_bank=0x358)
    # Word 4..7 uses R16 first; word 8..15 uses R8/R12 in the later 256 store.
    pts=[_pt(i,f'R{16+i}',i) for i in range(4)]
    pts += [_pt(i,f'R{4+i}',i) for i in range(4,12)]
    rows=epi.slot_store_rows(kit,_plan(20),pts,exit_word0=16,n_exits=1)
    assert next(r['sass'] for r in rows if r.get('gather')) == 'S2R R16, SR_VIRTUALSMID'


# ---------------------------------------------------------------------------
# D5 THE ZERO LADDER (2026-09-26)
# ---------------------------------------------------------------------------

def _zero(pid, unit, exits):
    from lineinfo_split.ktime.regplan import SentinelInit
    text = ("UMOV %s, URZ" if unit.startswith("UR") else "MOV %s, RZ") % unit
    return SentinelInit(pid, unit, text, exits=tuple(exits))


def test_nested_zero_sets_share_one_ladder_and_end_in_a_branch_to_the_block():
    """The zeros a site needs sit behind the
    block's EXIT, ordered so nested sets share one ladder — the EXIT
    that misses the most enters at the top and falls through the rest,
    one that misses fewer enters lower — and the ladder branches back
    to the block. Uniform zeros first, then vector ones, each by index."""
    # EXIT 10 misses every capture, EXIT 40 only the two after it
    zeros = [_zero(0, "UR20", (10,)), _zero(1, "R16", (10,)),
             _zero(2, "UR21", (10, 40)), _zero(3, "R9", (10, 40))]
    rows, entry = epi.zero_ladder_rows(zeros, [10, 40, 90])
    t = [r["sass"] for r in rows]
    assert t == ["UMOV UR20, URZ", "MOV R16, RZ", "UMOV UR21, URZ",
                 "MOV R9, RZ", f"BRA `({epi.EXIT_BLOCK_LABEL})"]
    assert entry == {10: f"{epi.ZERO_LADDER_LABEL}_0_0",
                     40: f"{epi.ZERO_LADDER_LABEL}_0_1"}
    assert rows[0]["label"] == entry[10] and rows[2]["label"] == entry[40]
    assert all(r["control"] is None and r["attrs"] == "YIELD1" for r in rows)
    # two EXITs with the same set share one entry; a set that does not
    # nest takes a chain of its own
    zeros = [_zero(0, "UR20", (10, 20)), _zero(1, "UR21", (30,))]
    rows, entry = epi.zero_ladder_rows(zeros, [10, 20, 30, 90],
                                       exit_yield="work-first")
    t = [r["sass"] for r in rows]
    assert t == ["UMOV UR20, URZ", f"BRA `({epi.EXIT_BLOCK_LABEL})",
                 "UMOV UR21, URZ", f"BRA `({epi.EXIT_BLOCK_LABEL})"]
    assert entry[10] == entry[20] != entry[30]
    assert all(r["attrs"] == "YIELD0" for r in rows)
    # no zero, no ladder; a zero naming a row that is no EXIT is a bug
    assert epi.zero_ladder_rows([], [10]) == ([], {})
    with pytest.raises(KtimeError):
        epi.zero_ladder_rows([_zero(0, "UR20", (11,))], [10])


def test_a_site_branches_to_its_ladder_entry_and_a_counting_site_never_does():
    rows = epi.exit_site_rows(KIT, 1, "@P0", target="ktime_zero_ladder_0_0")
    assert _raw(rows) == ["VOTEU.ALL UP3, P0", "UMOV UR9, 0x1",
                          "BRA.U UP3, `(ktime_zero_ladder_0_0)"]
    kit = dataclasses.replace(KIT, ur_rem=40)
    with pytest.raises(KtimeError) as ei:
        epi.exit_site_rows(kit, 1, None, uniform=False,
                           target="ktime_zero_ladder_0_0")
    assert ei.value.code == "ktime_exit_block"


def test_without_an_exit_pair_the_stamp_goes_out_early_by_predicate():
    """THE EXIT STAMP'S STORE with an exit-clock R and a timer R but no
    address pair (k_divc on B300, 2026-09-26: every R was a home): one
    predicated store per EXIT word, the id compared in the timer
    register before the start timer lands there — early, and no row
    moves the slot address (that move waits for every store before it)."""
    kit = dataclasses.replace(KIT, r_timer=26, r_exit_clock=27,
                              r_exit_addr=None, address_bias=32, p2=4)
    kw = dict(exit_word0=6, n_exits=2, block_start_word=9, block_end_word=10,
              timer_start_word=11, timer_end_word=12, skip_words=[9, 10, 11, 12])
    t = _texts(epi.build_exit_block(kit, _plan(12), [_pt(0, 'UR20', 0)],
                                    (2,), (32,), **kw))
    i = t.index("@P2 STG.E [R10.64+0x44], R8")          # the block's start
    assert t[i + 1:i + 7] == [
        "ISETP.EQ.U32.AND P4, PT, R26, 0x1, P2", "@P4 STG.E [R10.64+0x38], R27",
        "ISETP.EQ.U32.AND P4, PT, R26, 0x2, P2", "@P4 STG.E [R10.64+0x3c], R27",
        "MOV R26, UR7", "@P2 STG.E [R10.64+0x4c], R26"]
    assert t.index("MOV R26, UR9") < t.index("LEA.HI R19, R8, UR7, RZ, 0x1b")
    assert not any(x.startswith("IMAD.WIDE R10")
                   or x == "IMAD.WIDE.U32 R10, R8, 0x4, R10" for x in t)
    # more EXITs than the predicated form covers, or no second
    # predicate: the late shape (the stamp last, the base moved and back)
    late = _texts(epi.build_exit_block(dataclasses.replace(kit, p2=None),
                                       _plan(12), [_pt(0, 'UR20', 0)], (2,),
                                       (32,), **kw))
    assert "IMAD.WIDE R10, R8, -0x4, R10" in late
    assert not any(x.startswith("ISETP.EQ") for x in late)


def test_a_clock_and_its_timer_go_out_as_one_64_bit_store():
    """THE STAMP PAIRS (2026-09-26): with the clock word even and its
    timer word right after it (the driver's layout) and an aligned
    stamp pair in the kit, each end of the block reads the clock into
    the pair's low half and the timer into its high half — both reads
    first, as before — and stores them with ONE 64-bit store: two
    stores fewer per record. Without the pair, the 32-bit stores."""
    kit = dataclasses.replace(KIT, address_bias=epi.FILE_HEADER,
                              r_exit_clock=12, r_timer=25, r_stamp=24)
    kw = dict(exit_word0=META_WORDS + 2, n_exits=1,
              block_start_word=10, block_end_word=12,
              timer_start_word=11, timer_end_word=13,
              skip_words=[10, 11, 12, 13])
    t = _texts(epi.build_exit_block(kit, _plan(12), [_pt(0, 'UR20', 0)],
                                    (2,), (32,), **kw))
    start = ["CS2R.32 R24, SR_CLOCKLO", f"CS2R.32 R25, {epi.GLOBALTIMER_SR}",
             "@P2 STG.E.64 [R10.64+0x48], R24"]
    i = t.index(start[0])
    assert t[i:i + 3] == start
    assert t[-3:] == ["CS2R.32 R24, SR_CLOCKLO",
                      f"CS2R.32 R25, {epi.GLOBALTIMER_SR}",
                      "@P2 STG.E.64 [R10.64+0x50], R24"]
    assert not any(x.startswith("@P2 STG.E [") and ("+0x4c]" in x or "+0x54]" in x)
                   for x in t)
    # pre-Hopper arches keep the S2UR + MOV fallback
    t_pre = _texts(epi.build_exit_block(dataclasses.replace(kit, mem_desc=0x118, desc_atom=True),
                                        dataclasses.replace(_plan(12), arch="sm_80"),
                                        [_pt(0, 'UR20', 0)], (2,), (32,), **kw))
    assert f"S2UR UR7, {epi.GLOBALTIMER_SR}" in t_pre and "MOV R25, UR7" in t_pre
    # the words out of order or no pair: one 32-bit store each
    odd = dict(kw, block_start_word=10, timer_start_word=12,
               block_end_word=11, timer_end_word=13)
    t2 = _texts(epi.build_exit_block(kit, _plan(12), [_pt(0, 'UR20', 0)],
                                     (2,), (32,), **odd))
    assert not any("STG.E.64 [R10.64+0x48]" in x for x in t2)
    t3 = _texts(epi.build_exit_block(dataclasses.replace(kit, r_stamp=None),
                                     _plan(12), [_pt(0, 'UR20', 0)], (2,),
                                     (32,), **kw))
    assert "@P2 STG.E [R10.64+0x48], R8" in t3 and "@P2 STG.E [R10.64+0x4c], R25" in t3


# ---------------------------------------------------------------------------
# D5 THE FRAGMENT GATHER and THE HOLE FILL (round 7)
# ---------------------------------------------------------------------------

KITF = dataclasses.replace(KIT, r_addr=12, r_tmp=14,
                           r_banks=((4,), (8,), (16,)))


def _written(text):
    m = re.match(r"^(?:MOV|S2R|IMAD\S*) (R\d+),", text)
    return m.group(1) if m else None


def test_a_lone_r_home_is_gathered_and_its_bank_waits_for_it(monkeypatch):
    """THE FRAGMENT GATHER: only a whole window of
    R homes goes out in place (R16..R19, one 128-bit store, first); the
    lone R5 is gathered into a bank with one MOV, like the UR homes
    beside it. Quad R4..R7 holds R5, so the rotation gives it no group
    before that MOV has read R5. POSITIVE CONTROL: the shape before
    (GATHER_FRAGMENTS off) stores R5 in place with a store of its
    own and no move."""
    pts = ([_pt(i, f"R{16 + i}", i) for i in range(4)] + [_pt(4, "R5", 4)]
           + [_pt(5 + i, f"UR{20 + i}", 5 + i) for i in range(3)])
    rows = epi.slot_store_rows(KITF, _plan(8), pts,
                               exit_word0=META_WORDS + 8, n_exits=1)
    t = _texts(rows)
    assert t[0] == "@P2 STG.E.128 [R12.64+0x10], R16"
    assert sum(1 for x in t if x.startswith("@P2 STG")) == 3
    assert not any("], R5" in x for x in t)
    read = t.index("MOV R16, R5")
    assert not any(_written(x) in ("R4", "R5", "R6", "R7")
                   for x in t[:read])
    assert sum(1 for r in rows if r.get("gather")) == 8   # 4 meta + 4
    monkeypatch.setattr(epi, "GATHER_FRAGMENTS", False)
    t = _texts(epi.slot_store_rows(KITF, _plan(8), pts,
                                   exit_word0=META_WORDS + 8, n_exits=1))
    assert "@P2 STG.E [R12.64+0x20], R5" in t
    assert not any(x.endswith(", R5") and x.startswith("MOV") for x in t)


def test_a_hole_fill_stores_a_quad_of_homes_with_its_holes_filled():
    """THE HOLE FILL: R8..R10 are homes at their own positions of an
    aligned window (regplan.assign_slots) and R11, the quad's hole, is a
    bank register: one MOV puts the UR home of the fourth word there and
    the quad goes out in place, first — no move for the homes, and no
    store read the hole before. The meta words then take a clean bank."""
    pts = [_pt(0, "R8", 0), _pt(1, "R9", 1), _pt(2, "R10", 2),
           _pt(3, "UR20", 3), _pt(4, "UR21", 4)]
    rows = epi.slot_store_rows(KITF, _plan(8), pts,
                               exit_word0=META_WORDS + 8, n_exits=1)
    t = _texts(rows)
    assert t[:2] == ["MOV R11, UR20", "@P2 STG.E.128 [R12.64+0x10], R8"]
    assert not any(_written(x) in ("R8", "R9", "R10") for x in t)
    assert t[2] == "S2R R4, SR_VIRTUALSMID"
    assert sum(1 for r in rows if r.get("gather")) == 6   # 1 + 4 meta + 1
    # a home out of its position is no hole fill: the group is gathered
    pts[2] = _pt(2, "R11", 2)                              # R11 at word 6
    t = _texts(epi.slot_store_rows(KITF, _plan(8), pts,
                                   exit_word0=META_WORDS + 8, n_exits=1))
    assert "@P2 STG.E.128 [R12.64+0x10], R8" not in t
    assert any(x.endswith(", R8") and x.startswith("MOV") for x in t)


def test_an_eight_window_goes_out_as_two_128_bit_stores_unless_asked():
    """permute on B300 (2026-09-26): one STG.E.ENL2.256 in place cost
    ~150 cy of per-warp total against two STG.E.128; the in-place 256-bit
    store follows the gathered joins (``store_width: "256"``, the kit's
    ``join_banks``)."""
    kit = dataclasses.replace(KITF, r_banks=((4,), (8,)), desc_bank=0x358)
    # R16..R23 at words 8..15: an 8-window at a 32-byte word
    pts = [_pt(i, f"R{16 + i}", 4 + i) for i in range(8)]
    t = _raw(epi.slot_store_rows(kit, _plan(12), pts,
                                 exit_word0=META_WORDS + 12, n_exits=1))
    assert not any(".256" in x for x in t)
    assert "@P2 STG.E.128 [R12.64+0x20], R16" in t
    assert "@P2 STG.E.128 [R12.64+0x30], R20" in t
    joined = dataclasses.replace(kit, join_banks=2)
    t = _raw(epi.slot_store_rows(joined, _plan(12), pts,
                                 exit_word0=META_WORDS + 12, n_exits=1))
    assert any(".256" in x and "R16, R20" in x for x in t)


def test_the_old_shape_hook_reproduces_the_old_in_place_256(monkeypatch):
    """GATHER_FRAGMENTS off is the A/B hook for the block
    before THE FRAGMENT GATHER, so it keeps that block's one 256-bit
    in-place store of an 8-window where the kit has the descriptor."""
    monkeypatch.setattr(epi, "GATHER_FRAGMENTS", False)
    kit = dataclasses.replace(KITF, r_banks=((4,), (8,)), desc_bank=0x358)
    pts = [_pt(i, f"R{16 + i}", 4 + i) for i in range(8)]
    t = _raw(epi.slot_store_rows(kit, _plan(12), pts,
                                 exit_word0=META_WORDS + 12, n_exits=1))
    assert any(".256" in x and "R16, R20" in x for x in t)


def test_an_early_word_is_gathered_right_after_the_meta_words():
    """D5 THE ENTRY TIMER: the entry timer's word is often alone in its
    group; gathered LAST it re-enters the bank stored longest ago, whose
    read barrier the scheduler may share with a newer store, and that
    wait drains both (k_perm, sm_120a, 2026-10-05). ``early_words`` puts
    its group first, after the meta words: it takes a bank no store has
    read. Without it, the group keeps its place (the last)."""
    pts = [_pt(i, f"UR{20 + i}", i) for i in range(4)]
    kw = dict(exit_word0=META_WORDS + 8, n_exits=1,
              extra_words=[(9, "UR40")])
    late = _texts(epi.slot_store_rows(KITF, _plan(12), pts, **kw))
    early = _texts(epi.slot_store_rows(KITF, _plan(12), pts, **kw,
                                       early_words=[META_WORDS + 9]))
    def at(t, src):
        return next(i for i, x in enumerate(t) if x.endswith(", " + src))
    assert at(late, "UR40") > at(late, "UR20")
    assert at(early, "UR40") < at(early, "UR20")
    # the same stores, only reordered (the banks rotate differently)
    assert (sum(x.startswith("@P2 STG") for x in late)
            == sum(x.startswith("@P2 STG") for x in early))


# ------------------------------------------------------- 4-lane fast exit block & MOV.64
def _fast4_kit(desc_bank=0x358, n_quads=4, **over):
    banks = tuple((16 + 4 * i,) for i in range(n_quads))
    base = dict(r_tmp=8, ur_base=2, ur_t=6, ur_one=7, up=3, sb=5,
                ur_exit=9, ur_clk=11, r_banks=banks, store_bits=128,
                r_addr=10, p=2, p2=3, p3=4, p_lanes=(2, 3, 4, 5, 6),
                desc_bank=desc_bank, address_bias=epi.FILE_HEADER,
                r_exit_clock=12, r_timer=13)
    base.update(over)
    return epi.EpilogueKit(**base)


def _plan_arch(arch: str, slots: int, **over):
    return KtimePlan(arch=arch, kernel="k", function="k", points=[],
                     shards=1, warp_slots=4, words_per_warp=META_WORDS + slots,
                     param_slot=0x398, **over)


@pytest.fixture
def multi_lane_free(monkeypatch):
    """THE MULTI-LANE PRICE at 0: the 4- or 8-lane exit path wherever it saves a store, so a
    test reaches its emitter on a record too small to pay for its setup. Returns the plan each
    exit block chose (None for one lane), so a test can check that it still gets the path."""
    monkeypatch.setattr(epi, "FAST_MULTI_SETUP_CYCLES", 0)
    chosen = []
    real = epi._slot_variants

    def recorded(*args, **kwargs):
        fp, slow = real(*args, **kwargs)
        chosen.append(fp)
        return fp, slow
    monkeypatch.setattr(epi, "_slot_variants", recorded)
    return chosen


@pytest.mark.usefixtures("multi_lane_free")
def test_fast_slot_uses_the_register_bank_that_holds_the_warp_index():
    """R16..R19 already hold words 8..11. A wide store can put them
    in its low half only by displacing the metadata from R20..R23.
    The grid leaves CTAID.Y in UR6, so it cannot supply the warp index.
    """
    kit = _fast4_kit(n_quads=2, join_banks=True, r_exit_addr=34, r_stamp=36, r_timer=37,
                     r_fast_scratch=(40, 41))
    pts = [_pt(i, f"R{12 + i}" if 4 <= i < 8 else f"UR{12 + i}", i)
           for i in range(22)]
    rows = epi.build_exit_block(
        kit, _plan_arch("sm_120a", 28), pts, (3, 2, 1), (64, 1, 1),
        exit_word0=26, n_exits=1, block_start_word=28, block_end_word=30,
        timer_start_word=29, timer_end_word=31, skip_words=range(28, 32))
    slow = next(i for i, row in enumerate(rows) if row.get("label") == epi.SLOT_SLOW_LABEL)
    fast = _raw(rows[:slow])
    first = next(i for i, row in enumerate(fast) if " STG." in row)
    assert fast[first].endswith("], R20")
    assert not any(row.endswith(", UR6") for row in fast[:first])


@pytest.mark.usefixtures("multi_lane_free")
def test_fast4_sm120a_uses_bra_u_any_stg256_and_mov64():
    """On sm_120a with 60 UR clock words (64 words total = 2 full 128 B 4-lane STG.256),
    the fast path hoists VOTE/LOP3/ISETP, derives lane_id via LOP3 (no S2R SR_LANEID),
    combines warp_id + lane_id into one IMAD.WIDE, packs pairs with MOV.64, folds start/exit
    stamps into the coalesced store, and emits 2 coalesced @P6 STG.E.ENL2.256 stores."""
    kit = _fast4_kit(n_quads=4)
    # 60 UR homes at words 4..63 (UR12..UR71 -> 30 even-aligned pairs)
    pts = [_pt(i, f"UR{12 + i}", i) for i in range(60)]
    plan = _plan_arch("sm_120a", 60)
    rows = epi.build_exit_block(
        kit, plan, pts, (2, 1, 1), (64, 1, 1),
        exit_word0=META_WORDS + 58, n_exits=1,
        block_start_word=META_WORDS + 56, block_end_word=META_WORDS + 57,
        skip_words=[META_WORDS + 56, META_WORDS + 57, META_WORDS + 58, META_WORDS + 59],
    )
    raw = _raw(rows)
    # Active-mask check hoisted into slot math shadow + uniform branch to fallback
    assert any(x.startswith("VOTE.ANY R") and x.endswith(", PT, PT") for x in raw)
    assert any("LOP3.LUT R" in x and ", 0xf, RZ, 0xc0, !PT" in x for x in raw)
    assert any("ISETP.NE.U32.AND P6, PT, R" in x and ", 0xf, PT" in x for x in raw)
    assert f"@P6 BRA.U.ANY `({epi.SLOT_SLOW_LABEL})" in raw
    # Split fast path vs slow fallback
    i_bra = raw.index(f"@P6 BRA.U.ANY `({epi.SLOT_SLOW_LABEL})")
    i_slow = next(i for i, r in enumerate(rows) if r.get("label") == epi.SLOT_SLOW_LABEL)
    fast = raw[i_bra:i_slow]
    # No S2R SR_LANEID: lane_id is derived from linear_tid & 0x1f via LOP3.LUT
    assert not any("SR_LANEID" in x for x in raw[:i_slow])
    assert any("LOP3.LUT R" in x and ", 0x1f, RZ, 0xc0, !PT" in x for x in raw[:i_bra])
    # Exactly ONE IMAD.WIDE on the fast path (0x20 stride for 256-bit)
    wides = [x for x in raw[:i_slow] if "IMAD.WIDE.U32" in x]
    assert wides == ["IMAD.WIDE.U32 R10, R8, 0x20, R10"], wides
    # Slow path starts with its deferred IMAD.WIDE for slot_base
    assert rows[i_slow]["sass"] == "IMAD.WIDE.U32 R10, R8, 0x100, R10"
    # Coalesced 256-bit stores at 32-byte aligned static offsets (+0x20 and +0xa0)
    stgs256 = [x for x in fast if ".256 " in x]
    assert len(stgs256) == 2, stgs256
    assert any("@P6 STG.E.ENL2.256 desc[UR2][R10.64+0x20]," in x for x in stgs256)
    assert any("@P6 STG.E.ENL2.256 desc[UR2][R10.64+0xa0]," in x for x in stgs256)
    # Early pairs in chunk 0 + chunk 1 pack with MOV.64
    mov64s = [x for x in fast if "MOV.64 " in x]
    assert len(mov64s) >= 12, mov64s
    # Fast path jumps cleanly past fallback to ktime_slot_done
    assert fast[-1] == f"BRA `({epi.SLOT_DONE_LABEL})"
    assert any(r.get("label") == epi.SLOT_DONE_LABEL for r in rows)


@pytest.mark.usefixtures("multi_lane_free")
def test_fast8_sm120a_single_stg256_sel_exits_folded_start_and_inline_tail():
    """On sm_120a with 6 free predicates (p_lanes length 6), 2 exits, and a 64-word slot:
    - Uses eight active lanes and one STG.E.ENL2.256 for all 64 words.
    - Folds 2 exits via SEL into (r_exit_addr, r_exit_addr+1) with zero IMAD.WIDE / narrow STG.
    - Folds (block_start, timer_start) via back-to-back CS2R.32 into the coalesced store.
    - Emits same-lane inline tail (@P5 = lane 7) on a dead bank pair, so total fast STGs = 2.
    - Emits Wave B ISETP.EQ incrementally as Wave A lanes finish (zero S10 predicate stall)."""
    kit = dataclasses.replace(
        _fast4_kit(n_quads=4),
        p_lanes=(2, 3, 4, 5, 0, 6),  # p0=2, p1=3, p2=4, p3=5, p4=0, p_store=6
        r_exit_addr=34,
        r_stamp=36,
        r_timer=37,
    )
    pts = [_pt(i, f"UR{12 + i}", i) for i in range(50)]  # words 4..53
    plan = _plan_arch("sm_120a", 60)
    rows = epi.build_exit_block(
        kit, plan, pts, (4, 1, 1), (16, 16, 1),  # 2D 16x16 block!
        exit_word0=META_WORDS + 50, n_exits=2,
        block_start_word=META_WORDS + 54, block_end_word=META_WORDS + 56,
        timer_start_word=META_WORDS + 55, timer_end_word=META_WORDS + 57,
        skip_words=[META_WORDS + 54, META_WORDS + 55, META_WORDS + 56, META_WORDS + 57],
    )
    raw = _raw(rows)
    i_slow = next(i for i, r in enumerate(rows) if r.get("label") == epi.SLOT_SLOW_LABEL)
    fast_all = raw[:i_slow]
    # The low physical lanes can already have exited. Elect rank zero and
    # address each store by rank in the same vote that guards the fallback.
    vote = next(x.split()[1].rstrip(",") for x in fast_all if x.startswith("VOTE.ANY "))
    lane = next(x.split()[1].rstrip(",") for x in fast_all if x.endswith(", SR_LTMASK"))
    assert lane != vote
    lower = fast_all.index(f"LOP3.LUT {lane}, {vote}, {lane}, RZ, 0xc0, !PT")
    count = fast_all.index(f"POPC {vote}, {vote}")
    rank = fast_all.index(f"POPC {lane}, {lane}")
    branch = fast_all.index(f"@P6 BRA.U.ANY `({epi.SLOT_SLOW_LABEL})")
    assert lower < count < fast_all.index(f"ISETP.LT.U32.AND P6, PT, {vote}, 0x8, PT") < branch
    assert lower < rank < fast_all.index(f"ISETP.EQ.U32.AND P2, PT, {lane}, RZ, PT") < branch
    assert fast_all[branch + 1] == f"IMAD R8, R8, 0x8, {lane}"
    assert not any("SR_LANEID" in x for x in fast_all)
    # 2 exits folded via SEL (zero exit IMAD.WIDE, zero narrow 32-bit STG)
    assert "SEL R34, R12, RZ, P3" in fast_all
    assert "SEL R35, R12, RZ, P4" in fast_all
    # Total fast-path STGs = 2: 1 STG.E.ENL2.256 + 1 same-lane inline STG.E.64 on lane 7 (@P0)
    fast_stgs = [x for x in fast_all if " STG." in x]
    assert len(fast_stgs) == 2, fast_stgs
    assert "@P6 STG.E.ENL2.256 " in fast_stgs[0]
    assert fast_stgs[1].startswith("@P0 STG.E.64 [R10.64+0x30], R"), fast_stgs[1]
    # Wave B ISETP for P3 (lane 4) appears BEFORE Wave A lane 2 (@P4) gathers, reading r_lane directly
    i_wb_p3 = next(i for i, x in enumerate(fast_all)
                   if x.startswith("ISETP.EQ.U32.AND P3, PT, R") and x.endswith(", 0x4, PT"))
    i_wa_l2 = next(i for i, x in enumerate(fast_all) if x.startswith("@P4 MOV.64 "))
    assert i_wb_p3 < i_wa_l2
    # Slow path retains its own deferred IMAD.WIDE and external tail before SLOT_DONE_LABEL
    slow_tail = raw[i_slow:]
    assert slow_tail[0] == "IMAD.WIDE.U32 R10, R8, 0x100, R10"
    assert any("@P2 STG.E.64 " in x for x in slow_tail)
    assert rows[-1].get("label") == epi.SLOT_DONE_LABEL


@pytest.mark.usefixtures("multi_lane_free")
@pytest.mark.parametrize("arch, mem_desc", [("sm_120a", None), ("sm_103a", 0x358)])
def test_fast8_128bit_mode_batches_two_disjoint_banks(arch, mem_desc):
    """An explicit 128-bit width also holds on a part whose ordinary stores use a descriptor."""
    kit = dataclasses.replace(
        _fast4_kit(n_quads=4, desc_bank=None, mem_desc=mem_desc),
        p_lanes=(2, 3, 4, 5, 0, 6),
        r_stamp=36, r_timer=37,
    )
    pts = [_pt(i, f"UR{12 + i}", i) for i in range(52)]
    plan = _plan_arch(arch, 60)
    rows = epi.build_exit_block(
        kit, plan, pts, (2, 1, 1), (64, 1, 1),
        exit_word0=META_WORDS + 52, n_exits=1,
        block_start_word=META_WORDS + 54, block_end_word=META_WORDS + 56,
        timer_start_word=META_WORDS + 55, timer_end_word=META_WORDS + 57,
        skip_words=[META_WORDS + 54, META_WORDS + 55, META_WORDS + 56, META_WORDS + 57],
    )
    raw = _raw(rows)
    i_slow = next(i for i, r in enumerate(rows) if r.get("label") == epi.SLOT_SLOW_LABEL)
    fast_all = raw[:i_slow]
    assert sum("LDCU.64" in x for x in fast_all) == int(mem_desc is not None)
    assert not any(".256 " in x for x in fast_all)
    stgs128 = [x for x in fast_all if "@P6 STG.E.128 " in x]
    assert len(stgs128) == 2, stgs128
    if arch == "sm_120a":
        assert sum("MOV.64 " in x for x in fast_all) >= 20


@pytest.mark.usefixtures("multi_lane_free")
def test_fast4_arch_tiers_sm100a_sm90a_and_sm89():
    pts = [_pt(i, f"UR{12 + i}", i) for i in range(28)]
    # sm_100a / sm_103a: 4-lane STG.256, NO MOV.64
    for arch in ("sm_100a", "sm_103a"):
        rows = epi.build_exit_block(
            _fast4_kit(), _plan_arch(arch, 28), pts, (2, 1, 1), (64, 1, 1),
            exit_word0=META_WORDS + 28, n_exits=1,
            block_start_word=META_WORDS + 28, block_end_word=META_WORDS + 29,
            skip_words=[META_WORDS + 28, META_WORDS + 29])
        raw = _raw(rows)
        assert f"@P6 BRA.U.ANY `({epi.SLOT_SLOW_LABEL})" in raw
        assert any("@P6 STG.E.ENL2.256 " in x for x in raw)
        assert not any("MOV.64" in x for x in raw)
    # sm_90a: 4-lane STG.128 (0x10 stride), NO STG.256, NO MOV.64
    rows90 = epi.build_exit_block(
        _fast4_kit(desc_bank=None), _plan_arch("sm_90a", 28), pts,
        (2, 1, 1), (64, 1, 1), exit_word0=META_WORDS + 28, n_exits=1,
        block_start_word=META_WORDS + 28, block_end_word=META_WORDS + 29,
        skip_words=[META_WORDS + 28, META_WORDS + 29])
    raw90 = _raw(rows90)
    assert f"@P6 BRA.U.ANY `({epi.SLOT_SLOW_LABEL})" in raw90
    assert "IMAD.WIDE.U32 R10, R8, 0x10, R10" in raw90
    assert any("@P6 STG.E.128 " in x for x in raw90)
    assert not any(".256 " in x or "MOV.64" in x for x in raw90)
    # sm_89: no BRA.U.ANY -> stays clean single-lane
    rows89 = epi.build_exit_block(
        _fast4_kit(desc_bank=None), _plan_arch("sm_89", 28), pts,
        (2, 1, 1), (64, 1, 1), exit_word0=META_WORDS + 28, n_exits=1,
        block_start_word=META_WORDS + 28, block_end_word=META_WORDS + 29,
        skip_words=[META_WORDS + 28, META_WORDS + 29])
    assert not any("BRA.U.ANY" in x for x in _raw(rows89))


@pytest.mark.usefixtures("multi_lane_free")
def test_fast4_filtered_partial_lanes_skip_words_and_lane_varying_safety():
    kit = _fast4_kit()
    # Filtered warp with an explicit ring skip word in lane 3 (word 28): skips both fast and
    # slow paths on excluded warps, and emits a partial 3-lane chunk using ISETP.LT P6, R8, 0x3
    # hoisted BEFORE lanes 1..2 gathers so its predicate RAW latency hides!
    pts = [_pt(i, f"UR{12 + i}", i) for i in range(20)]
    plan_f = _plan_arch("sm_120a", 28, warps=WarpFilter(ctas=(0, 0)))
    rows_f = epi.build_exit_block(
        kit, plan_f, pts, (2, 1, 1), (64, 1, 1),
        exit_word0=META_WORDS + 20, n_exits=1,
        block_start_word=META_WORDS + 21, block_end_word=META_WORDS + 22,
        skip_words=[META_WORDS + 21, META_WORDS + 22, META_WORDS + 24])
    raw_f = _raw(rows_f)
    assert "VOTE.ANY R8, PT, P2" in raw_f
    assert f"@P6 BRA.U.ANY `({epi.SLOT_DONE_LABEL})" in raw_f
    i_pred = raw_f.index("ISETP.LT.U32.AND P6, PT, R8, 0x3, PT")
    i_stg = next(i for i, x in enumerate(raw_f) if i > i_pred and "@P6 STG.E." in x)
    assert i_stg - i_pred >= 6, raw_f[i_pred:i_stg + 1]

    # Non-contiguous 2-lane chunk (lane 1 skip-polluted -> lanes 0, 2 active) still uses hoisted PLOP3.
    pts_nc = [_pt(i, f"UR{12 + i}", i) for i in range(4)] + [_pt(i, f"UR{20 + i}", 12 + i) for i in range(8)]
    rows_nc = epi.build_exit_block(
        kit, _plan_arch("sm_120a", 28), pts_nc, (2, 1, 1), (64, 1, 1),
        exit_word0=META_WORDS + 24, n_exits=1,
        skip_words=[META_WORDS + 4, META_WORDS + 5, META_WORDS + 24])
    raw_nc = _raw(rows_nc)
    assert "PLOP3.LUT P6, PT, P2, P4, PT, 0xfc, 0x0" in raw_nc

    # lane_varying R-home disables multi-lane fast path safely.
    lv_pts = [PlannedPoint(
        point=Point(pid=i, kind="region", row=1, pc="0x10", lane_varying=(i == 0)),
        home=Home(storage="R" if i == 0 else "UR",
                  regs=(f"R{4 + i}" if i == 0 else f"UR{12 + i}",), slots=(i,)))
        for i in range(28)]
    rows_lv = epi.build_exit_block(
        kit, _plan_arch("sm_120a", 28), lv_pts, (2, 1, 1), (64, 1, 1),
        exit_word0=META_WORDS + 28, n_exits=1,
        block_start_word=META_WORDS + 28, block_end_word=META_WORDS + 29,
        skip_words=[META_WORDS + 28, META_WORDS + 29])
    assert not any("BRA.U.ANY" in x for x in _raw(rows_lv))


@pytest.mark.parametrize("opens, joins", [("BSSY.RECONVERGENT B0, 0x60", "BSYNC.RECONVERGENT B0"),
                                          ("NOP", "WARPSYNC.ALL")])     # no bracket around the branch
def test_a_producer_stamp_only_some_lanes_took_keeps_the_one_lane_store(opens, joins):
    """``if (lane == 0) x = a[i];`` with the load's wait after the join. The wait is on every
    lane's path, but only lane 0 read the producer's clock, and the multi-lane store would take
    the word from another lane's copy of the register."""
    def hi(stall, wr=7, wait=0):
        return (stall << 41) | (wr << 46) | (7 << 49) | (wait << 52)

    listing = [("S2R R0, SR_TID.X", hi(1, wr=0)),
               ("ISETP.NE.AND P0, PT, R0, RZ, PT", hi(13, wait=1)),
               (opens, hi(5)),
               ("@P0 BRA 0x50", hi(5)),               # every lane but 0 skips the load
               ("LDG.E R4, [R2.64]", hi(2, wr=1)),    # row 4, the producer
               (joins, hi(5)),
               ("FADD R5, R4, R4", hi(5, wait=2)),    # row 6, the wait
               ("STG.E [R2.64], R5", hi(5)),
               ("EXIT", hi(5)),
               ("BRA 0x90", hi(5))]
    function = FunctionRows("k", [t for t, _hi in listing], [h << 64 for _t, h in listing],
                            [16 * i for i in range(len(listing))], {}, regcount=16)
    facts = plan_mod.function_facts(function, arch="sm_120a")
    wait = next(p for p in plan_mod.discover_points(facts, latency="total").points if p.row == 6)
    assert wait.producer_row == 4 and not wait.lane_varying

    def planned(producer_home):
        return [PlannedPoint(
            point=wait, home_pre=Home(storage="UR", regs=("UR12",), slots=(0,)),
            home=Home(storage="UR", regs=("UR13",), slots=(1,)),
            home_prod=Home(storage=producer_home.rstrip("0123456789"), regs=(producer_home,),
                           slots=(2,)))]
    kit, plan = _fast4_kit(n_quads=2, desc_bank=None), _plan_arch("sm_120a", 28)
    assert not epi._can_fast_multi(kit, plan, planned("R30"))
    # an R2UR reads a lane that took the stamp, so every lane may store a uniform home
    assert epi._can_fast_multi(kit, plan, planned("UR30"))


@pytest.mark.parametrize("exits, options", [
    (3, {}),  # separate exit address and an early store
    (2, {"r_exit_addr": None}),  # predicate per exit
    (1, {"r_exit_clock": None, "r_stamp": None}),  # start clock needs the index register
    (2, {"r_exit_clock": None, "r_stamp": None, "r_exit_addr": None}),  # late stamp
])
def test_unfolded_stamps_address_each_warps_own_slot(exits, options, multi_lane_free):
    opts = dict(p_lanes=(2, 3, 4, 5, 0, 6), r_exit_addr=34,
                r_stamp=36, r_timer=37, r_fast_scratch=(40, 41))
    kit = _fast4_kit(**{**opts, **options})
    pts = [_pt(i, f"UR{12 + i}", i) for i in range(50)]
    rows = epi.build_exit_block(
        kit, _plan_arch("sm_120a", 60), pts, (2, 1, 1), (64, 1, 1),
        exit_word0=54, n_exits=exits, block_start_word=58, timer_start_word=59,
        block_end_word=60, timer_end_word=61, skip_words=range(58, 62))
    if not (exits == 2 and kit.r_exit_clock is None):    # the late stamp takes one lane
        assert any(multi_lane_free), "the block left the multi-lane path"
    raw = _raw(rows)
    base = next(i for i, s in enumerate(raw) if s.startswith("IMAD.WIDE.U32 R10,"))
    assert all(" STG." not in s for s in raw[:base])
    # The leading exit clock can use the scratch register. The start clock can
    # only reuse it once the slot address has consumed the warp index.
    assert "CS2R.32 R8, SR_CLOCKLO" not in raw[1:base]
    if exits == 2 and kit.r_exit_clock is None:
        # A late clock must still be stored when all lanes are active.
        assert "MOV R8, UR11" in raw
        assert all("BRA.U.ANY" not in s for s in raw)


def test_a_work_first_yield_keeps_the_ring_address_loads_barrier(multi_lane_free):
    """A global ring's head words put an LDC among the gathers. The work-first yield writes a
    pinned control with no barrier, so it has to land on a move and not on that load."""
    sr = SmemRingPlan(bytes=256, batch_words=4, sb=5, ur_p=40, ur_base=42, ur_a=44, ur_w=46,
                      ur_t=47, r_setup=30, regs=(), ring0=0, shmem=0, shmem_ring=0,
                      static_bytes=0, alloc=0, storage="global", count=8, buf_lo_slot=9)
    plan = _plan_arch("sm_100a", 12)
    rows = epi.build_exit_block(
        _fast4_kit(n_quads=2, desc_bank=None, r_stamp=14, r_timer=15), plan,
        [_pt(0, "UR30", 0), _pt(1, "UR31", 1)], (1, 1, 1), (32, 1, 1), exit_word0=6, n_exits=1,
        extra_words=[(3, "UR19"), *sr.head_words(plan.param_slot)], smem_ring=sr,
        skip_words=range(8, 12), exit_yield="work-first", block_start_word=8,
        timer_start_word=9, block_end_word=10, timer_end_word=11)
    assert any(multi_lane_free), "the block left the multi-lane path"
    loads = [r for r in rows if "LDC R" in r["sass"]]
    assert loads
    for r in loads:
        assert r["control"] is None or r["control"]["wr_barrier"] < 6, r


@pytest.mark.usefixtures("multi_lane_free")
def test_the_exit_block_leaves_the_words_direct_capture_stored():
    """Direct capture stored words 4 and 5 while the kernel ran. No exit store may put a zero
    there, from the multi-lane block (lane 1 owns words 4..7) or from the one-lane one."""
    kit = _fast4_kit(n_quads=2, desc_bank=None, r_stamp=14, r_timer=15)
    points = [PlannedPoint(point=Point(pid=i, kind=kind, row=i, pc=hex(16 * i)),
                           home=Home(storage=STORAGE_STORE, regs=("R0",), slots=(i,)))
              for i, kind in enumerate(("entry", "region"))]
    raw = _raw(epi.build_exit_block(
        kit, _plan_arch("sm_120a", 12), points, (1, 1, 1), (32, 1, 1), exit_word0=6, n_exits=1,
        extra_words=[(3, "UR19")], skip_words=range(8, 12), block_start_word=8,
        timer_start_word=9, block_end_word=10, timer_end_word=11))
    # the multi-lane store takes lanes 0 and 2 and leaves lane 1 out
    assert "PLOP3.LUT P6, PT, P2, P4, PT, 0xfc, 0x0" in raw, raw
    assert not any(s.startswith("ISETP.LT.U32.AND P6,") for s in raw), raw
    # the elected lane's own stores, on both paths, go around the two words
    elected = [re.match(r"@P2 STG\.E(?:\.(\d+))? \[R10\.64\+(0x\w+)\]", s) for s in raw]
    stored = [set(range(first, first + int(m[1] or 32) // 32)) for m in elected if m
              for first in [(int(m[2], 16) - epi.FILE_HEADER) // 4]]
    assert {6, 7} <= set().union(*stored) and not {4, 5} & set().union(*stored), raw


@pytest.mark.parametrize("options, homes, start, slots", [
    (dict(p_lanes=(2, 3, 4, 5, 0, 6), r_fast_scratch=(40, 41)),
     [f"UR{12 + i}" for i in range(50)], 58, 60),
    (dict(n_quads=2, desc_bank=None, p2=None, p3=None),
     [f"R{24 + i}" for i in range(12)], 18, 20),
])
def test_a_kit_without_a_uniform_exit_clock_never_names_one(options, homes, start, slots,
                                                            multi_lane_free):
    """The driver leaves ur_clk out when its free URs only just cover the block's setup, and the
    exit clock then stays in an R. The start stamp has to be stored without that UR."""
    rows = epi.build_exit_block(
        _fast4_kit(ur_clk=None, **options), _plan_arch("sm_120a", slots),
        [_pt(i, reg, i) for i, reg in enumerate(homes)], (2, 1, 1), (64, 1, 1),
        exit_word0=META_WORDS + len(homes), n_exits=1, block_start_word=start,
        timer_start_word=start + 1, block_end_word=start + 2, timer_end_word=start + 3,
        skip_words=range(start, start + 4))
    assert any(multi_lane_free), "the block left the multi-lane path"
    raw = _raw(rows)
    assert not any("None" in s for s in raw), raw
    # the exit, start and end clocks are all still read
    assert sum(s.startswith("CS2R.32 ") and s.endswith(", SR_CLOCKLO") for s in raw) >= 3, raw


def _elected_copy_kit(source):
    """A kit too short of registers for the ring's copy by every lane, so one lane copies it."""
    if source == "by_hand":
        return _fast4_kit(n_quads=2, desc_bank=None, r_stamp=36, r_timer=37,
                          r_fast_scratch=(40, 41))
    # The driver's kit for a register-tight kernel: its last stores still read R16..R23, and
    # R12, R36, R37 and R40 are the only other free registers.
    kit = exitkit._shard_kit(
        dataclasses.replace(KIT, r_rank=None, r_aux=None),
        ([12, *range(16, 24), 36, 37, 40], list(range(40, 48)), [2, 3, 4, 5, 6]),
        set(), [], 0, arch="sm_120a", desc_bank=None, ring_copy=True, n_exits=1,
        held_user=frozenset(range(16, 24)))
    assert kit.r_spare == () and (kit.r_stamp, kit.r_timer) == (36, 37)
    return dataclasses.replace(kit, address_bias=epi.FILE_HEADER)


def _assert_copy_base_is_the_warps_slot(rows, plan):
    """The copy stores through UR2, and R10 is the same base pointer in every warp until the warp
    stride is added to it, so the move to UR2 must come after that."""
    raw = _raw(rows)
    assert any(" LDS" in s for s in raw)
    assert any(" STG.E.128 [R8.U32+UR2" in s for s in raw), raw
    moved = raw.index("R2UR UR2, R10")
    # the warp index is in the scratch or straight in meta word 3, and it is the global one,
    # computed from both the CTA id and the thread index
    w = next(n for n, s in enumerate(raw[:moved]) if s.startswith("IMAD.WIDE.U32 R10, R")
             and s.endswith(f", {hex(4 * plan.words_per_warp)}, R10"))
    idx = raw[w].split(", ")[1]
    for special in ("SR_CTAID.X", "SR_TID.X"):
        assert _computed_from(raw, w, idx, special), (idx, special, raw)


def _last_writer(raw, n, reg):
    """The row before ``n`` that last wrote ``reg``, or None (a guarded row proves nothing)."""
    for k in range(n - 1, -1, -1):
        guard = re.match(r"@(!?U?P\w+) ", raw[k])
        dst = raw[k][guard.end() if guard else 0:].partition(" ")[2].split(", ")[0]
        if dst == reg:
            return k if guard is None or guard[1] in ("PT", "UPT") else None
    return None


def _computed_from(raw, n, reg, special, steps=6):
    """Whether ``reg``, as row ``n`` reads it, was computed from the special register
    ``special`` within ``steps`` steps back through the rows that wrote its sources. A warp
    index needs both the CTA id (without it, as in `LEA.HI R19, R8, RZ, RZ, 0x1b`, every CTA
    numbers its warps alike) and the thread index (without it, every warp of a CTA shares one
    slot). It shows that each feeds the index, not that they are scaled right."""
    k = _last_writer(raw, n, reg)
    if k is None:
        return False
    src = raw[k].partition(", ")[2].split(", ")
    return (any(special in s for s in src)
            or steps > 0 and any(_computed_from(raw, k, m[1], special, steps - 1)
                                 for m in (re.match(r"[-|]*(U?R\d+)", s) for s in src) if m))


@pytest.mark.parametrize("source", ["by_hand", "driver"])
def test_the_elected_lanes_ring_copy_goes_to_the_warps_own_slot(source):
    start, words = 32, 128
    ring = SmemRingPlan(
        bytes=4 * words, batch_words=4, sb=3, ur_p=48, ur_base=49, ur_a=50, ur_w=51, ur_t=52,
        r_setup=60, regs=(52, 53, 54, 55), ring0=0x400, shmem=0, shmem_ring=1024,
        static_bytes=0, alloc=2048, batches=[], start=start, count=start + words)
    plan = _plan_arch("sm_120a", 164)
    own = range(META_WORDS + 26, META_WORDS + 30)
    rows = epi.build_exit_block(
        _elected_copy_kit(source), plan, [_pt(i, f"UR{12 + i}", i) for i in range(24)],
        (2, 1, 1), (64, 1, 1), exit_word0=META_WORDS + 24, n_exits=1,
        block_start_word=own[0], timer_start_word=own[1],
        block_end_word=own[2], timer_end_word=own[3], extra_words=ring.head_words(),
        skip_words=[*own, *range(META_WORDS + start, META_WORDS + start + words)],
        smem_ring=ring)
    assert ring.copy_mode == "single"
    _assert_copy_base_is_the_warps_slot(rows, plan)


def test_the_elected_lanes_ring_copy_beside_r_homes_goes_to_the_warps_own_slot():
    homes = frozenset(range(16, 24))
    base = dataclasses.replace(KIT, r_rank=None, r_aux=None, address_bias=epi.FILE_HEADER)
    kit = exitkit._shard_kit(
        base, ([8, 10, 11, 12, 14, 15, *sorted(homes), 25], [], [2, 3, 4, 5, 6]), set(), [], 0,
        arch="sm_120a", desc_bank=None, ring_copy=True, home_regs=homes, n_exits=1)
    ring = SmemRingPlan(
        bytes=256, batch_words=4, sb=5, ur_p=20, ur_base=21, ur_a=22, ur_w=23, ur_t=24,
        r_setup=30, regs=(), ring0=0, shmem=0, shmem_ring=256, static_bytes=0, alloc=256,
        start=20, count=84)
    plan = _plan_arch("sm_120a", 92)
    regs = [f"UR{30 + i}" for i in range(4)] + [f"R{r}" for r in sorted(homes)]
    rows = epi.build_exit_block(
        kit, plan, [_pt(i, r, i) for i, r in enumerate(regs)], (2,), (32,), exit_word0=16,
        n_exits=1, extra_words=ring.head_words() + [(13, "UR19")], smem_ring=ring,
        skip_words=[*range(18, 22), *range(24, 88)], block_start_word=18, timer_start_word=19,
        block_end_word=20, timer_end_word=21)
    _assert_copy_base_is_the_warps_slot(rows, plan)


@pytest.mark.parametrize("first", [(0, 2), (0, 3), (0, 1, 3)])
def test_sparse_store_does_not_retarget_another_banks_gathers(first):
    kit = _fast4_kit(n_quads=2, desc_bank=None, p_lanes=(2, 3, 4, 5, 0, 6))
    plan = _plan_arch("sm_120a", 60)
    # The first chunk has holes. The second needs all eight lanes. Each UR
    # holds one distinct source word, so its destination fixes the gather lane.
    words = [w for w in range(4, 64) if w // 4 in first or w >= 32]
    sources = {f"UR{12 + i}": w for i, w in enumerate(words)}
    points = [_pt(i, r, w - 4) for i, (r, w) in enumerate(sources.items())]
    rows = epi.slot_store_rows(kit, plan, points, exit_word0=64, n_exits=0,
                               meta_pre=epi.meta_bank(kit, points))
    lanes, seen = {kit.p: 0}, set()
    for row in rows:
        if row.get("label") == epi.SLOT_SLOW_LABEL:
            break
        s = row["sass"]
        eq = re.match(r"ISETP\.EQ\.U32\.AND P(\d+), PT, R\d+, (0x\w+), PT", s)
        if eq:
            lanes[int(eq[1])] = int(eq[2], 16)
        read = re.fullmatch(r"@P(\d+) (?:MOV(?:\.64)?|IMAD\.U32) .*, UR(\d+)", s)
        if read:
            for i in range(2 if "MOV.64" in s else 1):
                w = sources[f"UR{int(read[2]) + i}"]
                assert lanes[int(read[1])] == w // 4 % 8, (w, s, lanes)
                seen.add(w)
    assert seen == set(words)


def test_changing_the_mov64_tail_changes_the_build_key(monkeypatch):
    from lineinfo_split.ktime import memo
    before = memo._module_switches()
    monkeypatch.setattr(epi, "MOV64_STG256_TAIL", epi.MOV64_STG256_TAIL + 1)
    assert memo._module_switches() != before


def test_fast_exit_8lane_flag_is_registered_in_memo_switches():
    from lineinfo_split.ktime import memo
    sw = memo._module_switches()
    assert "epilogue.FAST_EXIT_8LANE" in sw
    assert sw["epilogue.FAST_EXIT_8LANE"] is epi.FAST_EXIT_8LANE


def test_verify_entry_timer_fixed_accepts_predicated_and_mov64_gathers():
    from lineinfo_split.ktime import verify
    # Odd UR (UR79) read via predicated MOV.64 R16, UR78 (fast path) + MOV.64 R16, UR78 (slow)
    texts = [
        "CS2R.32 R36, SR_CLOCKLO",
        "CS2R.32 R20, SR_GLOBALTIMERLO",
        "R2UR UR79, R20",
        "MOV R1, c[0x0][0x28]",
        "@P2 MOV.64 R16, UR78",
        "MOV.64 R16, UR78",
        "EXIT",
    ]
    c = [[1, 1, 7, 7, 0]] * len(texts)
    assert verify.verify_entry_timer_fixed(texts, c, "UR79", "R36",
                                           scratch="R20", readers=2) == 4
    # Even UR (UR78) read via predicated MOV and MOV.64
    texts_even = [
        "CS2R.32 R36, SR_CLOCKLO",
        "CS2R.32 R20, SR_GLOBALTIMERLO",
        "R2UR UR78, R20",
        "MOV R1, c[0x0][0x28]",
        "@P3 MOV.64 R20, UR78",
        "MOV R16, UR78",
        "EXIT",
    ]
    assert verify.verify_entry_timer_fixed(texts_even, c, "UR78", "R36",
                                           scratch="R20", readers=2) == 4
    # Wrong reader count or non-gather clobber still refuses
    with pytest.raises(KtimeError):
        verify.verify_entry_timer_fixed(texts_even, c, "UR78", "R36",
                                        scratch="R20", readers=1)
    clob = texts_even[:4] + ["UMOV UR78, 0x0"] + texts_even[5:]
    with pytest.raises(KtimeError):
        verify.verify_entry_timer_fixed(clob, c, "UR78", "R36",
                                        scratch="R20", readers=2)


@pytest.mark.corpus
@pytest.mark.usefixtures("multi_lane_free")
@pytest.mark.parametrize("arch", ("sm_89", "sm_90a", "sm_100a", "sm_103a", "sm_120a"))
def test_fast4_end_to_end_real_cubin_build_and_schedule(arch, tmp_path):
    """End-to-end nvcc -> driver.build_instrumented (cuda-edit + sass_sched + nvdisasm +
    identity gate + verify_entry_timer_fixed) across sm_89..sm_120a on a multi-point kernel."""
    import shutil
    import subprocess
    from rsi_core import cudaparsers_native
    if shutil.which("nvcc") is None:
        pytest.skip("the build compiles a real kernel, which needs nvcc")
    try:
        cudaparsers_native.library()
    except cudaparsers_native.NativeLibraryError:
        pytest.skip("the build rewrites the cubin with the native library, which make native-libs builds")
    from lineinfo_split.ktime import driver, plan
    src = """
extern "C" __global__ void k_many_loads(const int *a, int *out) {
    int idx = threadIdx.x + blockIdx.x * blockDim.x;
    #pragma unroll
    for (int k = 0; k < 24; ++k) {
        idx = a[idx];
    }
    out[threadIdx.x + blockIdx.x * blockDim.x] = idx;
}
"""
    cu = tmp_path / f"k_many_{arch}.cu"
    cubin_path = tmp_path / f"k_many_{arch}.cubin"
    cu.write_text(src)
    subprocess.run(["nvcc", "-cubin", f"-arch={arch}", str(cu), "-o", str(cubin_path)],
                   check=True, capture_output=True, text=True)
    cubin = cubin_path.read_bytes()
    b = driver.build_instrumented(
        cubin, "k_many_loads", grid=(2, 1, 1), block=(64, 1, 1), arch=arch,
        workdir=str(tmp_path / f"build_{arch}"), duration=False,
        capture_mode="detailed", register_mode="lower-occupancy", quick=True)
    fr = plan.function_rows(b.shards[0].cubin, "k_many_loads")
    texts = fr.texts
    if arch == "sm_89":
        assert not any("BRA.U.ANY" in t for t in texts)
    else:
        assert any("BRA.U.ANY" in t for t in texts), (arch, texts[-60:])
        if arch == "sm_90a":
            assert not any(".256 " in t or "MOV.64 " in t for t in texts)
        elif arch in ("sm_100a", "sm_103a"):
            assert any(".256 " in t for t in texts), (arch, texts[-60:])
            assert not any("MOV.64 " in t for t in texts)
        elif arch == "sm_120a":
            assert any("MOV.64 " in t for t in texts), (arch, texts[-60:])
            # Also verify store_width="256" combines STG.256 + MOV.64 cleanly through sass_sched.
            b256 = driver.build_instrumented(
                cubin, "k_many_loads", grid=(2, 1, 1), block=(64, 1, 1), arch=arch,
                workdir=str(tmp_path / f"build_{arch}_256"), duration=False,
                store_width="256", capture_mode="detailed",
                register_mode="lower-occupancy", quick=True)
            t256 = plan.function_rows(b256.shards[0].cubin, "k_many_loads").texts
            assert any("BRA.U.ANY" in t for t in t256)
            assert any(".256 " in t for t in t256), t256[-60:]
            assert any("MOV.64 " in t for t in t256), t256[-60:]


def test_v3_fast_scratch_enables_hoisted_setup_on_single_bank_and_wave_b_reload():
    """On a 1-bank kit with r_fast_scratch (like sgemm_tiled), v3 enables hoisted_setup (no
    S2R SR_LANEID, hoisted VOTE, no MOV R_tmp, R_lane), orders Wave B as (4, 7, 5, 6), and
    incrementally reloads Wave A predicates (P1..P3) during Wave B for Batch 1."""
    kit = dataclasses.replace(
        _fast4_kit(n_quads=1, desc_bank=None),
        p_lanes=(2, 3, 4, 5, 0, 6),  # p0=2, p1=3, p2=4, p3=5, p4=0, p_store=6
        r_fast_scratch=(30, 31),
        r_stamp=36, r_timer=37,
    )
    pts = [_pt(i, f"UR{12 + i}", i) for i in range(44)]  # words 4..47 (2 batches of 8-lane .128)
    plan = _plan_arch("sm_120a", 52)
    rows = epi.build_exit_block(
        kit, plan, pts, (4, 4, 1), (16, 16, 1),
        exit_word0=META_WORDS + 44, n_exits=1,
        block_start_word=META_WORDS + 46, block_end_word=META_WORDS + 48,
        timer_start_word=META_WORDS + 47, timer_end_word=META_WORDS + 49,
        skip_words=[META_WORDS + 46, META_WORDS + 47, META_WORDS + 48, META_WORDS + 49],
    )
    raw = _raw(rows)
    i_slow = next(i for i, r in enumerate(rows) if r.get("label") == epi.SLOT_SLOW_LABEL)
    fast = raw[:i_slow]
    # Hoisted setup active on 1-bank kit: no S2R SR_LANEID, no MOV R8, R30 copy
    assert not any("SR_LANEID" in x for x in fast)
    assert any("LOP3.LUT R30, R8, 0x1f" in x for x in fast)
    assert not any(x == "MOV R8, R30" for x in fast)
    # IMAD comes BEFORE setup ISETPs (hides S04 -> S01)
    i_bra = fast.index(f"@P6 BRA.U.ANY `({epi.SLOT_SLOW_LABEL})")
    assert fast[i_bra + 1].startswith("IMAD R8, R8, ")
    assert fast[i_bra + 2] == "ISETP.EQ.U32.AND P3, PT, R30, 0x1, PT"
    # Wave B order (4, 7, 5, 6): lane 7 (@P0) precedes lane 5 (@P4) and lane 6 (@P5)
    i_wb_start = fast.index("ISETP.EQ.U32.AND P5, PT, R30, 0x6, PT") + 1
    i_stg0 = next(i for i, x in enumerate(fast) if "@P6 STG.E.128 " in x)
    wb_slice = fast[i_wb_start:i_stg0]
    i_l7 = next(i for i, x in enumerate(wb_slice) if x.startswith("@P0 MOV"))
    i_l5 = next(i for i, x in enumerate(wb_slice) if x.startswith("@P4 MOV"))
    i_l6 = next(i for i, x in enumerate(wb_slice) if x.startswith("@P5 MOV"))
    assert i_l7 < i_l5 < i_l6
    # Incremental Wave B -> Wave A reloads happen BEFORE first STG (zero Batch-1 ISETP burst!)
    assert "ISETP.EQ.U32.AND P3, PT, R30, 0x1, PT" in wb_slice
    assert "ISETP.EQ.U32.AND P4, PT, R30, 0x2, PT" in wb_slice
    assert "ISETP.EQ.U32.AND P5, PT, R30, 0x3, PT" in wb_slice


@pytest.mark.usefixtures("multi_lane_free")
def test_v3_hoisted_ldcu_no_dead_isetp_and_skipped_inline_tail_zeroing():
    """v3 hoists LDCU.64 once ahead of BRA.U.ANY, omits dead ISETPs for inactive lanes and
    duplicate ISETP.LT, and skips redundant RZ moves for inline_tail_words overwritten by
    same-lane STG.E.64."""
    kit = dataclasses.replace(
        _fast4_kit(n_quads=4),
        p_lanes=(2, 3, 4, 5, 0, 6),  # p0=2, p1=3, p2=4, p3=5, p4=0, p_store=6
        r_fast_scratch=(30, 31),
        r_exit_addr=34,
        r_stamp=36, r_timer=37,
    )
    # 48-word slot -> 8-lane .256 uses lanes 0..5 only (lanes 6, 7 inactive); inline tail at words 44, 45 (lane 5)
    pts = [_pt(i, f"UR{12 + i}", i) for i in range(36)]  # words 4..39
    plan = _plan_arch("sm_120a", 44)
    rows = epi.build_exit_block(
        kit, plan, pts, (8, 1, 1), (256, 1, 1),
        exit_word0=META_WORDS + 36, n_exits=2,
        block_start_word=META_WORDS + 38, block_end_word=META_WORDS + 40,
        timer_start_word=META_WORDS + 39, timer_end_word=META_WORDS + 41,
        skip_words=[META_WORDS + 38, META_WORDS + 39, META_WORDS + 40, META_WORDS + 41],
    )
    raw = _raw(rows)
    i_slow = next(i for i, r in enumerate(rows) if r.get("label") == epi.SLOT_SLOW_LABEL)
    fast = raw[:i_slow]
    i_bra = fast.index(f"@P6 BRA.U.ANY `({epi.SLOT_SLOW_LABEL})")
    # LDCU.64 hoisted once into _slot_rows_r before block_start CS2R and BRA.U.ANY
    ldcus = [i for i, x in enumerate(fast) if x.startswith(f"LDCU.64 UR{kit.ur_base},")]
    assert len(ldcus) == 1 and ldcus[0] < i_bra
    i_blk_start = fast.index("CS2R.32 R36, SR_CLOCKLO")
    assert ldcus[0] < i_blk_start
    # Single ISETP.LT P6, ..., 0x6 directly (no dead 0x8 followed by 0x6)
    lts = [x for x in fast[i_bra:] if "ISETP.LT.U32.AND P6," in x]
    assert lts == ["ISETP.LT.U32.AND P6, PT, R30, 0x6, PT"], lts
    # No dead Wave B ISETPs for inactive lanes 6 or 7
    assert not any(x.endswith(", 0x6, PT") and "ISETP.EQ" in x for x in fast)
    assert not any(x.endswith(", 0x7, PT") and "ISETP.EQ" in x for x in fast)
    # Inline tail words 44, 45 (regs bk[1]+0, bk[1]+1) are NOT zeroed before STG.256 on lane 5 (@P4)
    i_wb5 = fast.index("ISETP.EQ.U32.AND P4, PT, R30, 0x5, PT")
    i_stg256 = next(i for i, x in enumerate(fast) if "@P6 STG.E.ENL2.256 " in x)
    lane5_rz = [x for x in fast[i_wb5:i_stg256] if x.startswith("@P4 ") and x.endswith(", RZ")]
    # Only words 46, 47 (2 regs) get RZ, not words 44..47 (4 regs)
    assert len(lane5_rz) == 2, lane5_rz


@pytest.mark.usefixtures("multi_lane_free")
def test_slot_store_rows_allow_fast_multi_false_keeps_single_lane_cost():
    """allow_fast_multi=False forces the 1-lane path (used by exitkit._capacity_movs so
    in-place R-home declarations outrank UR-spilled declarations on the same occupancy plateau)."""
    kit = _fast4_kit(n_quads=4)
    pts = [_pt(i, f"UR{12 + i}", i) for i in range(28)]
    plan = _plan_arch("sm_120a", 28)
    rows_fast = epi.slot_store_rows(kit, plan, pts, exit_word0=META_WORDS + 28, n_exits=1)
    rows_1lane = epi.slot_store_rows(kit, plan, pts, exit_word0=META_WORDS + 28, n_exits=1,
                                     allow_fast_multi=False)
    assert any("BRA.U.ANY" in r["sass"] for r in rows_fast)
    assert not any("BRA.U.ANY" in r["sass"] for r in rows_1lane)
