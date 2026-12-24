"""The Apple M3's two cores, part by part, for write_mac.py: what each number measure.py found is a number of, and who published another."""
from write_mac import A17, FIRESTORM, FLOP, ICESTORM, M1, M1_HISTORY, M1_SMALL, says

CORES = [{"id": "p", "name": "Performance core", "about": "Four in this chip. Out of order, nine places a cycle."}, {"id": "e", "name": "Efficiency core", "about": "Four in this chip. Out of order too, five places a cycle."}]
ABOUT = ("Apple publishes almost nothing about what is inside its cores. The measured values were found by timing on this Mac, without admin rights; the others are from people who measured an M1 or an A17 Pro, whose cores are an earlier "
         "and the same generation.")
NOTES = ["Every measured size is where one curve bends, and the curve is kept beside it. A size is what limits a run of one kind of instruction; what the queue is really called inside, only Apple knows.",
         "A bend can be off by the few places that the two chains of the experiment take themselves. The spread says how many."]
RESULTS = ["int", "shift", "flags", "select", "mul", "madd", "div", "bits", "crc", "load", "atomic", "from_fp", "move", "constant", "zero"]
VECTORS = ["fadd", "fmul", "fma", "simd", "fcvt", "fdiv", "fsqrt", "to_fp", "crypto"]
NEAR = "Counted between two chains, so it is exact to about two."


def cases(c, rows):
    return [{"text": t, "says": s, "kind": k, "source": src, **({"note": n} if n else {})} for t, s, k, src, n in rows]


def why(what):
    return {"value": None, "unit": "", "kind": "unknown", "source": "nothing found", "note": what}


def front(c, big):
    late = c.points("guess_late")
    lost = {k: (late[f"random, {k} adds"][1] - late[f"steady, {k} adds"][1]) / .5 for k in (0, 2, 4, 8)}
    c.part("guess", "front", "Branch predictor", "predictor", "Says which way each branch will go, long before it is worked out.", extra=["guess_late", "guess_chain", "pattern", "learn_1", "learn_256"],
           latency={"value": 10 if big else 12, "unit": "cycles from a wrongly guessed branch to the right instructions", "kind": "modelled", "source": "python3 core/guess_fit.py", "when": c.got("guess_late")["when"], "on": c.on,
                    "note": "Counted from where the branch is worked out: the value with which core/model.py comes nearest to eight measured loops whose branch follows a random bit that never repeats. "
                            + ("All eight come within 0.7 cycles a turn." if big else "They come within 2.2 cycles a turn, too quick where many instructions stand before the branch.") + " What a wrong guess costs in all is more, as the branch waits for its data first.",
                    "others": [c.m(round(lost[0], 1), "cycles lost in all", "guess_late", (round(lost[0], 1), round(lost[8], 1)), f"With one shift between the random number and the branch. With 2 more instructions in a chain it is {lost[2]:.1f}, with 8 more {lost[8]:.1f}.", curve=None),
                               *([c.atlas(15.7, "cycles lost in all", (15.7, 15.7), "In the CPU profiler's loop. It lies between the ones measured here.")] if big else [])]},
           size=c.m(98304 if big else 12288, "random outcomes learned", "learn_16", (98304, 131072) if big else (12288, 16384),
                    "The longest random pattern that comes again and again and is still guessed right, by 16 branches that take it in turn. " + (
                        "One branch alone gets worse past 32,768, and 256 branches past 49,152." if big else "One branch alone gets worse past 2,048, and 256 branches past 16,384.") + " Past the end it fades: twice as many are still guessed better than by chance.",
                    [c.m(65536 if big else 4096, "random outcomes learned", "pattern", (65536, 131072) if big else (4096, 65536), "The same in steps of two, on another day." + ("" if big else " It varied from run to run."), curve=None)], curve=c.curve("learn_16")))
    c.part("history", "front", "Branch history", "table", "The jumps made last, by which the predictor tells one passing of a branch from another. A branch that doesn't jump leaves nothing in it.",
           size=c.m(112 if big else 56, "jumps back", "far_near", (112, 116) if big else (56, 60),
                    f"A branch goes the way an earlier one went, on a random bit. With {112 if big else 56} jumps between them it is guessed right, with {116 if big else 60} it isn't."
                    + (" At 124 it came out half as bad, once." if big else "") + " Up to 3,072 branches between them that don't jump leave it guessed right (far_passed).",
                    [says(M1_HISTORY if big else M1_SMALL, 100 if big else 60, "jumps back")], curve=None), extra=["far_near", "far_taken", "far_passed"])
    if big:
        c.part("change", "front", "Branch that changes its way", "rule", "A branch that has lately gone the other way is followed later, even when it is guessed right. Perhaps a first quick guess has to be corrected; only Apple knows.",
               size=c.m(10, "turns after a change", "turning", (8, 12), "One loop with one jump a turn, whichever way its branch goes. Changing every 10, 12, 16 or 24 turns costs 9.6 to 10.6 cycles a change, and every turn 1 cycle.", curve=c.curve("turning")),
               latency=c.m(1, "cycles later", "turning", (1, 1.5), "2.01 cycles a turn when it changes every turn, against 1.01 when it never does. Changing every 4 to 6 turns costs up to half a cycle a turn more than that, which the model leaves out."), extra=["turning_random"])
    c.part("jump", "front", "Taken jumps", "rule", "How often the front end can go somewhere else.", takes=["jump"], width=c.m(1, "a cycle", "jumps_4", (.98, 1.0), "", [says(FIRESTORM if big else ICESTORM, 1, "a cycle")]),
           note="Decoding goes on across the jump: a loop of 9 takes one cycle and one of 11 takes 11/9 on a performance core." if big else "Decoding goes on across the jump.")
    c.part("next", "front", "Next-jump tables", "table", "Remembers where jumps go, so that the next group can be fetched at once. It covers so much code, and not so many jumps.",
           size=c.m(4, "KB of code, one cycle a jump", "jumps_4", (4, 5) if big else (4, 5), "1,024 jumps 4 bytes apart, 512 at 8 bytes and 256 at 16 all fit, and no more: the same 4 KB each time." if big else "1,024 jumps 4 bytes apart and 512 at 8 bytes fit, and no more.",
                    [says(M1, 1024, "jumps")] if big else [], curve=c.curve("jumps_4")),
           latency=c.m(2 if big else 3, "cycles a jump past that", "jumps_16", (2, 3), "Two cycles up to about 12 KB of code and three after it, until the instruction cache is full." if big else "Three cycles, until the instruction cache is full."),
           extra=[f"jumps_{n}" for n in (8, 16, 32, 64)])
    c.part("returns", "front", "Return stack", "table", "Remembers where each call came from.", size=c.m(50 if big else 32, "calls", "calls", (50, 50) if big else (32, 32), f"Calls {49 if big else 31} deep below the first are quick and one more isn't.", [says(M1, 50 if big else 32, "calls")], curve=c.curve("calls")))
    c.part("itlb", "front", "Instruction TLB", "table", "Remembers where pages of code are in memory.", size=c.m(192, "pages of 16 KB", "code_pages", (184, 200) if big else (176, 208), "One jump in each page.", [says(M1, 192 if big else 128, "pages")], curve=c.curve("code_pages")))
    c.part("icache", "front", "Instruction cache", "table", "Keeps the code used last.", size={"value": 192 if big else 128, "unit": "KB", "kind": "documented", "source": f"sysctl hw.perflevel{0 if big else 1}.l1icachesize",
           "others": [c.m(176 if big else 128, "KB still at full speed", "code_size", (160, 192) if big else (96, 160), "Straight no-ops.", curve=c.curve("code_size"))]})
    c.part("fetch", "front", "Fetch", "width", "Brings instructions in from the cache, ahead of decoding.", next=["line"],
           width=c.m(16 if big else 8, "instructions", "loop_size", (16, 16) if big else (8, 8), "A loop of 17 takes 2.01 cycles and not 17/9: it has to be fetched in two goes. One of 16 takes 16/9." if big else "A loop of 9 takes two cycles: it has to be fetched in two goes.", [says(M1, 16 if big else 8, "instructions")], curve=c.curve("loop_size")))
    c.part("line", "front", "Fetched, not decoded", "queue", "Lets fetching run ahead, so that a jump leaves no hole.", next=["decode"], held=["fetched", "decoded"], takes=["all"], size=why("Nobody seems to have measured it, and none of the curves here shows it."))
    n, s = c.rate("nop")
    c.part("decode", "front", "Decode", "width", "Finds out what each instruction is and where its places are. The narrowest part of the core, so its places are what is counted.", next=["join", "remove", "rob"],
           width=c.m(9 if big else 5, "instructions", "rates", (round(s[0], 2), 9.0 if big else 5.0), f"{n:.2f} no-ops a cycle in a long loop. It must be a whole number.", [says(A17, 9, "instructions")] if big else []))
    if big:
        c.parts[-1].update(whole=True, jumps={"value": 2, "unit": "taken jumps", "kind": "modelled", "source": "python3 core/measure.py show hand_short", "when": c.got("hand_short")["when"], "on": c.on,
                                              "note": "How many jumps one group of nine can run across. A counter in memory that has fallen behind takes 4.0 and 3.0 cycles a turn in loops of 4 and 5: the model gives that with two, and 5.7 and 5.0 without a limit."},
                           note="The nine enter the next stage together or not at all: with the window full, a store and its load still meet in one cycle as often as they do in groups of nine (python3 core/measure.py show hand_rule). "
                                            "So a queue may be up to eight places bigger than its curve shows.")


def performance(c):
    front(c, True)
    c.part("value", "front", "Load value predictor", "predictor", "Guesses that a load gives the same value as every time before, so what needs it can start at once.",
           size=says(FLOP, 72, "loads remembered"), latency=c.m(.35, "cycles for a load that always gives 0", "chains", (.35, .35), "Four without it."),
           cases=cases(c, [("1, 2 or 4 bytes, always the same", "removed", "documented", FLOP[1], "After about 250 times."), ("8 bytes, always 0", "removed", "measured", "python3 core/measure.py show chains", "0.35 cycles a load in a chain."),
                           ("8 bytes, another value", "kept", "documented", FLOP[1], "")]), note="The model leaves it out, as it can't know what a load will give.")
    show = "python3 core/measure.py show "
    pair, end = c.points("full"), c.points("loop_end")
    ends = lambda a, b: f"A loop of 13: {end[a + ', 13'][1]:.2f} cycles with the two beside each other (12/9), {end[b + ', 13'][1]:.2f} with a no-op between them (13/9). The pair takes one place at decode."  # noqa: E731
    c.part("join", "middle", "Two that go as one", "rule", "Some pairs side by side are one piece of work, and take one place if they end in a jump.", saves="unit", cases=cases(c, [
        ("aese + aesmc", "joined", "measured", show + "chains", "2.66 cycles for both in a chain, as for one."), ("aese + eor", "joined", "measured", show + "joins", "2.35 cycles beside each other, 5.02 apart."),
        ("cmp + b.eq", "joined", "measured", show + "full", f"In the units: {pair['7 adds, cmp and b.ne beside'][1]:.2f} cycles beside each other, {pair['7 adds, cmp and b.ne apart'][1]:.2f} apart, with seven adds. A branch that doesn't jump still takes a place of its own at decode (joins)."),
        ("cmp + b.eq, when it jumps", "joined", "measured", show + "loop_end", ends("subs, b.ne", "subs, no-op, b.ne")), ("sub # + cbnz, when it jumps", "joined", "measured", show + "loop_end", ends("sub, cbnz", "sub, no-op, cbnz")),
        ("add + cbz", "unknown", "measured", show + "full", f"{pair['7 adds, add and cbz beside'][1]:.2f} cycles beside each other, {pair['7 adds, add and cbz apart'][1]:.2f} apart: too close to tell. Joined on an M1 (Dougall Johnson)."),
        ("mov + movk, adrp + add, mul + umulh, sdiv + msub", "kept", "measured", show + "joins", "No place saved at decode, and none is known to be joined on an M1.")]), extra=["loop_end"])
    c.part("remove", "middle", "What needs no unit", "rule", "Copies and constants that renaming alone can do. They take a place at decode and one in the retire queue.", cases=cases(c, [
        ("mov x, x", "removed", "measured", show + "rates", "8.90 a cycle, more than there are units. Two copies in a row of one value aren't both free: 1.78 cycles for the pair in a chain."),
        ("mov x, #0 to #65535", "removed", "measured", show + "rates", "8.88 a cycle. On an M1 at most two a cycle (Dougall Johnson)."), ("movi v, #0", "removed", "measured", show + "rates", ""), ("mov v, v (16 bytes)", "removed", "measured", show + "rates", ""), ("nop", "removed", "measured", show + "rates", ""),
        ("mov w, w", "kept", "measured", show + "rates", "7.91 a cycle, as an add: the upper half has to be cleared."), ("mov x, xzr", "kept", "measured", show + "rates", ""), ("eor x, x, x", "kept", "measured", show + "chains", "It still waits for x."),
        ("fmov d, d", "kept", "measured", show + "rates", ""), ("movi v, #1", "kept", "measured", show + "rates", "")]))
    c.part("hand", "middle", "A stored value read back", "rule", "A load of what a store has just written can take the stored register's name, and then costs nothing. Only if it is renamed in a later cycle than the store.",
           latency=c.m(6, "cycles more when both are renamed in one cycle", "hand_rule", (5.9, 6.1), "72 of 74 loops made to test the rule came out within 0.15 cycles of it.", curve=c.curve("hand_gap")),
           cases=cases(c, [("4, 8 or 16 bytes, the same place each turn, a later cycle", "removed", "measured", show + "hands", "Also over a 64-byte line, with an index, or by another base register."), ("the same, in one cycle", "kept", "measured", show + "hand_rule", "7 cycles from store to store, with one add."),
                           ("1 byte", "kept", "measured", show + "hands", ""), ("a pair (ldp after stp)", "kept", "measured", show + "hands", ""), ("another size than was stored", "kept", "measured", show + "hands", ""),
                           ("a place that moves each turn", "kept", "measured", show + "hands", "A sum along an array waits every time.")]), extra=["hand_wait", "hand_copies"])
    c.part("rob", "middle", "Retire queue", "queue", "Every instruction from its renaming until it leaves in order. A place holds a group.", next=["leave"], held=["renamed", "retired"], takes=["all"],
           size=c.fits("loads", "groups", 4, 3, "311 loads, a group each, and what the first chain still holds. No-ops give the same: 2,176, seven to a group.", [says(A17, 320, "groups"), says(FIRESTORM, 330, "groups")]),
           packs=c.m(7, "instructions", "nops", (6.9, 7.1), "2,176 no-ops where 311 loads fit. A load or store starts a group and a branch ends one.", [says(FIRESTORM, 7, "instructions")], curve=c.curve("nops")), extra=["stores", "groups_ls", "load_nops"])
    c.part("names", "middle", "Renames in flight", "queue", "A record of each register that got a new place, until the instruction leaves.", held=["renamed", "retired"], takes=RESULTS + VECTORS + ["fcmp"], size=c.fits("both", "renames", 0, 6, "The same for 344 integer and vector results together, which would each still have registers, and for copies, which need none (644).", [says(FIRESTORM, 623, "renames")]), extra=["moves"])
    c.part("int", "middle", "Integer registers", "queue", "One for each result still in flight.", held=["renamed", "retired"], takes=[x for x in RESULTS if x not in ("move", "zero")], file="int", size=c.fits("adds", "registers", 0, 2, NEAR, [says(M1, 362, "registers"), says(FIRESTORM, 380, "registers", "All of them, with those not free.")]),
           note="Those free for work in flight, not how many there are.", extra=["constants"])
    c.part("fp", "middle", "Vector registers", "queue", "One for each floating-point or vector result still in flight.", held=["renamed", "retired"], takes=VECTORS, file="fp", size=c.fits("vectors", "registers", 0, 2, NEAR, [says(M1, 382, "registers"), says(FIRESTORM, 432, "registers", "All of them, with those not free.")]),
           note="Those free for work in flight, not how many there are.")
    c.part("flags", "middle", "Flag registers", "queue", "One for each compare, or other setting of the flags, still in flight.", held=["renamed", "retired"], takes=["flags", "fcmp"], file="flags", size=c.fits("compares", "registers", 0, 2, NEAR, [says(M1, 123, "registers"), says(FIRESTORM, 128, "registers")]), extra=["adds_flags"])
    c.part("branches", "middle", "Branches in flight", "queue", "What it takes to come back if a guess was wrong.", held=["renamed", "retired"], takes=["branch"], size=c.fits("untaken", "branches", 0, 2, NEAR, [says(FIRESTORM, 144, "branches")]), extra=["groups"])
    c.part("loads", "middle", "Load queue", "queue", "Loads, until nothing can prove them wrong any more.", held=["issued", "done"], takes=["load"], extra=["load_queue"],
           size=queued(c, [c.atlas(142, "loads", (140, 145), "Between two loads that miss, which are in the queue too."),
                    c.fits("load_queue", "loads", 1, 2, "Where what comes after is only arithmetic. It is the 144 in the queue and the 70 that wait in front of it, in the load and store scheduler. Without a load that has no address 311 fit: one that can't be wrong any more leaves the queue before it leaves the core."),
                     says(FIRESTORM, 130, "loads")]))
    c.part("stores", "middle", "Store queue", "queue", "Stores, until they are in the cache.", held=["renamed", "done"], takes=["store"],
           extra=["store_queue"],
           size=stored(c, [c.atlas(122, "stores", (120, 125), "Behind a load that misses."), c.fits("store_queue", "stores", 0, 2, "Where what comes after is only arithmetic. Where the other 11 wait isn't known. Without a load that has no address 311 fit."), says(FIRESTORM, 60, "stores")]))
    queue = "Instructions that wait for data or a unit."
    c.part("wait_int", "back", "Integer scheduler", "queue", queue, held=["renamed", "issued"], takes=["int", "shift", "flags", "select", "mul", "madd", "div", "bits", "crc", "branch", "jump"], next=["branch", "flag", "plain", "mul", "odd"],
           size=c.fits("wait_add", "instructions", 0, 2, "Adds that all wait for one value.", [says(A17, 187, "instructions", "163, and two queues of 12 before it.")]))
    for id_, name, takes, exp, note in (("some_flag", "of those, flags and selects", ["flags", "select"], "wait_flags", "Compares. Selects give the same."), ("some_mul", "of those, multiplies", ["mul"], "wait_mul", ""), ("some_branch", "of those, branches", ["branch"], "wait_branch", ""),
                                        ("some_odd", "of those, for the one unit", ["madd", "div", "bits", "crc"], "wait_bits", "Bit-field moves. Divisions give the same. It fits one unit's own 26 places and 12 shared before them, which nothing here proves.")):
        c.part(id_, "back", name[0].upper() + name[1:], "queue", "Not every place of the scheduler can hold every kind.", within="wait_int", held=["renamed", "issued"], takes=takes, size=c.fits(exp, "instructions", 0, 1, note or "They all wait for one value."), extra=["wait_select"] if id_ == "some_flag" else ["wait_div"] if id_ == "some_odd" else [])
    many = lambda n, op, note="": c.m(n, "units", "rates", None, f"{c.rate(op)[0]:.2f} a cycle. {note}".strip())  # noqa: E731
    share = lambda x, n, note: c.m(n, "units", "full", None, f"{x}: {c.points('full')[x][1]:.2f} cycles. {note}")  # noqa: E731
    c.part("branch", "back", "Integer and branches", "unit", "Adds, compares, selects and branches.", takes=["branch", "jump", "flags", "select", "shift", "int"], count=share("3 cmp, 2 branches", 2, "So branches and flags share four units, and 1.99 branches start in a cycle."), note="Eight integer units in all: 7.91 adds a cycle, 8 for an A17 Pro (Dougall Johnson, who found 3 untaken branches a cycle on it).")
    c.part("flag", "back", "Integer with flags", "unit", "Adds, compares and selects.", takes=["flags", "select", "shift", "int"], count=many(2, "cmp", "Four units set flags, and two of them are those that take branches."), note="Which four take shifted operands isn't known: they are taken to be the ones with flags.")
    c.part("plain", "back", "Integer", "unit", "Adds, logic, plain shifts.", takes=["int"], count=many(2, "add", "All eight together."))
    c.part("mul", "back", "Integer and multiply", "unit", "The first of two that multiply.", takes=["mul", "int"], count=share("2 mul, 2 branches", 1, "So multiplies and branches share nothing."))
    c.part("odd", "back", "Integer, multiply and the rest", "unit", "The second one that multiplies, and the only one for bit-field moves, CRC, multiply-and-add and division.", takes=["div", "madd", "bits", "crc", "mul", "int"], count=share("2 mul, bfi", 1, "So the bit-field move takes one of the multipliers. CRC takes the same one. That division is here too is taken from the M1."))
    c.part("wait_mem", "back", "Load and store scheduler", "queue", queue, held=["renamed", "issued"], takes=["load", "store", "atomic", "to_fp"], next=["ld", "ldst", "st"], size=c.fits("wait_load", "instructions", 0, 1, "Loads whose address waits. Stores whose address or data waits give the same.", [says(A17, 70, "instructions", "60, and a queue of 10 before it.")]), extra=["wait_store", "wait_data"])
    c.part("ld", "back", "Load", "unit", "Loads, and values that go from integer to vector registers.", takes=["load", "to_fp"], count=many(2, "ldr x", "Three together with the shared one."))
    c.part("ldst", "back", "Load or store", "unit", "Takes either.", takes=["load", "store", "to_fp", "atomic"], count=share("2 ldr, 2 str", 1, "3.6 loads and stores a cycle, though 2.87 loads and 1.99 stores go alone: one unit takes both, as on an M1."))
    c.part("st", "back", "Store", "unit", "Stores only.", takes=["store"], count=many(1, "str x", "Two together with the shared one."))
    c.part("wait_fp", "back", "Vector scheduler", "queue", queue, held=["renamed", "issued"], takes=[x for x in VECTORS if x != "to_fp"] + ["fcmp", "from_fp"], next=["v_all", "v_cmp", "v_div"], size=c.fits("wait_fp", "instructions", 0, 1, "Vector adds that all wait for one value.", [says(A17, 174, "instructions", "160, and 14 before them.")]))
    c.part("some_div", "back", "Of those, divisions", "queue", "Not every place of the scheduler can hold every kind.", within="wait_fp", held=["renamed", "issued"], takes=["fdiv", "fsqrt"], size=c.fits("wait_fdiv", "instructions", 0, 1, "Fits the 40 places of one unit and the 14 before them that Dougall Johnson found on an A17 Pro."))
    c.part("v_all", "back", "Vector", "unit", "Adds, multiplies, shuffles, AES.", takes=["fadd", "fmul", "fma", "simd", "fcvt", "crypto"], count=many(1, "fadd", "All four together."))
    c.part("v_cmp", "back", "Vector, compares and moves out", "unit", "The same, and compares and values that go to integer registers.", takes=["fcmp", "from_fp", "fadd", "fmul", "fma", "simd", "fcvt", "crypto"], count=many(2, "fcmp", "fmov x, d the same, and they share: 1.00 cycles for one of each pair."))
    c.part("v_div", "back", "Vector and divide", "unit", "The same, and the only divider, with square roots and SHA.", takes=["fdiv", "fsqrt", "fadd", "fmul", "fma", "simd", "fcvt", "crypto"], count=many(1, "fdiv d", "A square root and a division together take 3.09 cycles, the sum of both: one unit."), note="Which of the four divides isn't known.")
    c.part("leave", "end", "Retire", "width", "Instructions leave in order, and their registers are free again.", takes=["all"],
           width={**c.m(9, "instructions", "leave_nops", (9, 9), "At least as many as come in. An isb after 2,000 finished no-ops, or 280 loads, came no later than after none, so the test that works on the efficiency core shows no limit here; why isn't known.", [says(FIRESTORM, 8, "groups")], curve=c.curve("leave_loads")), "least": True})
    ch, src = c.points("chains"), "chains"
    lat = lambda k, note="", less=0: c.m(round(ch[k][1] - less, 2), "cycles", src, (round(ch[k][2] - less, 2), round(ch[k][3] - less, 2)), note)  # noqa: E731
    rate = lambda k, others=(): c.m(round(c.rate(k)[0], 2), "a cycle", "rates", tuple(round(x, 2) for x in c.rate(k)[1]), "", others)  # noqa: E731
    costs(c, lat, rate, ch, others={}, load=c.atlas(4.0, "cycles", (4.0, 4.0), "From the first cache, one load after another."),
          hand=c.m(5.02, "cycles", "hands", (5.0, 5.2), "A counter in memory whose load and store are renamed together takes 7.02 cycles: one for the add and one for the store, which leaves this."), later=True)


def efficiency(c):
    front(c, False)
    show = "python3 core/measure.py show "
    j = c.points("joins")
    pair = lambda k: f"{j[k + ', beside'][1]:.2f} cycles beside each other, {j[k + ', apart'][1]:.2f} apart, with 16 no-ops."  # noqa: E731
    c.part("join", "middle", "Two that go as one", "rule", "Some pairs side by side take one place.", saves="place", cases=cases(c, [
        *[(k, "joined", "measured", show + "joins", pair(k)) for k in ("cmp + b.eq", "subs + b.eq", "adds + b.eq", "tst + b.eq", "add + cbz", "sub # + cbnz", "and + cbz", "aese + eor")], ("aese + aesmc", "joined", "measured", show + "chains", "3.01 cycles for both in a chain, as for one."),
        *[(k, "kept", "measured", show + "joins", pair(k)) for k in ("cmp, lsl #3 + b.eq", "ccmp + b.eq", "fcmp + b.eq", "ldr + cbz", "mov + movk", "adrp + add", "mul + umulh", "lsl + add")]]))
    c.part("remove", "middle", "What needs no unit", "rule", "Copies and constants that renaming alone can do.", cases=cases(c, [
        *[(k, "removed", "measured", show + "rates", f"{c.rate(r)[0]:.2f} a cycle, more than there are units.") for k, r in (("mov x, x", "mov x, x"), ("mov x, #0 to #65535", "mov x, #7"), ("mov x, xzr", "mov x, xzr"), ("adr, adrp", "adrp"), ("mov v, v (16 bytes)", "mov v, v"), ("movi v, #0", "movi v, #0"))],
        ("mov w, w", "kept", "measured", show + "rates", ""), ("eor x, x, x", "kept", "measured", show + "chains", "It still waits for x."), ("fmov d, d", "kept", "measured", show + "rates", "")]))
    c.part("rob", "middle", "Retire queue", "queue", "Every instruction from its renaming until it leaves in order. A place holds a group.", next=["leave"], held=["renamed", "retired"], takes=["all"],
           size=c.fits("loads", "groups", 2, 2, "105 loads, a group each, and what the first chain still holds. No-ops give the same: 725, seven to a group.", [says(ICESTORM, 60, "groups"), says(M1, 59, "groups")]),
           packs=c.m(7, "instructions", "nops", (6.8, 7.0), "725 no-ops where 105 loads fit.", [says(M1, 7, "instructions")], curve=c.curve("nops")), extra=["stores", "groups_ls"])
    c.part("names", "middle", "Renames in flight", "queue", "A record of each register that got a new place, until the instruction leaves.", held=["renamed", "retired"], takes=RESULTS + VECTORS + ["fcmp"], size=c.fits("both", "renames", 0, 4, "The same for integer and vector results together, and for copies, which need no register (124).", [says(ICESTORM, 111, "renames")]), extra=["moves"])
    c.part("int", "middle", "Integer registers", "queue", "One for each result still in flight.", held=["renamed", "retired"], takes=[x for x in RESULTS if x not in ("move", "zero")], file="int", size=c.fits("adds", "registers", 0, 6, "So close to the 128 renames that either may be what stops it.", [says(M1, 77, "registers"), says(ICESTORM, 79, "registers")], least=True), extra=["constants"])
    c.part("fp", "middle", "Vector registers", "queue", "One for each floating-point or vector result still in flight.", held=["renamed", "retired"], takes=VECTORS, file="fp", size=c.fits("vectors", "registers", 0, 5, "So close to the 128 renames that either may be what stops it.", [says(M1, 74, "registers"), says(ICESTORM, 87, "registers")], least=True))
    c.part("flags", "middle", "Flag registers", "queue", "One for each compare, or other setting of the flags, still in flight.", held=["renamed", "retired"], takes=["flags", "fcmp"], file="flags", size=c.fits("compares", "registers", 0, 1, NEAR, [says(M1, 38, "registers")]), extra=["adds_flags"])
    c.part("branches", "middle", "Branches in flight", "queue", "What it takes to come back if a guess was wrong.", held=["renamed", "retired"], takes=["branch"], size=c.fits("untaken", "branches", 0, 2, NEAR), extra=["groups"])
    c.part("loads", "middle", "Load queue", "queue", "Loads, until nothing can prove them wrong any more.", held=["issued", "done"], takes=["load"], extra=["load_queue"],
           size=queued(c, [c.fits("load_queue", "loads", 1, 2, "Where what comes after is only arithmetic. It is the 36 in the queue and the 24 that wait in front of it, in the load and store scheduler."), says(ICESTORM, 30, "loads")]))
    c.part("stores", "middle", "Store queue", "queue", "Stores, until they are in the cache.", held=["renamed", "done"], takes=["store"], extra=["store_queue"],
           size=stored(c, [c.atlas(38, "stores", (35, 40), "Behind a load that misses."), c.fits("store_queue", "stores", 0, 2, "Where what comes after is only arithmetic. Without a load that has no address 105 fit."), says(ICESTORM, 18, "stores")]))
    queue = "Instructions that wait for data or a unit."
    c.part("wait_int", "back", "Integer scheduler", "queue", queue, held=["renamed", "issued"], takes=["int", "shift", "flags", "select", "mul", "madd", "div", "bits", "crc", "branch", "jump"], next=["branch", "flag", "odd"], size=c.fits("wait_add", "instructions", 0, 2, "Adds that all wait for one value.", [says(M1, 36, "instructions")]))
    c.part("some_branch", "back", "Of those, branches", "queue", "Not every place of the scheduler can hold every kind.", within="wait_int", held=["renamed", "issued"], takes=["branch"], size=c.fits("wait_branch", "instructions", 0, 1, "They all wait for one value."))
    c.part("some_odd", "back", "Of those, for the one unit", "queue", "Not every place of the scheduler can hold every kind.", within="wait_int", held=["renamed", "issued"], takes=["mul", "madd", "div", "bits", "crc"], size=c.fits("wait_mul", "instructions", 0, 1, "Multiplies. Divisions and bit-field moves give the same."), extra=["wait_div", "wait_bits"])
    many = lambda n, op, note="": c.m(n, "units", "rates", None, f"{c.rate(op)[0]:.2f} a cycle. {note}".strip())  # noqa: E731
    c.part("branch", "back", "Integer and branches", "unit", "Adds, compares, selects and branches.", takes=["branch", "jump", "flags", "select", "shift", "int"], count=many(2, "tbnz, not taken", "They share the four integer units: 0.71 cycles for a branch and an add."), note="Four integer units in all: 3.97 adds a cycle.")
    c.part("flag", "back", "Integer with flags", "unit", "Adds, compares and selects.", takes=["flags", "select", "int"], count=many(1, "cmp", "Three units set flags."))
    c.part("odd", "back", "Integer, multiply and the rest", "unit", "The only one that multiplies, divides, moves bit fields or does CRC.", takes=["div", "madd", "bits", "crc", "mul", "select", "int"], count=c.m(1, "units", "pairs", None, "A multiply and a bit-field move together take 2.01 cycles, and a multiply and a division 7.0: one unit."))
    c.part("wait_mem", "back", "Load and store scheduler", "queue", queue, held=["renamed", "issued"], takes=["load", "store", "atomic", "to_fp"], next=["ld", "ldst"], size=c.fits("wait_load", "instructions", 0, 1, "Loads whose address waits. Stores whose address or data waits give the same.", [says(M1, 24, "instructions")]), extra=["wait_store", "wait_data"])
    c.part("ld", "back", "Load", "unit", "Loads, and values that go from integer to vector registers.", takes=["load", "to_fp"], count=many(1, "ldr x", "Two together with the shared one."))
    c.part("ldst", "back", "Load or store", "unit", "Takes either.", takes=["load", "store", "to_fp", "atomic"], count=c.m(1, "units", "full", None, f"2 loads and 2 stores: {c.points('full')['2 ldr, 2 str'][1]:.2f} cycles, so two units take both and one store starts a cycle."))
    c.part("wait_fp", "back", "Vector scheduler", "queue", queue, held=["renamed", "issued"], takes=[x for x in VECTORS if x != "to_fp"] + ["fcmp", "from_fp"], next=["v_all", "v_div"], size=c.fits("wait_fp", "instructions", 0, 1, "Vector adds that all wait for one value.", [says(M1, 36, "instructions")]))
    c.part("some_div", "back", "Of those, divisions", "queue", "Not every place of the scheduler can hold every kind.", within="wait_fp", held=["renamed", "issued"], takes=["fdiv", "fsqrt"], size=c.fits("wait_fdiv", "instructions", 0, 1, "They all wait for one value."))
    c.part("v_all", "back", "Vector", "unit", "Adds, multiplies, shuffles, AES.", takes=["fadd", "fmul", "fma", "simd", "fcvt", "crypto"], count=many(1, "fadd", "Both together. An A17 Pro has a third that adds (Dougall Johnson); this chip shows two."))
    c.part("v_div", "back", "Vector, divide, compare", "unit", "The same, and the only one for divisions, square roots, compares and values that go to integer registers.", takes=["fdiv", "fsqrt", "fcmp", "from_fp", "fadd", "fmul", "fma", "simd", "fcvt", "crypto"],
           count=c.m(1, "units", "pairs", None, "A division and a compare take 2.10 cycles together, a compare and a move out 2.01: one unit."))
    a = c.points("leave_loads")
    slope = (a[96][1] - a[16][1]) / 80
    nops = c.points("leave_nops")
    each = (nops[640][1] - nops[80][1]) / 560 * 7
    c.part("leave", "end", "Retire", "width", "Instructions leave in order, and their registers are free again.", takes=["all"],
           width={**c.m(round(1 / slope, 1), "groups", "leave_loads", tuple(sorted((round(1 / slope, 1), round(1 / each, 1)))), "How much later an isb comes for each load that has long been done. No-ops, seven to a group, give the upper value.", [says(ICESTORM, 4, "groups")], curve=c.curve("leave_loads")), "least": True}, extra=["leave_nops", "leave_adds"])
    ch = c.points("chains")
    lat = lambda k, note="", less=0: c.m(round(ch[k][1] - less, 2), "cycles", "chains", (round(ch[k][2] - less, 2), round(ch[k][3] - less, 2)), note)  # noqa: E731
    rate = lambda k, others=(): c.m(round(c.rate(k)[0], 2), "a cycle", "rates", tuple(round(x, 2) for x in c.rate(k)[1]), "", others)  # noqa: E731
    costs(c, lat, rate, ch, others={}, load=lat("ldr x, zero"), hand=c.m(3.3, "cycles", "hands", (3.2, 4.0), "A counter in memory takes 5.3 cycles: one for the add and one for the store, which leaves this. The same at every distance.",
          [c.m(40, "cycles", "hands", (36, 52), "Now and then a whole run takes 36 to 52 cycles a turn. It comes and goes between runs, and why isn't known.")]), later=False)


def queued(c, others):
    """The load queue: N loads behind one without an address, and one more that a chain waits for. All N + 2 have to be in it."""
    n = c.last("loads_then_load", 100)
    return c.m(n + 2, "loads", "loads_then_load", (n, n + 3), f"Behind a load whose address isn't known yet, {n} loads leave room for one more, which a chain waits for: with the first and the last that is {n + 2}. A few more and now and then it still fits.", others, curve=c.curve("loads_then_load"))


def stored(c, others):
    n = c.last("stores_then_load", 100)
    return c.m(n, "stores", "stores_then_load", (n - 1, n + 1), "Behind a load whose address isn't known yet, and followed by a load that a chain waits for.", others, curve=c.curve("stores_then_load"))


def fmla(c):
    """Its rate. The loop of `rates` gives each of 28 registers a sum of its own, and there the core falls short of what it can do."""
    p, old = c.points("fmla_rate")["its own sum, 16 registers"], c.rate("fmla")
    return c.m(round(1 / p[1], 2), "a cycle", "fmla_rate", (round(1 / p[3], 2), round(1 / p[2], 2)), "With 16 sums side by side, and with a new sum each time." if c.id == "p" else "With 16 sums side by side.",
               [c.m(round(old[0], 2), "a cycle", "rates", tuple(round(x, 2) for x in old[1]), "With 28 sums side by side: too low, the order of the work gets in the way.")] if old[0] < .97 / p[1] else [])


def costs(c, lat, rate, ch, others, load, hand, later):
    big = c.id == "p"
    out = ch["fmov x, d; fmov d, x"][1]
    half = c.m(round(out / 2, 2), "cycles", "chains", (1, round(out - 1, 2)), f"Out and back take {out:.2f} together; each is given half.")
    for row in (("int", "Add, logic, shift", "add x0, x1, x2", lat("add"), rate("add")), ("shift", "Add with a shifted operand", "add x0, x1, x2, lsl #3", lat("add, lsl #3"), rate("add, lsl #3")),
                ("flags", "Compare, or setting flags", "cmp x0, x1", lat("adc through the flags", "Through the flags."), rate("cmp")), ("select", "Select", "csel x0, x1, x2, eq", lat("csel"), rate("csel")),
                ("mul", "Multiply", "mul x0, x1, x2", lat("mul"), rate("mul")), ("madd", "Multiply and add", "madd x0, x1, x2, x3", c.m(round(ch["mul"][1], 2), "cycles", "chains", (3.0, 3.02), "As a multiply. What is added may come later."), rate("madd")),
                ("div", "Divide", "sdiv x0, x1, x2", lat("sdiv", "Of 1 by 1: others take longer." ), rate("sdiv")), ("bits", "Bit-field move", "bfi x0, x1, #3, #5", lat("bfi"), rate("bfi")),
                ("crc", "CRC", "crc32x w0, w1, x2", c.m(3, "cycles", "rates", None, "Not measured: taken as a multiply, whose unit it uses."), rate("crc32x")), ("branch", "Branch", "b.ne", c.m(1, "cycles", "rates", None, "It gives no result that could be timed. Counted as one."), rate("tbnz, not taken")),
                ("jump", "Jump", "b", c.m(1, "cycles", "rates", None, "It gives no result. Counted as one."), rate("b, to the next")), ("load", "Load", "ldr x0, [x1]", load, rate("ldr x")), ("store", "Store", "str x0, [x1]", c.m(1, "cycles", "rates", None, "It gives no result. Counted as done one cycle after its data and address are there."), rate("str x")),
                ("atomic", "Atomic", "ldadd x0, x1, [x2]", c.atlas(6.8, "cycles", (6.8, 6.8), "Alone, on a performance core."), None),
                ("fadd", "Floating-point add", "fadd v0.4s, v1.4s, v2.4s", lat("fadd", "From one add to the next, on average. To another kind of instruction it is 3." if big else ""), rate("fadd")), ("fmul", "Floating-point multiply", "fmul v0.4s, v1.4s, v2.4s", c.m(round(ch["fmla, factor"][1] if big else 4.0, 2), "cycles", "chains", (4.0, 4.1), "As the factors of a multiply-and-add."), rate("fmul")),
                ("fma", "Floating-point multiply and add", "fmla v0.4s, v1.4s, v2.4s", c.m(4.0, "cycles", "chains", (4.0, 4.1), "From its factors."), fmla(c)),
                ("simd", "Vector whole numbers", "add v0.4s, v1.4s, v2.4s", c.atlas(2.0, "cycles", (2.0, 2.0), "A chain of vector adds."), rate("add v")),
                ("fcvt", "Vector multiply of whole numbers, conversion", "mul v0.4s, v1.4s, v2.4s", c.m(3, "cycles", "rates", None, "Taken from the CPU profiler's costs."), rate("mul v")), ("fcmp", "Floating-point compare", "fcmp d0, d1", c.m(1, "cycles", "rates", None, "How soon the flags are there wasn't measured. Counted as one, which is too few."), rate("fcmp")),
                ("fdiv", "Floating-point divide", "fdiv d0, d1, d2", lat("fdiv d"), rate("fdiv d")), ("fsqrt", "Square root", "fsqrt d0, d1", lat("fsqrt d"), rate("fsqrt d")), ("to_fp", "Integer to vector register", "fmov d0, x0", half, rate("fmov d, x")), ("from_fp", "Vector to integer register", "fmov x0, d0", half, rate("fmov x, d")),
                ("crypto", "AES", "aese v0.16b, v1.16b", lat("aese"), rate("aese"))):
        c.cost(*row)
    at = {w["id"]: w for w in c.work}
    at["madd"]["late"] = c.m(round(ch["mul"][1] - ch["madd, addend"][1], 1), "cycles", "chains", (1.1, 2.0) if not big else (2.0, 2.0), "The number added may come this much later than the factors.")
    if big:
        at["fma"]["late"] = c.m(round(ch["fmla, factor"][1] - ch["fmla, addend"][1], 2), "cycles", "chains", (.3, .4), "The number added may come this much later than the factors.")
    for id_, name, ex in (("move", "Copy", "mov x0, x1"), ("constant", "Constant", "mov x0, #7"), ("zero", "Zero", "movi v0.2d, #0"), ("nop", "No-op", "nop")):
        c.cost(id_, name, ex, c.m(0, "cycles", "rates", (0, 0), "It never reaches a unit."), rate({"move": "mov x, x", "constant": "mov x, #7", "zero": "movi v, #0", "nop": "nop"}[id_]))
    c.cost("handover", "A load of what was just stored", "str x0, [x1]; ldr x2, [x1]", hand)
    if later:
        c.cost("handover_later", "The same, renamed in a later cycle", "str x0, [x1]; ldr x2, [x1]", c.m(0, "cycles", "hand_rule", (0, .15), "Only for 4, 8 or 16 bytes of a place that stays the same, stored and loaded whole."))
