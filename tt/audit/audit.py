"""Write audit.json: what is known, instruction by instruction, of how far ttsim can be trusted.

    python3 tt/audit/audit.py            about five minutes; needs clang++ and what `explorer.py tt-setup` fetched

Six sources, each named in the notes it leaves:
  table     ttsim's own instruction table: what it says it doesn't have
  encoding  ttsim's opcodes and operand bits beside the docs' encoding diagrams
  compare   compare.py: the docs' functional models and ttsim's code, run side by side on the same inputs
  units     units.py: the same for the Matrix Unit, the Scalar Unit, counters, settings, semaphores and bank handovers
  source    comments in ttsim's tensix.cpp where its authors say a hardware behaviour is not modelled or not checked
  issue     known.json: open reports on ttsim's issue tracker, read by hand
Nothing here was run on Tenstorrent hardware.
"""
import concurrent.futures
import datetime
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import compare  # noqa: E402
import drawn  # noqa: E402
import ttcore  # noqa: E402
import units  # noqa: E402

ALIAS = {"ADDGPR": "ADDDMAREG", "SUBGPR": "SUBDMAREG", "MULGPR": "MULDMAREG", "CMPGPR": "CMPDMAREG", "SHIFTGPR": "SHIFTDMAREG", "BITWOPGPR": "BITWOPDMAREG",
         "SETGPR": "SETDMAREG", "SFP_STOCH_RND": "SFPSTOCHRND", **{f"RMWCIB{i}": "RMWCIB" for i in range(4)}}
SAYS = re.compile(r"not modell?ed|not checked|not detected|not simulated", re.I)
ONLY = {"wh": re.compile(r"^(on )?(Blackhole|BH)\b", re.I), "bh": re.compile(r"^(on )?(Wormhole|WH)\b(?! and Blackhole)", re.I)}    # says it is about the other chip
ONLY_READ = " Only its encoding, ttsim's source and the issue tracker were read."


def unmodelled(source):
    """{instruction: [(line, text)]} from the comments in tensix.cpp."""
    lines, out, inside, i = source.split("\n"), {}, None, 0
    head = re.compile(r"^TENSIX_EXECUTE_(\w+)\(")
    while i < len(lines):
        if m := head.match(lines[i]):
            inside = m[1]
        elif re.match(r"^}", lines[i]):
            inside = None
        if not lines[i].strip().startswith("//"):
            i += 1
            continue
        j = i
        while j < len(lines) and lines[j].strip().startswith("//"):
            j += 1
        text = " ".join(x.strip()[2:].strip() for x in lines[i:j])
        op = next((m[1] for x in lines[j:j + 3] if (m := head.match(x))), None) or inside
        if op:
            for part in re.split(r"(?=\bNote: |\bNot checked: )", text):
                if SAYS.search(part):
                    out.setdefault(op, []).append((i + 1, re.sub(r"^(Note|Not checked): (HW erratum(?: TEN-\d+)?)?(?: \(([^)]*)\))?:? ?", lambda m: f"{m[3]}: " if m[3] else "", part).strip()))
        i = j
    return out


def refusals(source):
    """{instruction: how many separate checks end the run with Unsupported or Unimplemented}"""
    out, inside = {}, None
    for line in source.split("\n"):
        if m := re.match(r"^TENSIX_EXECUTE_(\w+)\(", line):
            inside = m[1]
        elif line.startswith("}"):
            inside = None
        if inside:
            out[inside] = out.get(inside, 0) + len(re.findall(r"UnsupportedFunctionality|UnimplementedFunctionality", line))
    return out


def encoding(chip, docs):
    """{instruction: (opcode mismatch or None, documented operands ttsim refuses)}. Instructions with no diagram are left out."""
    names, out = drawn.diagrams(docs), {}
    number = re.compile(r"0x[0-9A-Fa-f]+|\d+")
    for op, x in ttcore.isa(chip).items():
        name = ALIAS.get(op, op)
        drawn = [k for k in (name, name + "b", name + "i") if k in names]
        drawn = drawn or [k for k in names if k.startswith(name + "_") and not k.endswith(("_BH", "_QSR", "_Quasar"))]
        drawn = [k + "_BH" if chip == "bh" and k + "_BH" in names else k for k in drawn] or [k for k in names if chip == "bh" and k == name + "_BH"]
        if not drawn:
            continue
        mine = 0
        for _, hi, lo in x["args"]:
            mine |= ((1 << (hi - lo + 1)) - 1) << lo
        codes, extra = set(), []
        for k in drawn:
            if any(f[0] == 24 and number.fullmatch(f[2]) and int(f[2], 0) != x["opcode"] for f in names[k][0]) and len(drawn) > 1:
                continue                                     # Quasar's version of an instruction with several diagrams
            for f in names[k][0]:
                if f[0] == 24 and number.fullmatch(f[2]):
                    codes.add(int(f[2], 0))
                elif f[0] < 24 and not number.fullmatch(f[2]) and ((1 << f[1]) - 1) << f[0] & ~mine and f[2] not in extra:
                    extra.append(f[2])
        wrong = codes and x["opcode"] not in codes
        out[op] = (f"ttsim's opcode is {x['opcode']:#04x}. The docs' diagram says {', '.join(f'{c:#04x}' for c in sorted(codes))}." if wrong else None, extra)
    return out


def spans(modes):
    """Mod1=1, Mod1=2, Mod1=3 as Mod1 1–3; anything longer as it is."""
    modes = list(dict.fromkeys(re.sub(r" (argmin|inverted)$", "", m) for m in modes))     # SFPSWAP's modes were each run three ways
    simple = [re.fullmatch(r"(\w+)=(\d+)", m) for m in modes]
    if not all(simple) or len({m[1] for m in simple}) > 1:
        return ", ".join(modes[:6]) + (f" and {len(modes) - 6} more" if len(modes) > 6 else "")
    nums, parts = sorted(int(m[2]) for m in simple), []
    for n in nums:
        if parts and parts[-1][1] == n - 1:
            parts[-1][1] = n
        else:
            parts.append([n, n])
    return simple[0][1] + " " + ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in parts)


MODE_CHECK = re.compile(r"\b(instr_mod|clear_mode|reset|rwc_cr|wait_sem_cond|no_op|setvalid|max_pool_index_en)=")     # ttsim's names for the bits that pick a mode


def unit_notes(op, rows, extra):
    """(state, notes, extra fields) of one instruction units.py ran, or None when no run had a documented result to compare."""
    settings = {id(r): sum(int(w.split(" × ")[0]) for w in r["why"] if "[a setting]" in w) for r in rows}
    done, stops = [r for r in rows if r["same"] + r["differ"] > r["waited"]], [r for r in rows if r["refused"] > settings[id(r)]]
    if not done:
        return None
    wrong, never = [r for r in rows if r["differ"]], [r for r in stops if r not in done]
    cause = {r["mode"]: max(((int(w.split(" × ")[0]), w.split(" × ", 1)[1]) for w in r["why"] if "[a setting]" not in w)) for r in never}
    unsure = [r for r in never if not MODE_CHECK.search(cause[r["mode"]][1]) and cause[r["mode"]][0] < 0.6 * (r["refused"] - settings[id(r)])]    # no one check stands out, so a rarer case might run
    never = [r for r in never if r not in unsure]
    left, notes, more = units.LEFT.get(op), [], {"compared": sum(r["same"] + r["differ"] for r in rows)}
    if wrong:
        notes.append(f"Results differ from the docs' model in {spans([r['mode'] for r in wrong]) or 'some runs'}. First case: {wrong[0]['first']}")
    same, waited = sum(r["same"] for r in done), sum(r["waited"] for r in done)
    notes.append(f"Same as the docs' model in {'all ' if not wrong else ''}{same - waited:,} random cases that ttsim finished" + (f", and in {waited:,} where both wait" if waited else "")
                 + (f" ({spans([r['mode'] for r in done])})" if done[0]["mode"] else "") + ". Registers, counters, settings, semaphores and bank ownership were all checked, also for changes that shouldn't happen.")
    if any(r["mode"] for r in rows):
        more["modes"] = rows[0]["fields"]
    if never:
        notes.append(f"The docs define {spans([r['mode'] for r in never])}, but ttsim stopped in every case we tried.")
        more["refused"] = sorted(r["mode"] for r in never)
    if unsure:
        notes.append(f"No case with {spans([r['mode'] for r in unsure])} finished: ttsim stopped, but at various checks, so others may run.")
    reasons = {}
    for r in done:
        for w in r["why"]:
            n, text = w.split(" × ", 1)
            text = re.sub(r"^(\[a setting\] )?\w+: \w+: |0x[0-9a-f]+", lambda m: "" if ":" in m[0] else "…", text)
            text = re.sub(r"\b(dst|dst_row|src_[ab]_row|src_row|srca|srcb)=\d+", r"\1=…", text)
            reasons[text] = reasons.get(text, 0) + int(n)
    if reasons:
        top = sorted(reasons, key=lambda t: -reasons[t])
        notes.append("In the modes it runs, ttsim also stopped at some values or settings. The most common checks: " + "; ".join(top[:4]) + (f"; and {len(top) - 4} more" if len(top) > 4 else "") + ".")
    if any(r["bias"] for r in rows):
        notes.append(f"{units.BIAS} Seen in {sum(r['bias'] for r in rows):,} runs.")
    if left:
        notes.append(left)
    partial = stops or any(settings.values()) or left or extra or any(r["bias"] for r in rows)
    return "differs" if wrong else "partial" if partial else "same", [{"from": "units", "text": t} for t in notes], more


def one_chip(chip, trials, docs, source, known):
    ran, codes = compare.compare(chip, trials), encoding(chip, docs)
    others = units.compare(chip, trials)
    said, checks = unmodelled(source), refusals(source)
    pages = docs / "TensixTile/TensixCoprocessor"
    out = {}
    for op, x in ttcore.isa(chip).items():
        page = ALIAS.get(op, op)
        notes, state = [], "read"
        entry = {"page": page if (pages / f"{page}.md").exists() else None}
        if x["unsupported"]:
            state = "missing"
            notes.append({"from": "table", "text": "ttsim doesn't have this instruction and stops when it meets one. "
                          + ("The docs describe it." if entry["page"] else "The docs don't describe it either.")})
        wrong_code, extra = codes.get(op, (None, []))
        if wrong_code:
            notes.append({"from": "encoding", "text": wrong_code})
            state = "differs"
        if extra and not x["unsupported"]:
            notes.append({"from": "encoding", "text": f"The docs give this instruction the operand{'s' * (len(extra) > 1)} {', '.join(extra)}. ttsim takes {'them' if len(extra) > 1 else 'it'} only in part or not at all, and stops otherwise."})
        rows = ran.get(op)
        if rows and not x["unsupported"]:
            works = [r for r in rows if r["same"]]
            never = [r for r in rows if not r["same"] and not r["differ"] and r["refused"]]
            wrong = [r for r in rows if r["differ"]]
            entry["compared"] = sum(r["same"] + r["differ"] for r in rows)
            state = "differs" if wrong or state == "differs" else "partial" if never or extra else "same"
            if wrong:
                notes.append({"from": "compare", "text": f"Results differ from the docs' model in {spans([r['mode'] for r in wrong])}. First case: {wrong[0]['first']}"})
            if works:
                notes.append({"from": "compare", "text": f"Same as the docs' model in all {sum(r['same'] for r in works):,} random cases of 32 lanes that ttsim ran"
                              + (f" ({spans([r['mode'] for r in works])})." if "=" in works[0]["mode"] else ".")})
            if never:
                notes.append({"from": "compare", "text": f"The docs define {spans([r['mode'] for r in never])}, but ttsim stops there."})
                entry["refused"] = sorted({r["mode"].split(" argmin")[0].split(" inverted")[0] for r in never})
        elif not x["unsupported"] and op in others and (got := unit_notes(op, others[op], extra)):
            state = "differs" if state == "differs" else got[0]
            notes += got[1]
            entry.update(got[2])
        elif not x["unsupported"]:
            notes.append({"from": "read", "text": units.WHY_NOT[op] + ONLY_READ + (f" ttsim's code has {checks[op]} checks that stop the run on a setting it doesn't support." if checks.get(op, 0) > 1 else "")})
        for line, text in said.get(op, []):
            if ONLY[chip].match(text):
                continue
            text = text if len(text) < 700 else text[:700].rsplit(" ", 1)[0] + " …"
            notes.append({"from": "source", "text": text, "line": line})
        for k in known:
            if op in k["ops"] and chip in k["chips"]:
                notes.append({"from": "issue", "text": k["text"], "url": k["url"]})
        entry.update(state=state, notes=notes)
        out[op] = entry
    return out


def main():
    trials = int(sys.argv[1]) if len(sys.argv) > 1 else 1500
    docs, source = ttcore.docs(), (ttcore.source_dir() / "src/tensix.cpp").read_text()
    known = json.loads((HERE / "known.json").read_text())
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        chips = dict(zip(ttcore.CHIPS, pool.map(lambda c: one_chip(c, trials, docs, source, known), ttcore.CHIPS)))
    out = {"made": datetime.date.today().isoformat(), "ttsim": ttcore.TTSIM, "docs": ttcore.DOCS, "trials": trials, "chips": chips}
    (HERE / "audit.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    for chip, ops in chips.items():
        count = {}
        for x in ops.values():
            count[x["state"]] = count.get(x["state"], 0) + 1
        print(chip, len(ops), count, "compared cases:", sum(x.get("compared", 0) for x in ops.values()))


if __name__ == "__main__":
    try:
        main()
    except drawn.NoDiagrams as err:
        sys.exit(str(err))
