"""One kernel, wave by wave: every instruction each wave ran, in its order, with the lanes that were on, what each wait held it for, and every
address it touched.

Two sources. AMD's emulator writes down each step and address, in an order that is the program's own within a wave and the emulator's between
waves: it says nothing of time. A thread trace that rocprofv3 recorded on a card has real cycles for each instruction, and neither lanes nor
addresses. A document says which it is in `source` and `order`, and has cycles only when a card counted them.
"""
from __future__ import annotations

import array
import functools
import hashlib
import re
import struct
import sys
from collections import Counter
from pathlib import Path

import amdcore
import amdemu

Refused = amdcore.Refused
LINE = amdemu.LINE
STEPS, ADDRESSES = 1_000_000, 2_000_000          # the most that is written down in one run: about 35 MB
LONGEST = 5_000                                  # the most steps of a wave in one answer
SPACES = {"g": "global memory", "s": "scalar load", "l": "local memory", "p": "scratch memory", "o": "other"}
HOW = {"r": "read", "w": "write", "a": "atomic"}


# ---------------------------------------------------------------- the traces, in one shape

class Trace:
    """`rows` is the listing. waves[i] = {id, group, ...}; steps[i] = the rows it ran, in order; lanes[i] = the lanes on at each, or None;
    moves[i] = {step: [(space, how, bytes a lane, lanes, addresses)]}; times[i] = [(start, stall, cycles)] from a card, or None."""

    def __init__(self, **k):
        self.__dict__.update({"rows": [], "waves": [], "steps": [], "lanes": None, "moves": None, "times": None, "args": [], "notes": [], "chip": None, "kernel": "", "source": "", "whole": True, "wave_size": None, "fits": None, "caches": None}, **k)
        self._waits, self._lines = {}, None


def simulated(got):
    """The emulator's run, as amdemu gives it when it was asked for a trace."""
    if got["problem"] and not got["instructions"]:
        raise Refused(got["problem"]["text"])
    rows, raw = got["built"]["rows"], got["trace"]
    first = next(r["address"] for r in rows[got["first"]:] if "text" in r)
    at = {r["address"] - first: i for i, r in enumerate(rows) if r.get("text") and "address" in r}
    waves = [{"id": i, "group": g} for i, g in enumerate(raw["born"])]
    seen = Counter()
    for w in waves:
        w["in_group"] = seen[w["group"]]
        seen[w["group"]] += 1
    steps, lanes, moves = [array.array("l") for _ in waves], [array.array("Q") for _ in waves], [{} for _ in waves]
    where = array.array("Q")                             # step of the whole run -> wave and its own step, in one number
    for wave, pc, on in struct.iter_unpack("<IiQ", raw["steps"]):
        where.append(wave << 32 | len(steps[wave]))
        steps[wave].append(at.get(pc, -1))
        lanes[wave].append(on)
    data, i, words = raw["moves"], 0, struct.Struct("<QQIccH")
    while i < len(data):
        step, on, each, space, how, n = words.unpack_from(data, i)
        i += words.size
        to = array.array("Q")
        to.frombytes(data[i:i + 8 * n])
        i += 8 * n
        wave, own = where[step] >> 32, where[step] & 0xffffffff
        moves[wave].setdefault(own, []).append((space.decode(), how.decode(), each, on, to))
    notes, kept = list(got["notes"]), len(where)
    if kept < got["instructions"]:
        notes.append(f"Only the first {kept:,} of {got['instructions']:,} instructions were written down, so later waves are short or missing. Give it a smaller grid.")
    if raw["left_out"]:
        notes.append(f"{raw['left_out']:,} memory instructions are without their addresses: the most this keeps is {ADDRESSES:,}. Give it a smaller grid.")
    if got["problem"]:
        notes.append(got["problem"]["text"])
    return Trace(rows=rows, waves=waves, steps=steps, lanes=lanes, moves=moves, args=got["args"], notes=notes, chip=got["chip"], kernel=got["kernel"], source="simulated",
                 whole=kept >= got["instructions"] and not raw["left_out"], wave_size=got["wave_size"], grid=got["grid"], group=got["group"], ran=got["instructions"],
                 fits=next((k["waves"] for k in got["built"].get("kernels", ()) if k["name"] == got["kernel"]), None))


def changed(path):
    """When a recording's code.json was last written, so that a page reads it again only then."""
    path = Path(path).expanduser()
    path = path / "code.json" if path.is_dir() else path
    return path.stat().st_mtime_ns if path.is_file() else None


def recorded(path, kernel=None):
    """A ui_output_ folder of rocprofv3, by its code.json. Each step has real cycles; it has no lanes and no addresses."""
    root = str(Path(__file__).resolve().parents[1] / "perf")
    if root not in sys.path:
        sys.path.append(root)
    import backends
    backends.load("amd")
    files, path = sys.modules["perf_backend_amd.amd_files"], Path(path).expanduser()
    path = path / "code.json" if path.is_dir() else path
    if not path.is_file():
        raise Refused(f"There is no {path}. Give the ui_output_ folder that rocprofv3 wrote, or the code.json in it.")
    try:
        got = files.folder(path)
    except files.BadFile as err:
        raise Refused(str(err)) from err
    if not got["waves"]:
        raise Refused("There are no waves beside that code.json. rocprofv3 writes them in the same folder, as se0_sm0_sl0_wv0.json and so on.")
    rows = []
    for r in got["rows"]:
        op, _, rest = r["text"].partition(" ")
        rows.append({"text": op + ("\t" + rest.strip() if rest.strip() else ""), "op": op, "kind": amdcore.kind(op), "line": r["at"][1] if r["at"] else None, "file": r["at"][0] if r["at"] else None,
                     "number": r["number"], "kernel": r["kernel"]})
    at = {r["number"]: i for i, r in enumerate(rows)}
    waves, steps, times, lost = [], [], [], 0
    for w in got["waves"]:
        mine = [(at[x[4]], x[0] - w["start"], x[2], x[3]) for x in w["steps"] if x[4] in at]
        lost += len(w["steps"]) - len(mine)
        if kernel and mine and rows[mine[0][0]]["kernel"] and files.short(rows[mine[0][0]]["kernel"]) != kernel and rows[mine[0][0]]["kernel"] != kernel:
            continue
        waves.append({"id": len(waves), "place": f"shader engine {w['se']}, SIMD {w['simd']}, slot {w['slot']}", "se": w["se"], "simd": w["simd"], "slot": w["slot"], "start": w["start"], "cycles": w["end"] - w["start"]})
        steps.append(array.array("l", (x[0] for x in mine)))
        times.append([x[1:] for x in mine])
    if not waves:
        raise Refused(f"No wave of {kernel} is in that recording." if kernel else "The waves name no instruction of code.json.")
    base = min(w["start"] for w in waves)
    for w in waves:
        w["start"] -= base
    ops = {r["op"] for r in rows}
    chip = "gfx1201" if any(o.startswith("s_wait_") for o in ops) else "gfx1100" if any("vscnt" in o or o.startswith("s_delay_alu") for o in ops) else "gfx942"
    notes = ["A thread trace has no lanes and no addresses. It follows a few compute units, so other waves aren't here."]
    if lost:
        notes.append(f"{lost:,} entries name no instruction of code.json and are left out.")
    name = next((r["kernel"] for r in rows if r["kernel"]), None)
    return Trace(rows=rows, waves=waves, steps=steps, times=times, notes=notes, chip=chip, kernel=kernel or (files.short(name) if name else "the traced kernel"), source="recorded")


# ---------------------------------------------------------------- waits, along the path a wave really took

@functools.lru_cache(maxsize=20_000)
def registers(text):
    """The registers a piece of an instruction names: {'v2', 'v3', 's0'}."""
    out = set()
    for kind, one, a, b in re.findall(r"\b([vsa])(?:(\d+)|\[(\d+):(\d+)\])", text):
        out.update([f"{kind}{one}"] if one else (f"{kind}{n}" for n in range(int(a), int(b) + 1)))
    return frozenset(out)


def results(row):
    """The registers a memory instruction fills."""
    op, _, args = row["text"].partition("\t")
    returns = not re.search(r"_store|_write", op) and (row["kind"] != "atomic" or "_rtn" in op or re.search(r"\b(glc|sc0|th:TH_ATOMIC_RETURN)\b", args))
    return registers(args.split(",")[0]) if returns else frozenset()


def waits(tr, wave):
    """{step: {held: the steps whose results it waits for, by counter; first_use; sure}}, by following the counters along the wave's own steps."""
    if wave in tr._waits:
        return tr._waits[wave]
    rows, steps, out, queue = tr.rows, tr.steps[wave], {}, {}
    up = {i: amdcore.raises(tr.chip, r["op"]) for i, r in enumerate(rows) if r.get("text")}
    down = {i: amdcore.lowers(r["op"], r["text"].partition("\t")[2]) for i, r in enumerate(rows) if r.get("kind") == "wait"}
    for n, i in enumerate(steps):
        if i < 0:
            continue
        if i in down and down[i]:
            held, sure = [], True
            for counter, left in down[i].items():
                mine = queue.get(counter, [])
                done = mine[:max(0, len(mine) - left)]
                if left and done and len({rows[steps[s]]["kind"] for s in mine}) > 1:
                    sure = False                         # scalar loads and local memory share a counter and can finish out of order
                held += [(counter, s) for s in done]
                queue[counter] = mine[len(done):]
            out[n] = {"held": held, "sure": sure}
        for counter in up.get(i, ()):
            queue.setdefault(counter, []).append(n)
    tr._waits[wave] = out
    return out


def first_use(tr, wave, held, after, most=2_000):
    """(step, its registers) of the first instruction after a wait that names a register one of the held instructions fills."""
    rows, steps = tr.rows, tr.steps[wave]
    want = set().union(*(results(rows[steps[s]]) for _, s in held)) if held else set()
    if want:
        for n in range(after + 1, min(len(steps), after + most)):
            if steps[n] >= 0:
                named = registers(rows[steps[n]]["text"]) & want
                if named:
                    return n, sorted(named)
    return None


# ---------------------------------------------------------------- memory

def home(tr, address, space):
    """(what is there, the byte in it): a buffer by its name, or what else a kernel's memory holds."""
    if space in "lp":
        return SPACES[space], address
    for a in tr.args:
        if a["kind"] == "buffer" and a["at"] <= address < a["at"] + a["bytes"]:
            return a["name"], address - a["at"]
    if amdemu.KERNARG <= address < amdemu.KERNARG + 4096:
        return "the arguments", address - amdemu.KERNARG
    if 0xF0000000 <= address < 0xF0000040:
        return "the launch packet", address - 0xF0000000
    near = min((a for a in tr.args if a["kind"] == "buffer"), key=lambda a: min(abs(address - a["at"]), abs(address - a["at"] - a["bytes"])), default=None)
    return (f"outside, nearest {near['name']}", address - near["at"]) if near else ("outside", address)


def bits(mask):
    out = []
    while mask:
        low = mask & -mask
        out.append(low.bit_length() - 1)
        mask ^= low
    return out


def stride(on, to):
    """{bytes from one lane to the next: how many pairs of neighbours have it}. None counts the pairs with no whole number between them."""
    lanes, out = bits(on), Counter()
    for a, b, x, y in zip(lanes, lanes[1:], to, to[1:]):
        out[(y - x) // (b - a) if (y - x) % (b - a) == 0 else None] += 1
    return out


def lines_of(to, each):
    out = set()
    for a in to:
        out.update(range(a // LINE, (a + max(each, 1) - 1) // LINE + 1))
    return out


def pattern(strides, each):
    """What a stride means, in words."""
    if not strides:
        return "one lane"
    (step, n), total = strides.most_common(1)[0], sum(strides.values())
    if step is None or n < 0.6 * total:
        return "scattered"
    said = "every lane the same address" if step == 0 else "side by side" if step == each else "side by side, backwards" if step == -each else f"{abs(step):,} bytes apart"
    return said if n > 0.98 * total else f"{said} for {n / total:.0%} of neighbours"


def memory(tr):
    """What each memory instruction did over the run, and which lines more than one wave touched."""
    if tr.moves is None:
        raise Refused("A thread trace has no addresses, so there is no memory map of it. Run the kernel in the emulator for one.")
    if tr._lines is not None:
        return tr._lines
    at, users, writers = {}, {}, {}
    for w, moves in enumerate(tr.moves):
        last = {}
        for step, found in moves.items():
            row, met = tr.steps[w][step], {}                                                     # met: the spaces this one step has reached
            for part, (space, how, each, on, to) in enumerate(found):                            # ds_read2 has two parts, one for each address
                x = at.setdefault((row, space), {"how": how, "each": each, "runs": 0, "lanes": 0, "strides": Counter(), "again": Counter(), "lines": 0, "least": None, "most": 0, "places": Counter(), "touched": set(), "needed": 0, "waves": set()})
                x["waves"].add(w)
                x["strides"].update(stride(on, to))
                was, first = last.get((row, part)), on & -on
                if was and was[0] & -was[0] == first:                                            # the same first lane, the time before
                    x["again"][to[0] - was[1]] += 1
                last[row, part] = (on, to[0])
                x["places"][home(tr, to[0], space)[0]] += 1
                lanes, mine, needed = met.get(space, (0, set(), 0))
                met[space] = (lanes | on, mine | lines_of(to, each) if space in "gs" else mine, needed + len(set(to)) * each)
            for space, (lanes, mine, needed) in met.items():
                x, n = at[row, space], len(mine)
                x["runs"] += 1
                x["lanes"] += bin(lanes).count("1")
                if space not in "gs":
                    continue
                x["lines"] += n
                x["least"], x["most"] = n if x["least"] is None else min(x["least"], n), max(x["most"], n)
                x["needed"] += -(-needed // LINE)
                x["touched"] |= mine
                for line in mine:
                    users.setdefault(line, set()).add(w)
                    if x["how"] != "r":
                        writers.setdefault(line, set()).add(w)
    shared = {line for line, ws in users.items() if len(ws) > 1}
    fought = {line for line in shared if line in writers}                                        # written by one wave and touched by another
    same = _same_bytes(tr, fought)
    tr._lines = {"at": at, "users": users, "writers": writers, "shared": shared, "fought": fought, "same": same}
    return tr._lines


def _same_bytes(tr, fought):
    """Of the lines one wave writes and another touches, those where it is also the same bytes, and not only neighbours on a line."""
    wrote, used, out = {}, {}, set()
    if not fought:
        return out
    for w, moves in enumerate(tr.moves):
        for found in moves.values():
            for space, how, each, _, to in found:
                if space not in "gs":
                    continue
                for a in to:
                    if a // LINE in fought:
                        for b in range(a // 4, (a + max(each, 1) - 1) // 4 + 1):
                            used.setdefault(b, set()).add(w)
                            if how != "r":
                                wrote.setdefault(b, set()).add(w)
    for b, ws in wrote.items():
        if len(used[b]) > 1:
            out.add(b * 4 // LINE)
    return out


# ---------------------------------------------------------------- the documents, for a page and for --json

def head(tr):
    out = {"format": 1, "source": tr.source, "order": "cycles" if tr.times else "steps", "kernel": tr.kernel, "chip": tr.chip if tr.source == "simulated" else None, "wave_size": tr.wave_size, "whole": tr.whole, "notes": tr.notes}
    if tr.source == "simulated":
        out.update(grid=tr.grid, group=tr.group, inputs={a["name"]: a.get("count", a.get("value")) for a in tr.args}, instructions=tr.ran)
    return out


def place(row):
    return amdemu.where(row)


def waves(tr):
    """Every wave in a line, and the paths they took: waves that ran the same instructions in the same order are on one path."""
    out, paths = [], {}
    for w, steps in zip(tr.waves, tr.steps):
        i, held = w["id"], waits(tr, w["id"])
        path = hashlib.sha256(steps.tobytes()).hexdigest()[:12]
        paths.setdefault(path, []).append(i)
        x = {**w, "steps": len(steps), "path": path, "waits": len(held), "held": sum(len(h["held"]) for h in held.values()), "kinds": dict(Counter(tr.rows[r]["kind"] for r in steps if r >= 0))}
        if tr.lanes:
            on = [bin(m).count("1") for m, r in zip(tr.lanes[i], steps) if r >= 0 and tr.rows[r]["kind"] in ("valu", "trans", "matrix", "vmem", "lds", "atomic", "scratch")]
            x["lanes_on"] = sum(on) / len(on) / tr.wave_size if on else None
            x["first_narrow"] = next((n for n, m in enumerate(tr.lanes[i]) if m != tr.lanes[i][0]), None)
        if tr.times:
            x["cycles_waiting"] = sum(tr.times[i][n][2] for n in held)
            x["cycles_stalled"] = sum(t[1] for t in tr.times[i])
        out.append(x)
    order = sorted(paths.values(), key=lambda v: (-len(v), v[0]))
    names = {tuple(v): n + 1 for n, v in enumerate(order)}
    for v in order:
        for i in v:
            out[i]["path"] = names[tuple(v)]
    return {**head(tr), "waves": out, "paths": [{"path": n + 1, "waves": v, "steps": len(tr.steps[v[0]])} for n, v in enumerate(order)]}


def access(tr, wave, step, full=False):
    """What one step did to memory. `full` adds the address of each lane."""
    out = []
    for space, how, each, on, to in (tr.moves[wave].get(step, ()) if tr.moves else ()):
        name, byte = home(tr, to[0], space)
        x = {"space": space, "how": how, "bytes": each, "lanes": len(to), "place": name, "first": byte, "pattern": pattern(stride(on, to), each)}
        if space in "gs":
            lines = lines_of(to, each)
            all_ = memory(tr)
            x.update(lines=len(lines), needed=-(-len(set(to)) * each // LINE), others=sorted(set().union(*(all_["users"][n] for n in lines)) - {wave})[:64])
        if full:
            x["each"] = [[lane, *home(tr, a, space), a // LINE if space in "gs" else None] for lane, a in zip(bits(on), to)]
        out.append(x)
    return out


def wave(tr, i, start=0, count=200):
    """The steps of one wave, in order."""
    if not 0 <= i < len(tr.waves):
        raise Refused(f"There is no wave {i}. There are {len(tr.waves)}, from 0.")
    steps, held = tr.steps[i], waits(tr, i)
    start, count = max(0, start), max(1, min(count, LONGEST))
    out = []
    for n in range(start, min(len(steps), start + count)):
        if steps[n] < 0:
            out.append({"step": n, "row": None, "text": "an instruction outside the listing"})
            continue
        r = tr.rows[steps[n]]
        x = {"step": n, "row": steps[n], "text": r["text"], "kind": r["kind"], "line": r["line"], "file": Path(r["file"]).name if r.get("file") else None}
        if tr.lanes:
            x["lanes"], x["mask"] = bin(tr.lanes[i][n]).count("1"), f"{tr.lanes[i][n]:x}"
        if tr.times:
            x["start"], x["stall"], x["cycles"] = tr.times[i][n]
        if n in held:
            h, use = held[n], first_use(tr, i, held[n]["held"], n)
            x["waits"] = [{"step": s, "counter": c, "text": tr.rows[steps[s]]["text"], "line": tr.rows[steps[s]]["line"], "ago": n - s, **({"access": access(tr, i, s)} if tr.moves else {})} for c, s in h["held"]]
            x["sure"] = h["sure"]
            x["first_use"] = {"step": use[0], "registers": use[1], "text": tr.rows[steps[use[0]]]["text"]} if use else None
        elif r["kind"] == "wait":
            x["why"] = gap(r)
        elif r["kind"] == "sync" and "group" in tr.waves[i] and not re.search("signal|leave|init|join", r["op"]):
            x["meets"] = [w["id"] for w in tr.waves if w["group"] == tr.waves[i]["group"] and w["id"] != i]
        found = access(tr, i, n)
        if found:
            x["access"] = found
        out.append(x)
    return {**head(tr), "wave": {**tr.waves[i], "steps": len(steps)}, "from": start, "steps": out}


def gap(row):
    """What a wait that follows no counter is for."""
    op = row["op"]
    return "A gap of a fixed length, which the chip needs between two instructions." if op == "s_nop" else "A hint about when a result will be ready. The wave's results are right without it." if op == "s_delay_alu" else \
        "It waits for something inside the chip that isn't a load or a store."


def strip(tr, start=0, end=None, bins=600):
    """Every wave as a strip of `bins` pieces between two points, for drawing: the most common kind in each, and the lanes that were on.
    The points are steps, or cycles when a card counted them."""
    span = [w["start"] + w["cycles"] for w in tr.waves] if tr.times else [len(s) for s in tr.steps]
    end = min(end or max(span), max(span))
    start = max(0, min(start, end - 1))
    bins = max(1, min(int(bins), 4000, end - start))
    each, out = (end - start) / bins, []
    names = list(amdcore.KINDS)
    for i, steps in enumerate(tr.steps):
        kinds, on = [Counter() for _ in range(bins)], [[0, 0] for _ in range(bins)]
        if tr.times:
            base = tr.waves[i]["start"]
            for r, (at, stall, cycles) in zip(steps, tr.times[i]):
                a, b = base + at, base + at + max(cycles, 1)
                for n in range(max(0, int((a - start) / each)), min(bins, int((b - start - 1e-9) / each) + 1)):
                    kinds[n][tr.rows[r]["kind"]] += min(b, start + (n + 1) * each) - max(a, start + n * each)
        else:
            for n in range(start, min(end, len(steps))):
                b = min(bins - 1, int((n - start) / each))
                if steps[n] >= 0:
                    kinds[b][tr.rows[steps[n]]["kind"]] += 1
                on[b][0] += bin(tr.lanes[i][n]).count("1")
                on[b][1] += tr.wave_size
        out.append({"wave": i, "kinds": [names.index(k.most_common(1)[0][0]) if k else -1 for k in kinds], "lanes": [round(a / b, 3) if b else None for a, b in on] if tr.lanes else None})
    return {**head(tr), "from": start, "to": end, "last": max(span), "bins": bins, "names": names, "strips": out}


def accesses(tr):
    """The memory map as a table: each memory instruction, how its lanes and its turns are spaced, the lines it touches and who else does."""
    all_, out = memory(tr), []
    for (row, space), x in sorted(all_["at"].items(), key=lambda kv: (kv[0][1] == "s", kv[0])):          # scalar loads last: they are mostly the arguments
        r, n = tr.rows[row], x["runs"]
        got = {"row": row, "text": r["text"], "op": r["op"], "line": r["line"], "file": Path(r["file"]).name if r.get("file") else None, "space": space, "how": x["how"], "bytes": x["each"], "runs": n, "lanes": x["lanes"] / n, "waves": len(x["waves"]),
               "place": x["places"].most_common(1)[0][0], "places": len(x["places"]), "pattern": pattern(x["strides"], x["each"]), "strides": [[k, v] for k, v in x["strides"].most_common(6)],
               "again": [[k, v] for k, v in x["again"].most_common(6)]}
        if space in "gs":
            mine = x["touched"]
            got.update(lines=x["lines"] / n, lines_least=x["least"], lines_most=x["most"], lines_needed=x["needed"] / n, touched=len(mine), shared=len(mine & all_["shared"]), fought=len(mine & all_["fought"]))
        out.append(got)
    places = Counter()
    for line in all_["users"]:
        places[home(tr, line * LINE + LINE // 2, "g")[0]] += 1
    buffers = []
    for a in tr.args:
        if a["kind"] == "buffer":
            lines = range(a["at"] // LINE, (a["at"] + a["bytes"] - 1) // LINE + 1)
            mine = [n for n in (all_["users"] if len(lines) > len(all_["users"]) else lines) if n in all_["users"] and lines[0] <= n <= lines[-1]]
            buffers.append({"name": a["name"], "bytes": a["bytes"], "element": a["bytes"] // a["count"], "lines": len(lines), "touched": len(mine), "first": (min(mine) - lines[0]) * LINE if mine else None, "last": (max(mine) - lines[0] + 1) * LINE if mine else None,
                            "shared": sum(n in all_["shared"] for n in mine), "written": sum(n in all_["writers"] for n in mine), "fought": sum(n in all_["fought"] for n in mine), "same_bytes": sum(n in all_["same"] for n in mine),
                            "most_waves": max((len(all_["users"][n]) for n in mine), default=0)})
    return {**head(tr), "line_bytes": LINE, "instructions": out, "buffers": buffers, "waves": len(tr.waves),
            "shared": {"lines": len(all_["shared"]), "of": len(all_["users"]), "written_and_shared": len(all_["fought"]), "same_bytes": len(all_["same"])}}


def picture(tr, buffer, start=None, end=None, bins=400, row=None):
    """One buffer against the waves: for each wave and piece of the buffer, whether it read (1), wrote (2) or both (3); and how many waves use each piece.
    Without a start and an end it is the part that was used."""
    all_ = memory(tr)
    a = next((x for x in tr.args if x["kind"] == "buffer" and x["name"] == buffer), None)
    if not a:
        raise Refused(f"There is no buffer called {buffer}. There is {', '.join(x['name'] for x in tr.args if x['kind'] == 'buffer') or 'none'}.")
    used = [n * LINE - a["at"] for n in all_["users"] if 0 <= n * LINE - a["at"] < a["bytes"]]
    start = max(0, min(used, default=0) if start is None else start) // LINE * LINE
    end = min(a["bytes"], end or max(used, default=0) + LINE)
    if end <= start:
        raise Refused("That part of the buffer is empty.")
    bins = max(1, min(int(bins), 2000, -(-(end - start) // LINE)))
    each = max(LINE, -(-(end - start) // bins) + LINE - 1 & -LINE)
    bins = -(-(end - start) // each)
    out = [[0] * bins for _ in tr.waves]
    for w, moves in enumerate(tr.moves):
        for step, found in moves.items():
            if row is not None and tr.steps[w][step] != row:
                continue
            for space, how, size, _, to in found:
                if space in "gs":
                    for x in to:
                        b = x - a["at"] - start
                        if 0 <= b < end - start:
                            out[w][b // each] |= {"r": 1, "w": 2, "a": 3}[how]
    first = a["at"] // LINE
    lines = [n - first for n in all_["users"] if start <= (n - first) * LINE < end and n >= first]
    most = [0] * bins
    for n in lines:
        b = (n * LINE - start) // each
        most[b] = max(most[b], len(all_["users"][n + first]))
    return {**head(tr), "buffer": buffer, "from": start, "to": end, "bytes": a["bytes"], "each": each, "bins": bins, "waves": out, "sharers": most, "line_bytes": LINE}
