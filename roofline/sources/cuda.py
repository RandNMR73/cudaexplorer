"""A point for one recorded launch of a CUDA kernel (launch/): no card is needed, and nothing is run.

  operations  counted from the instructions and the lanes that were on, in the few warps the recording traced, and taken to be the same in all warps
  bytes, L1   counted from those warps' addresses; shared memory apart
  bytes below modelled: those addresses through the card's caches (gpu/look.py)
  time        measured: the launch on its own when the recording has it, else the recorded launch, which its clock readings may have slowed
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "launch"))
import launch_api as api  # noqa: E402
import launch_view as view  # noqa: E402

SECTOR = 32
SINGLE = {"FADD": ("f32", "add", 1), "FMUL": ("f32", "add", 1), "FFMA": ("f32", "fma", 2), "FMNMX": ("f32", "add", 1), "MUFU": ("f32", "special", 1), "DADD": ("f64", "add", 1), "DMUL": ("f64", "add", 1),
          "DFMA": ("f64", "fma", 2), "DMNMX": ("f64", "add", 1), "HADD2": ("f16", "add", 2), "HMUL2": ("f16", "add", 2), "HFMA2": ("f16", "fma", 4), "HMNMX2": ("f16", "add", 2)}
WHOLE = re.compile(r"^(IADD|IMAD|IMUL|LEA|VIADD|UIADD|IABS)")


def opcode(sass):
    return re.sub(r"^@!?U?P\w+\s+", "", sass.strip()).split()[0]


def ops(sass):
    """(type, how, operations a lane) or None; 32 lanes make a vector here, so every kind is `vector`."""
    op = opcode(sass)
    got = SINGLE.get(op.split(".")[0])
    if got and got[0] == "f32" and op.startswith("MUFU") and "64H" in op:
        return "f64", "special", 1                          # one step of a 64-bit division or root
    return got


def points(what, answer=None):
    """The launch as a point. `what` as launch's page takes it: a file's key, an id or an example's name."""
    key = api.for_answer(answer) if answer else api.named(what)
    run = api.get(key)
    name = f"{run['function']} in {run['file']}"
    notes = list(run["notes"])
    if run["made"]:
        notes.append("This recording is made up, for a test.")
    traces = [t for t in run["trace"] or [] if t["steps"]]
    time_ = run.get("time") or {}
    warps = (run["blocks"] or 0) * (run["warps_a_block"] or 0) or time_.get("warps")
    if not traces or not warps:
        raise view.Refused("This recording traced no warp, so what the kernel did can't be counted. Record it again: python3 explorer.py launch take KERNEL.cu.")
    scale = warps / len(traces)
    done, slots, whole, shared, asked, unseen, written = Counter(), Counter(), 0, Counter(), Counter(), 0, set()
    for t in traces:
        for step in t["steps"]:
            row = run["rows"].get(str(step[0])) or run["rows"].get(step[0])
            sass = row[1] if row else ""
            lanes, what_ = bin(step[1]).count("1"), ops(sass) if sass else None
            if what_:
                k = f"{what_[0]}.vector.{what_[1]}"
                done[k] += lanes * what_[2]
                slots[k] += 32 * what_[2]
            elif sass and WHOLE.match(opcode(sass)):
                whole += lanes
            unseen += bool(sass and re.match(r"(LD|ST|LDG|STG|LDS|STS|LDL|STL)$", opcode(sass).split(".")[0]) and not (len(step) > 2 and step[2]))
            if len(step) > 2 and step[2]:
                space, how, size, addresses = step[2]
                on = [a for i, a in enumerate(addresses) if a and step[1] >> i & 1]
                box = shared if space == "shared" else asked if space == "global" else None
                if box is not None:
                    for h in ("r", "w") if how == "a" else (how,):
                        box[h] += len(on) * size
                    if space == "global" and how != "r":
                        written |= {b for a in on for b in range(a // SECTOR, (a + size - 1) // SECTOR + 1)}
    if unseen:
        notes.append(f"{unseen} loads or stores of the traced warps have no addresses in the recording, so their bytes are missing.")
    look = view.look()
    levels = {}
    try:
        levels = {x["id"]: x for x in look.caches(run)["levels"]}
    except look.Missing as err:
        notes.append(str(err))
    lost = sum(t["lost"] for t in traces)
    big = lambda x: int(round(x * scale))  # noqa: E731
    bytes_ = {}
    if shared:
        bytes_["shared"] = {"read": big(shared["r"]), "written": big(shared["w"]), "source": "counted"}
    if asked:
        bytes_["l1"] = {"read": big(asked["r"]), "written": big(asked["w"]), "source": "counted"}
        out = len(written) * SECTOR
        if "l1" in levels:
            into = levels["l1"]["bytes_in"] or 0
            bytes_["l2"] = {"read": big(into), "written": big(out), "source": "modelled"}
        if "l2" in levels:
            # the traced warps alone never fill the L2, so what they write is still there at the end. In the launch it goes to memory once the data is larger than the L2
            into = max(0, (levels["l2"]["bytes_in"] or 0) - out)
            total, room = big(into) + big(out), 48 << 20
            bytes_["mem"] = {"read": big(into), "written": big(out), "source": "modelled"}
            if total < room:
                bytes_["mem"]["range"] = [0, total]
                bytes_["mem"]["why"] = "By what the L2 already held"
                notes.append(f"All the memory it touches, {total / 1e6:.0f} MB, fits in the card's L2, so it may have come from there or from memory: the recording can't say.")
    plain = run.get("plain")
    if plain:
        seconds, kind, how = plain["us"] / 1e6, "measured", f"the launch on its own, {plain['samples']} samples between {plain['low']:.0f} and {plain['high']:.0f} microseconds"
    elif time_.get("end"):
        clock = 2.04e9
        seconds, kind, how = time_["end"] / clock, "measured", "from the first warp's start to the last one's end, in the recorded launch: reading the clocks may have slowed it. Cycles at 2,040 MHz, this card's highest clock, so it took at least this long"
        notes.append("There is no time of the launch on its own in this recording; the recorded launch's own is used, and it may be longer.")
    else:
        seconds, kind, how = None, "unknown", "no time in the recording"
    if lost:
        kept = sum(len(t["steps"]) for t in traces)
        notes.append(f"The recording holds {kept:,} of the {kept + lost:,} instructions the traced warps ran, so operations and bytes are the least there were.")
    point = {"id": "whole", "name": name, "line": None, "seconds": seconds, "cycles": None, "time": kind, "ops": {k: big(v) for k, v in done.items()}, "ops_source": "counted", "whole_number": big(whole), "bytes": bytes_, "at_least": bool(lost)}
    if sum(slots.values()) > sum(done.values()):
        point["slots"] = {k: big(v) for k, v in slots.items()}
        notes.append(f"Lanes that were off took {1 - sum(done.values()) / sum(slots.values()):.0%} of its arithmetic slots.")
    notes.append(f"Counted in {len(traces)} traced warps of {warps:,.0f}, and taken to hold for all of them.")
    return {"points": [point], "log": [], "chip": run["gpu"].lower().replace(" ", "_").replace("nvidia_", ""), "function": run["function"], "notes": notes, "how": {"time": how}, "key": key, "source": None}
