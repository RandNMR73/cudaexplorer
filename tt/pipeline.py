"""Where each Tensix instruction of a listing goes, what it has to wait for, and which other units may still be working beside it.

Modelled from the rules in Tenstorrent's documentation, one Tensix thread at a time and never from ttsim, which keeps no time. `at` is the
earliest cycle an instruction could leave its thread's wait gate, counted from the start of a stretch of code without a label or call. The
chip can only be later: RISC-V may push too slowly, another thread may hold the unit, a bank or L1 may not be ready. None of that is in a
listing, so such a wait is named and has no cycles."""
import hazards

UNITS = {"rv": "RISC-V core", "front": "Front end", "sync": "Sync unit", "unpack": "Unpackers", "fpu": "Matrix unit", "sfpu": "Vector unit", "pack": "Packers", "thcon": "Scalar unit",
         "cfg": "Configuration unit", "mover": "Mover", "misc": "Miscellaneous unit"}
ATLAS = {"Sync Unit": "sync", "Unpackers": "unpack", "Matrix Unit": "fpu", "Vector Unit": "sfpu", "Packers": "pack", "Scalar Unit": "thcon", "Configuration Unit": "cfg", "Mover": "mover",
         "Miscellaneous Unit": "misc", "MOP Expander": "front", "Replay Expander": "front"}
ODD = {"SETRWC": "fpu", "INCRWC": "fpu", "RESOURCEDECL": "front", "RSTDMA": "misc"}      # the atlas files these elsewhere, or nowhere; STALLWAIT.md's block mask says where they go
BLOCK = {"misc": 1, "sync": 2, "pack": 5, "unpack": 9, "mover": 17, "thcon": 33, "fpu": 64, "cfg": 128, "sfpu": 256}
DONE = "{} to finish this thread's instructions"
A_FREE, B_FREE = "the unpackers to get a free bank of SrcA", "the unpackers to get a free bank of SrcB"
A_FULL, B_FULL = "the unpackers to hand over a bank of SrcA", "the unpackers to hand over a bank of SrcB"
RISCV = "the RISC-V core's own reads and writes of settings and registers"
SCALAR = ("the scalar unit and its memory requests", "thcon")
CONDITIONS = {                                                           # (what it waits for, the unit it empties)
    "wh": [SCALAR, (DONE.format("unpacker 0"), "unpack0"), (DONE.format("unpacker 1"), "unpack1"), *((DONE.format(f"packer {n}"), None) for n in range(4)), (DONE.format("the matrix unit"), "fpu"),
           (A_FREE, None), (B_FREE, None), (A_FULL, None), (B_FULL, None), ("the mover, whoever uses it", "mover"), (RISCV, None), (DONE.format("the vector unit"), "sfpu")],
    "bh": [SCALAR, (DONE.format("unpacker 0"), "unpack0"), (DONE.format("unpacker 1"), "unpack1"), (DONE.format("the packer"), "pack"), (DONE.format("the matrix unit"), "fpu"),
           (A_FREE, None), (B_FREE, None), (A_FULL, None), (B_FULL, None), ("the mover, whoever uses it", "mover"), (RISCV, None), (DONE.format("the vector unit"), "sfpu"),
           ("the configuration unit, whoever uses it", "cfg")]}
FOUR = {"wh": {"pack": 0b1111000}, "bh": {}}                              # Wormhole's packers count as empty only when all four are waited for
NEEDS = {**dict.fromkeys(("MVMUL", "DOTPV", "GAPOOL", "GMPOOL", "ELWMUL", "ELWADD", "ELWSUB"), "SrcA and SrcB"), **dict.fromkeys(("MOVA2D", "SHIFTXA"), "SrcA"),
         **dict.fromkeys(("MOVB2D", "MOVB2A", "SHIFTXB", "TRNSPSRCB"), "SrcB")}
ARITHMETIC = {"MVMUL", "DOTPV", "GAPOOL", "GMPOOL", "ELWMUL", "ELWADD", "ELWSUB"}
READS_DST = {"MVMUL", "DOTPV", "GAPOOL", "GMPOOL", "ELWMUL", "MOVD2A", "MOVD2B"}
AFTER_MOVE = {"MOVD2A", "MOVD2B", "ELWMUL", "MVMUL", "DOTPV", "GMPOOL", "GAPOOL", "MFCONV3S1", "CONV3S1", "MPOOL3S1", "APOOL3S1", "CONV3S2", "MPOOL3S2", "APOOL3S2"}
LATER = {"LOADIND", "LOADREG", "ATINCGET"}                               # the scalar unit is free again before their result is there
STAGE = {"STREAMWRCFG": -4, "WRCFG": -1}                                  # where each enters the configuration unit's pipeline; the others at 0


def unit_of(op, atlas):
    x = atlas.get(op.lower()) or {}
    name = (x.get("unit") or [""])[0]
    return ODD.get(x.get("id", op)) or ATLAS.get(name) or ("sfpu" if name.startswith("Vector Unit") else None)


def cycles(op, word, atlas):
    """(fewest cycles, text) the documentation gives an instruction, or (None, None)."""
    times = [t for t in (atlas.get(op.lower()) or {}).get("times", []) if t["what"] in ("latency", "every") and isinstance(t.get("value"), (int, float))]
    if base(op) in ("ATINCGET", "ATSWAP"):                                # the atlas gives how often one can repeat, which L1 limits; the unit is free sooner
        return 3, "at least 3"
    if op == "SFPSHFT2":
        return (2, "2") if (word & 15) in (2, 3, 4) else (1, "1")
    if not times:
        return None, None
    t = next((t for t in times if t["what"] == "latency"), times[0])
    low = t["value"]
    return low, f"{low} to {t['high']}" if t.get("high") else f"at least {low}" if t.get("least") or op in LEAST else str(low)


LEAST = {"REG2FLOP", "FLUSHDMA", "STOREIND", "STOREREG", "ATSWAP", "LOADIND", "LOADREG", "ATINCGET", "ATCAS", "ATINCGETPTR", "RDCFG", "STREAMWRCFG"}


def base(op):
    """The name the rules use, for one spelled as tt-metal or ttsim does."""
    return op.replace("GPR", "DMAREG") if op.endswith("GPR") else "RMWCIB" if op.startswith("RMWCIB") else op


def asked(chip, op, word):
    """What a STALLWAIT, SEMWAIT or STREAMWAIT asks for: (block mask, [(text, bit)], condition mask)."""
    block = word >> 15 & 0x1FF or 64
    if op == "STREAMWAIT":
        return block, [("a network stream to reach a number", None)], 0
    if op == "SEMWAIT" and word & 3:
        which = [str(n) for n in range(8) if word >> 2 + n & 1]
        name = ("semaphore " if len(which) == 1 else "semaphores ") + " and ".join(which) if which else "no semaphore"
        return block, [(f"{name} {what}", None) for bit, what in enumerate(("to rise above 0", "to drop below its highest")) if word >> bit & 1], 0
    mask = 0 if op == "SEMWAIT" else word & (0x7FFF if chip == "wh" else 0x1FFF)
    mask = mask or (0x7F if chip == "wh" else 0x0F)
    return block, [(text, n) for n, (text, _) in enumerate(CONDITIONS[chip]) if mask >> n & 1], mask


class Thread:
    """One Tensix thread through a stretch of code: what its earlier instructions still hold up."""

    def __init__(self, chip, atlas):
        self.chip, self.atlas, self.at, self.busy, self.past, self.latch, self.block = chip, atlas, -1, {}, [], None, None

    def start(self, op, word, row):
        chip, name = self.chip, base(op)
        unit, (low, text) = unit_of(op, self.atlas), cycles(op, word, self.atlas)
        gate, waits = self.at + 1, []

        def wait(why, page, until=None, by=None, sure=True):
            """until: the first cycle it may start. Without it the time isn't in the listing."""
            if until is None or until > gate:
                waits.append({"for": why, "cycles": None if until is None else until - gate, "sure": sure, "row": by, "source": page})

        def last(names, within):
            return next((p for p in reversed(self.past) if p[0] in names and gate - p[2] <= within), None)

        if self.block:                                                   # what holds every instruction behind it
            wait(*self.block)
        if self.latch and (self.latch["block"] == 0x1FF or name in ("STALLWAIT", "STREAMWAIT") or name == "SEMWAIT" and chip == "bh" or BLOCK.get(unit, 0) & self.latch["block"] and name != "NOP"):
            held, self.latch = self.latch, None
            wait(f"{held['op']}, which holds what follows for at least one cycle", "STALLWAIT", held["at"] + 2, held["row"])
            for why, bit in held["asks"]:
                known = CONDITIONS[chip][bit][1] if bit is not None else None
                entry = self.busy.get(known)
                mine = entry and entry["row"] < held["row"]
                wait(why, held["op"], entry["until"] if mine else None, held["row"], sure=bool(mine))
            for u, bits in [*((u, 1 << n) for n, (_, u) in enumerate(CONDITIONS[chip]) if u), *FOUR[chip].items()]:
                if held["mask"] & bits == bits and u in self.busy and self.busy[u]["row"] < held["row"]:
                    del self.busy[u]
        if unit == "thcon" and "thcon" in self.busy and self.busy["thcon"]["free"] is not None:
            s = self.busy["thcon"]
            wait(f"{s['op']} to finish: the scalar unit runs one at a time", "ScalarUnit", s["free"], s["row"])
        elif chip == "wh" and "thcon" in self.busy:
            s = self.busy["thcon"]
            wait(f"{s['op']} to finish: on Wormhole the scalar unit holds up its whole thread", "ScalarUnit", s["free"], s["row"])
        if unit == "fpu":
            self.matrix(name, wait, last)
        elif unit == "sfpu":
            self.vector(op, word, wait)
            if chip == "bh" and name in ("SFPLOAD", "SFPSTORE") and "fpu" in self.busy:
                wait("the matrix unit to finish, if both use the same half of Dst", "Dst", sure=False)
        elif unit == "cfg" and name != "SETC16":
            self.settings(name, wait)
        elif unit == "pack" and name == "PACR" and any(p[0] in ARITHMETIC | {"SFPLOAD", "SFPSTORE"} for p in self.past):
            wait("the matrix and vector units to finish with the half of Dst it reads", "Dst", sure=False)
        elif unit == "unpack" and name == "UNPACR":
            wait("its bank of SrcA or SrcB, or Dst, to be free. It starts, then waits inside the unpacker", "WaitGate", sure=False)
        elif name == "ATGETM":
            wait("its mutex, if another thread holds it", "ATGETM", sure=False)
        at = max([gate] + [gate + w["cycles"] for w in waits if w["cycles"]])
        key = f"unpack{word >> 23 & 1}" if unit == "unpack" else unit
        beside = sorted({u.rstrip("01") for u, b in self.busy.items() if u.rstrip("01") != unit and (b["until"] is None or b["until"] > at)}, key=list(UNITS).index)
        self.at, self.block = at, None
        self.past = [p for p in self.past if at - p[2] < 8] + [(name, row, at, word, op)]
        if unit in ("unpack", "pack", "mover") or name in LATER or name == "SFPLOADMACRO":
            until = None                                                 # it works on after it has left the gate, for as long as L1 or its schedule takes
        else:
            until = at + (low or 1)
        if unit:
            self.busy[key] = {"op": op, "row": row, "until": until, "free": at + (low or 1)}
        if name == "UNPACR":
            self.block = ("the unpacker to work out UNPACR's address, 2 cycles or more", "UNPACR_Regular", at + 2, row)
        elif name == "RDCFG" and chip == "wh":
            self.block = ("RDCFG, which holds up its whole thread on Wormhole", "RDCFG", at + 2, row)
        elif name in ("PACR", "PACR_SETREG"):
            self.block = (f"the packer to accept {op}", "Packers/README", None, row, False)
        elif name in ("STALLWAIT", "SEMWAIT", "STREAMWAIT"):
            block, asks, mask = asked(chip, name, word)
            self.latch = {"op": op, "row": row, "at": at, "block": block, "asks": asks, "mask": mask}
        elif name == "XMOV":
            self.block = ("the mover to start", "XMOV", None, row, False)
        out = {"unit": unit, "at": at, "takes": text, "waits": waits, "beside": beside}
        if not unit:
            out["why"] = "The documents name no unit for this one: it is left over from older chips."
        if self.latch and self.latch["row"] == row:
            held = [u for u, b in BLOCK.items() if self.latch["block"] == 0x1FF or b & self.latch["block"]]
            asks = [a[0] for a in self.latch["asks"]]
            who = "everything" if len(held) == len(BLOCK) else " and ".join(UNITS[u].lower() for u in held) or "nothing"
            out |= {"holds": held, "asks": asks, "why": f"Holds this thread's next instruction for: {who}. It waits for {', and for '.join(asks) or 'nothing'}."}
        return out

    def matrix(self, name, wait, last):
        if self.chip == "bh" and name not in ("SETRWC", "INCRWC", "CLEARDVALID") and last({"SFPLOAD", "SFPSTORE", "SFPLOADMACRO"}, 7):
            wait("the vector unit to finish, if both use the same half of Dst", "Dst", sure=False)
        if name in NEEDS:
            wait(f"a filled bank of {NEEDS[name]}", "WaitGate", sure=False)
        if p := last({"SHIFTXB"}, 1):
            wait("SHIFTXB, which keeps the matrix unit for one more cycle", "SHIFTXB", p[2] + 2, p[1])
        if name != "MOVD2B" and (p := last({"MOVD2B"}, 3)):
            wait("MOVD2B: for three cycles only another MOVD2B can follow", "MOVD2B", p[2] + 4, p[1])
        gap = 1 if self.chip == "wh" else 2
        if name not in ("MOVD2A", "MOVB2A") and (p := last({"MOVD2A", "MOVB2A"}, gap)):
            wait(f"{p[0]}: only MOVD2A and MOVB2A can follow it at once", p[0], p[2] + gap + 1, p[1])
        if name in AFTER_MOVE and (p := last({"MOVA2D", "MOVB2D"}, 3)):
            wait(f"{p[0]} to write Dst", p[0], p[2] + 4, p[1])
        if name in READS_DST and (p := last(ARITHMETIC, 5)):
            wait(f"{p[0]}, if it reads the block of Dst that {p[0]} wrote within the last 5 cycles", "Dst", None, p[1], sure=False)

    def vector(self, op, word, wait):
        if not self.past:
            return
        _, row, at, before, prev = self.past[-1]
        if prev == "SFPSWAP" and op != "SFPNOP":
            wait("SFPSWAP: only SFPNOP can follow it at once", "SFPSWAP", at + 2, row)
        elif self.chip == "bh" and prev == "SFPSHFT2" and before & 15 in (2, 3, 4) and op != "SFPNOP":
            wait("SFPSHFT2: only SFPNOP can follow this mode at once", "SFPSHFT2", at + 2, row)
        elif self.chip == "bh" and prev in hazards.LATE_BLACKHOLE:
            regs = hazards.writes(prev, before) & hazards.reads(op, word) - hazards.missed(op, word)
            if regs:
                wait(f"{prev} to write {' and '.join(f'L{n}' for n in sorted(regs))}", "SFPMAD", at + 2, row)

    def settings(self, name, wait):
        """One pipeline of numbered stages, one a cycle: none may enter while its own stage or an earlier one is taken."""
        mine = STAGE.get(name, 0)
        for prev, row, at, _, op in self.past:
            if prev not in ("STREAMWRCFG", "WRCFG", "CFGSHIFTMASK", "RMWCIB", "RDCFG"):
                continue
            if self.chip == "wh":
                if prev in ("WRCFG", "RDCFG") and name in ("RMWCIB", "RDCFG"):
                    wait(f"{op}, which keeps this kind out for one more cycle", "ConfigurationUnit", at + 2, row)
                continue
            leaves = at + mine - STAGE.get(prev, 0) + 1 + (prev == "CFGSHIFTMASK")
            if leaves > at + 1:
                wait(f"{op} to pass through the configuration unit", "ConfigurationUnit", leaves, row)


LOADS = {"lb", "lbu", "lh", "lhu", "lw", "flw", "flh"}
STORES = {"sb", "sh", "sw", "fsw", "fsh"}
JUMPS = {"beq", "bne", "blt", "bge", "bltu", "bgeu", "beqz", "bnez", "bltz", "bgez", "blez", "bgtz", "j", "jal", "jalr", "jr", "call", "tail", "ret"}


def riscv(op, args, chip, late, row):
    """A RISC-V instruction on its own core. `late` holds the registers that loads fill: {name: (op, row)}. The address isn't known, so nor is the load's delay."""
    wh = chip == "wh"
    regs = [a.split("(")[-1].rstrip(")") for a in args.split(",") if a.strip()] if args else []
    regs = [r.strip() for r in regs]
    reads = regs if op in STORES or op in JUMPS else regs[1:]
    waits = [{"for": f"{late[r][0]} to fill {r}: 2 cycles from local memory, 8 or more from L1", "cycles": None, "sure": False, "row": late[r][1], "source": "BabyRISCV/README"}
             for r in dict.fromkeys(reads) if r in late and row - late[r][1] < 8]
    if op.startswith(("div", "rem")):
        takes = "2, or 6 to 33"
    elif op.startswith("mul"):
        takes = "2" if wh else "1, and 1 more for its result"
    elif op in JUMPS:
        takes = f"1, or {3 if wh else 5} after a wrong guess"
    elif op in LOADS:
        takes = "1, its result later"
    else:
        takes = "1"
    if op not in STORES and op not in JUMPS and regs:
        late.pop(regs[0], None)
        if op in LOADS:
            late[regs[0]] = (op, row)
    return {"unit": "rv", "at": None, "takes": takes, "waits": waits, "beside": []}


def model(rows, functions, chip, atlas) -> dict:
    """Adds the model to each row of a listing as `pipe`, and gives a summary for each function."""
    out, sums = {}, []
    for f in functions:
        thread, replay, record, stretch = Thread(chip, atlas), {}, [], 0
        pushes, used, lost, stretches, regs, late = 0, {}, 0, [], set(), {}

        def close():
            nonlocal thread, stretch
            if thread.at >= 0:
                stretches.append({"cycles": thread.at + 1, "instructions": pushes - sum(s["instructions"] for s in stretches)})
                stretch += 1
            thread = Thread(chip, atlas)

        for i in range(f["start"], f["end"]):
            r = rows[i]
            if "label" in r:                                             # another path may lead here with other work under way
                close()
                replay, record, late = {}, [], {}
                continue
            if r["vec"] != "tensix":
                op, _, args = r["text"].partition("\t")
                parts = [a.strip() for a in args.split(",")]
                if op != ".word":
                    out[i] = riscv(op, args, chip, late, i)
                if op == "lui" and len(parts) == 2 and parts[1] in ("1048128", "0xffe40"):
                    regs.add(parts[0])
                elif op == "sw" and len(parts) == 2 and any(parts[1].endswith(f"({x})") for x in regs):
                    close()                                              # a word built while running: its unit isn't in the listing
                    replay, record = {}, []
                    out[i] = {"unit": None, "at": None, "takes": None, "waits": [], "beside": [], "why": "Pushes a Tensix instruction built while running, so its unit isn't known here."}
                elif not op.startswith(("s", "b")) or op.startswith(("sl", "sr", "se", "sub")):
                    regs.discard(parts[0])
                if op in ("call", "tail", "jalr", "jr", "jal", "j", "ret", "ecall"):
                    close()
                    replay, record, regs = {}, [], set() if op in ("call", "jalr", "jal") else regs
                continue
            op, word = r["op"], r["word"]
            name = base(op)
            if record:                                                   # REPLAY is recording: this one is stored, and only runs if it was asked to
                slot, runs = record.pop(0)
                replay[slot] = (op, word, i)
                if not runs:
                    out[i] = {"unit": unit_of(op, atlas), "at": None, "takes": cycles(op, word, atlas)[1], "waits": [], "beside": [], "stretch": stretch, "why": "Recorded for REPLAY. It doesn't run here."}
                    continue
            if name in ("MOP", "MOP_CFG", "RESOURCEDECL"):
                out[i] = {"unit": "front", "at": None, "takes": None, "waits": [], "beside": [], "stretch": stretch,
                          "why": {"MOP": "Expands into a loop from a template set while running, so what follows can't be placed.", "MOP_CFG": "Sets half of the next MOP's mask. It never reaches a unit.",
                                  "RESOURCEDECL": "Tells Auto TTSync what comes. It never reaches a unit."}[name]}
                if name == "MOP":
                    close()
                    replay = {}
                continue
            if name == "REPLAY":
                first, count = word >> 14 & 31, word >> 4 & 63
                count = count or (32 if chip == "wh" else 64)
                slots = [(first + n) % 32 for n in range(count)]
                about = {"unit": "front", "at": None, "takes": None, "waits": [], "beside": [], "stretch": stretch}
                if word & 1:
                    record = [(s, word >> 1 & 1) for s in slots]
                    about["why"] = f"Records the next {count} instructions" + (" and runs them." if word >> 1 & 1 else ".")
                elif all(s in replay for s in slots):
                    ran = [thread.start(*replay[s]) for s in slots]
                    for x in ran:
                        used[x["unit"]] = used.get(x["unit"], 0) + 1
                    pushes += count
                    here = sum(max([w["cycles"] or 0 for w in x["waits"]] or [0]) for x in ran)
                    lost += here
                    about |= {"at": ran[0]["at"], "plays": sorted({x["unit"] for x in ran if x["unit"]}), "beside": ran[0]["beside"],
                              "why": f"Plays {count} recorded instructions, from cycle {ran[0]['at']} to {ran[-1]['at']} at the earliest" + (f", {here} of them waiting." if here else ".")}
                else:
                    about["why"] = f"Plays {count} instructions that weren't recorded in this stretch, so what follows can't be placed."
                    close()
                out[i] = about
                continue
            got = out[i] = thread.start(op, word, i) | {"stretch": stretch}
            pushes += 1
            used[got["unit"]] = used.get(got["unit"], 0) + 1
            lost += max([w["cycles"] or 0 for w in got["waits"]] or [0])
        close()
        sums.append({"id": f["id"], "name": f["name"], "instructions": pushes, "units": used, "waiting": lost, "stretches": stretches})
    for i, got in out.items():
        rows[i]["pipe"] = got
    return {"kind": "modelled", "functions": [s for s in sums if s["instructions"]], "units": UNITS}
