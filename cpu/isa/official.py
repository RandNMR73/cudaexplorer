"""What Arm and Intel publish about their own instructions, as open data, laid beside LLVM's. Both are facts only: names, bits and extensions.

    python3 cpu/isa/official.py --fetch                 download both into a new folder, check them, derive, and delete them (7 MB)
    python3 cpu/isa/official.py --arm DIR --xed DIR     derive from copies already unpacked

Writes data/more/arm64-arm.json.gz and x86_64-xed.json.gz. Nothing in the downloads is run. The licences are in THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE)] * (str(HERE) not in sys.path)
DATA = HERE / "data"
ARM = {"version": "2026-12", "licence": "BSD-3-Clause", "url": "https://developer.arm.com/-/cdn-downloads/permalink/Exploration-Tools-OS-Machine-Readable-Data/AARCHMRS_BSD/AARCHMRS_OPENSOURCE_A_profile_FAT-2026-12.tar.gz",
       "sha256": "f94cb5d1e849b33bf20a72ad5a0a29db0f161caadfb10e6e035707bc24a337be"}
XED = {"version": "v2026.11.29", "licence": "Apache-2.0", "url": "https://github.com/intelxed/xed", "commit": "65b44abb914477fa25fbe78f0dcc6abd4d6586f1"}


# ---------------------------------------------------------------- Arm

def said(c):
    """A condition as words: "FEAT_AdvSIMD and FEAT_FP16". Empty when there is none."""
    t = c.get("_type") if c else None
    if t == "AST.BinaryOp":
        a, b = said(c["left"]), said(c["right"])
        if not a or not b:
            return a or b
        word = {"&&": "and", "||": "or"}.get(c["op"], c["op"])
        wrap = lambda x: f"({x})" if word == "and" and " or " in x and not x.startswith("(") else x  # noqa: E731
        return a if a == b else f"{wrap(a)} {word} {wrap(b)}"
    if t == "AST.Function" and c["name"] == "IsFeatureImplemented":
        return c["arguments"][0]["value"]
    if t == "AST.UnaryOp":
        return "not " + said(c["expr"])
    return ""


def arm_rows(folder):
    """[(mask, value, name, features, fields)] for every A64 instruction. Fields are [name, high bit, width, its fixed value or None]."""
    d, out = json.loads((folder / "Instructions.json").read_text()), []

    def walk(n, above):
        cond = " and ".join(dict.fromkeys(x for x in (above, said(n.get("condition"))) if x))
        if n["_type"] == "Instruction.Instruction":
            mask = value = 0
            fields = []
            for v in n["encoding"]["values"]:
                low, width, bits = v["range"]["start"], v["range"]["width"], v["value"]["value"].strip("'")
                for i, b in enumerate(bits):
                    if b in "01":
                        mask |= 1 << low + width - 1 - i
                        value |= int(b) << low + width - 1 - i
                if v["_type"].endswith(".Field"):
                    fields.append([v["name"], low + width - 1, width, int(bits, 2) if set(bits) <= {"0", "1"} else None])
            out.append((mask, value, n["name"], cond, fields))
        for k in n.get("children") or []:
            walk(k, cond)
    walk(next(x for x in d["instructions"] if x["name"] == "A64"), "")
    return out, d["_meta"]


def arm(folder, forms):
    """{LLVM's form: Arm's row} by the bits of each form's example: the row whose fixed bits it has, the one with most of them if several."""
    rows, meta = arm_rows(folder)
    by = defaultdict(list)                                  # a word can only match a row with the same fixed bits, so sort rows by mask
    for r in rows:
        by[r[0]].append(r)
    index = {m: {r[1]: r for r in rs} for m, rs in by.items()}
    got = {}
    for f in forms:
        hits = [t[v] for m, t in index.items() if (v := f["word"] & m) in t]
        if hits:
            got[f["op"]] = max(hits, key=lambda r: bin(r[0]).count("1"))
    return got, rows, meta


# ---------------------------------------------------------------- XED

PREFIX = {"V66": 1, "VF3": 2, "VF2": 3, "VNP": 0, "osz_refining_prefix": 1, "66_prefix": 1, "f3_refining_prefix": 2, "refining_f3": 2, "f2_refining_prefix": 3, "refining_f2": 3, "no_refining_prefix": 0}
MAPS = {"V0F": 1, "V0F38": 2, "V0F3A": 3, **{f"MAP{n}": n for n in range(4, 8)}, "XMAP8": 8, "XMAP9": 9, "XMAPA": 10}
LONG = {"VL128": 0, "VL256": 1, "VL512": 2}
KEYS = {"ICLASS", "CPL", "ISA_SET", "EXTENSION", "FLAGS", "UNAME", "CATEGORY"}


def pattern(text):
    """What a pattern asks of the bytes: a dict of the parts wanted() reads. None for one that 64-bit code can't have."""
    kind = "vex" if " VV1 " in f" {text} " else "evex" if " EVV " in f" {text} " else "xop" if " XOPV " in f" {text} " else "legacy"
    want, codes, bits = {"kind": kind, "map": 0}, [], ""
    for t in text.split():
        if t in ("not64", "mode32", "mode16"):
            return None
        if re.fullmatch(r"0x[0-9A-Fa-f]{2}", t):
            codes.append(int(t, 16))
        elif re.fullmatch(r"0b[01_]+", t):
            bits += t[2:].replace("_", "")
        elif t in PREFIX:
            want["pp"] = PREFIX[t]
        elif t in MAPS:
            want["map"] = MAPS[t]
        elif t in LONG:
            want["L"] = LONG[t]
        elif t in ("W0", "W1", "norexw_prefix", "rexw_prefix"):
            want["W"] = int(t in ("W1", "rexw_prefix"))
        elif t in ("NO_SCC_NF0", "NO_SCC_NF1"):
            want["NF"] = int(t[-1])
        elif t in ("rex2_refining_prefix", "norex2_prefix"):
            want["rex2"] = t[0] == "r"
        elif t in ("lock_prefix", "nolock_prefix"):
            want["lock"] = t == "lock_prefix"
        elif m := re.fullmatch(r"(MOD|REG|RM|SRM)\[0b([01]+)\]", t):
            want[m[1]] = int(m[2], 2)
        elif m := re.fullmatch(r"(MOD|REG|RM|BCRC|ND|NF|ZEROING|MASK|SRM)(!?=)(\d+)", t):
            want[m[1] + ("!" if m[2] == "!=" else "")] = int(m[3])
        elif m := re.fullmatch(r"SCC(\d+)", t):
            want["SCC"] = int(m[1])
    if bits:
        codes.append(int(bits.ljust(8, "0"), 2))
        want["low3"] = len(bits) == 5
    if kind == "legacy" and codes and codes[0] == 0x0F and len(codes) > 1:
        codes.pop(0)
        want["map"] = 1
        if codes[0] in (0x38, 0x3A) and len(codes) > 1:
            want["map"] = {0x38: 2, 0x3A: 3}[codes.pop(0)]
    if not codes:
        return None
    want["opcode"], want["rest"] = codes[0], codes[1:]
    return want


def xed_rows(folder):
    """[(what its pattern asks, the fields of its block, its short name)] for every pattern in the instruction files, without what other files remove."""
    rows, gone = [], set()
    for f in sorted((folder / "datafiles").rglob("*.txt")):
        text = re.sub(r"\\\n", " ", f.read_text(errors="replace"))
        gone |= set(re.findall(r"^UDELETE\s*:\s*(\S+)", text, re.M))
        for block in re.findall(r"^\{(.*?)^\}", text, re.M | re.S):
            if "ICLASS" not in block:
                continue
            got, asks = {}, None
            for line in block.splitlines():
                m = re.match(r"\s*([A-Z_0-9]+)\s*:\s*(.*?)\s*(?:#.*)?$", line)
                if not m:
                    continue
                if m[1] == "PATTERN":
                    asks = pattern(m[2])
                    if asks:
                        rows.append([asks, got, ""])
                elif m[1] == "IFORM" and asks:
                    rows[-1][2] = m[2]
                elif m[1] in KEYS:
                    got[m[1]] = m[2]
    return [r for r in rows if r[1].get("UNAME") not in gone]


def bytes_of(code):
    """The same parts of one instruction's bytes."""
    import x86
    got = x86.parts(code)
    f = {n: v for p in got["parts"] for n, _, _, v, _ in p["fields"]}
    pre = {int(p["hex"], 16) for p in got["parts"] if p["name"] == "prefix"}
    out = {"kind": "legacy" if got["kind"] == "rex2" else got["kind"], "map": got["map"], "opcode": got["opcode"], "W": f.get("W", 0), "lock": 0xF0 in pre, "rex2": got["kind"] == "rex2",
           "pp": f["pp"] if "pp" in f else 2 if 0xF3 in pre else 3 if 0xF2 in pre else 1 if 0x66 in pre else 0, "L": f.get("L", f.get("L'L")), "MASK": f.get("aaa"), "ZEROING": f.get("z"), "BCRC": f.get("b"), "MOD": f.get("mod"), "REG": f.get("reg"), "RM": f.get("rm"), "SRM": got["opcode"] & 7}
    at = next(p["at"] + 1 for p in got["parts"] if p["name"] == "opcode")
    out["after"] = list(code[at:])                                      # a second fixed byte is ModRM as a whole
    if out["kind"] == "evex" and out["map"] == 4:                       # APX uses the same bits for other things
        out |= {"ND": f["b"], "NF": f["aaa"] >> 2 & 1}
        out["SCC"] = code[next(p["at"] for p in got["parts"] if p["name"] == "EVEX") + 3] & 15
        out["BCRC"] = out["MASK"] = out["ZEROING"] = None
    return out


def fits(want, have):
    """How many things the pattern asks for that the bytes have, or 0 when one is not so."""
    if want["kind"] != have["kind"] or want["map"] != have["map"] or (want["opcode"] ^ have["opcode"]) & (0xF8 if want.get("low3") else 0xFF):
        return 0
    if want["rest"] and have["after"][:len(want["rest"])] != want["rest"]:
        return 0
    n = 1 + 3 * len(want["rest"])
    for k, v in want.items():
        if k in ("kind", "map", "opcode", "rest", "low3"):
            continue
        h = have.get(k.rstrip("!"))
        if h is None:
            continue
        if k == "L" and have["kind"] == "evex" and have["BCRC"] and have["MOD"] == 3:
            continue                                                    # rounding: the length bits say how to round
        if k == "lock" or k == "MASK":
            h, v = bool(h), bool(v)
        if (h == v) == k.endswith("!"):
            return 0
        n += 1
    return n


ACTION = {"mod": "sets", "0": "clears", "1": "sets to 1", "u": "leaves undefined", "tst": "reads", "ah": "sets", "pop": "sets"}


def flags_of(text):
    """XED's flag line as [[when, {what it does: [flags]}]]. "OF-0 CF-TST" becomes {"clears": ["OF"], "reads": ["CF"]}."""
    out = []
    for when, sure, rows in re.findall(r"(?:(\w+)\s+)?(MUST|MAY|READONLY)\s*\[([^\]]*)\]", text or ""):
        got = {}
        for x in rows.split():
            name, _, act = x.rpartition("-")
            if not re.fullmatch(r"(?i)(of|sf|zf|af|pf|cf|df|if|tf|fc[0-3])", name):
                continue
            name = name.upper().replace("FC", "C")
            act = ACTION.get(act.lower(), act.lower())
            got.setdefault("may set" if act == "sets" and sure == "MAY" else act, []).append(name)
        if got:
            out.append([{"IMM0": "by 0", "IMM1": "by 1", "IMMX": "by more", "REP": "repeated", "NOREP": "not repeated"}.get(when.upper(), when.lower()), got])
    return out


def squash(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


# The same instruction under two names: LLVM's page, then XED's class.
ALIAS = {("movabs", "mov"), ("imulzu", "imul"), ("bextr", "bextrxop"), ("retf", "retfar"), ("retfq", "retfar"), ("lcall", "callfar"), ("ljmp", "jmpfar"), ("mov", "movcr"), ("mov", "movdr"), ("pcmpestriq", "pcmpestri64"),
         ("pcmpestrmq", "pcmpestrm64"), ("vpcmpestriq", "vpcmpestri64"), ("vpcmpestrmq", "vpcmpestrm64"), ("fcompi", "fcomip"), ("fucompi", "fucomip"), ("sysexitq", "sysexit"), ("sysretq", "sysret64"), ("vpextrw", "vpextrwc5"),
         ("wait", "fwait"), ("xlatb", "xlat"), ("xstorerng", "xstore"), ("vbitrevb", "vbitrev"), ("setzucc", "setno"), ("cmpccxadd", "cmpnzxadd")}


def alike(form, row):
    """Whether a pattern's name is the form's: ICLASS has endings of its own, as in CMPSD_XMM, JNLE and REP_MOVSB."""
    names = {squash(form["m"]), squash(form["text"].split()[0])}
    a = re.sub(r"_(XMM|NEAR|FAR|LOCK|APX|SSE4|64)$", "", re.sub(r"^REPN?E?_", "", row[1]["ICLASS"]))
    return squash(a) in names or squash(row[1]["ICLASS"]) in names or (form["m"], squash(row[1]["ICLASS"])) in ALIAS


def xed(folder, forms):
    """{LLVM's form: XED's row}. A form takes the pattern that asks for most of what its bytes have, one of its own name if there is one."""
    rows, by, got, odd = xed_rows(folder), defaultdict(list), {}, []
    for r in rows:
        for low in range(8) if r[0].get("low3") else [0]:
            by[r[0]["kind"], r[0]["map"], r[0]["opcode"] + low].append(r)
    for f in forms:
        try:
            have = bytes_of(bytes.fromhex(f["hex"]))
        except ValueError:
            continue
        hits = [(alike(f, r), n, r) for r in by[have["kind"], have["map"], have["opcode"]] if (n := fits(r[0], have))]
        if not hits:
            continue
        best = max(hits, key=lambda x: x[:2])
        same = {(r[1]["ICLASS"], r[1].get("ISA_SET"), r[1].get("FLAGS")) for a, n, r in hits if (a, n) == best[:2]}
        if best[0]:
            got[f["op"]] = best[2]
        if not best[0] or len(same) > 1:
            odd.append((f["op"], f["m"], best[0], sorted(map(str, same))))
    return got, rows, odd


# ---------------------------------------------------------------- what is kept

# Where XED shows that the extension our rule worked out from the encoding is wrong. Every other pair of the two was looked at and says the same.
RIGHT = {"APX_F_KOPB": ["apx", "avx512dq"], "APX_F_KOPW": ["apx", "avx512f"], "APX_F_KOPD": ["apx", "avx512bw"], "APX_F_KOPQ": ["apx", "avx512bw"], "APX_F_CMPCCXADD": ["apx", "cmpccxadd"], "APX_F_USER_MSR": ["apx", "usermsr"], "MSR_IMM": ["msr-imm"],
         "APX_F_MSR_IMM": ["apx", "msr-imm"], "APX_F_AMX": ["amx-tile", "apx"], "APX_F_AMX_BASE": ["amx-tile", "apx"], "APX_F_AMX_MOVRS": ["amx-movrs", "apx"], "SSE2": ["sse2"], "SSE": ["sse"], "SSE4": ["sse4.1"], "SSEMXCSR": ["sse"],
         "VTX": ["vmx"], "VMFUNC": ["vmx"], "APX_F_VMX": ["apx", "vmx"], "SMX": ["smx"], "SMAP": ["smap"], "LKGS": ["lkgs"], "FRED": ["fred"], "TDX": ["tdx"], "PBNDKB": ["pbndkb"], "WBNOINVD": ["wbnoinvd"], "SEP": ["sep"]}


def features_of(text):
    """Arm's condition without what it says twice, in the order it says it."""
    seen = []
    for x in re.split(r" and (?![^(]*\))", text.removesuffix(" and not ").strip()):
        if x and x != "not" and x not in seen:
            seen.append(x)
    return " and ".join(seen)


def arm_table(folder, forms):
    got, rows, meta = arm(folder, forms)
    out = {}
    for f in forms:
        if f["op"] not in got:
            continue
        _, _, name, cond, fields = got[f["op"]]
        x = out[f["op"]] = {"name": name, "needs": features_of(cond)}
        theirs, mine = {tuple(range(h, h - w, -1)): n for n, h, w, _ in fields}, {}
        for n, bits, *_ in f["fields"]:
            mine[n] = theirs.get(tuple(bits), n)
        used = {b for _, bits, *_ in f["fields"] for b in bits}
        fixed = [[n, h - w + 1, w, v] for n, h, w, v in fields if v is not None and not used & set(range(h - w + 1, h + 1))]
        names = [*mine.values(), *(r[0] for r in fixed)]
        if len(set(mine.values())) == len(mine) and (other := {a: b for a, b in mine.items() if a != b}):
            x["names"] = other
        if fixed and len(set(names)) == len(names):
            x["fixed"] = fixed
    return {"arch": "arm64", "source": {"id": "arm", "title": "Arm's A-profile specification, open-source edition", "version": f"{meta['version']['ref'].split('_')[0]} (build {meta['version']['build']})", "url": ARM["url"], "licence": ARM["licence"], "detail": f"SHA-256 {ARM['sha256']}. Names, bits and features only."},
            "official": out}, f"{len(out):,} of {len(forms):,} forms, from {len(rows):,} encodings"


def xed_table(folder, forms):
    got, rows, _ = xed(folder, forms)
    out = {}
    for f in forms:
        if f["op"] not in got:
            continue
        want, r, short = got[f["op"]]
        where = r.get("ISA_SET") or r["EXTENSION"]
        x = out[f["op"]] = {"name": short or r["ICLASS"], "needs": where}
        if f.get("by") == "rule" and where in RIGHT and sorted(f["ext"]) != RIGHT[where] and not ("mmx" in f["text"] or re.search(r"\bmm\d", f["text"])):
            x["ext"] = RIGHT[where]
        if flags := flags_of(r.get("FLAGS")):
            x["flags"] = flags
        if r.get("CPL") == "0":
            x["privileged"] = True
    return {"arch": "x86_64", "source": {"id": "xed", "title": "Intel XED's instruction tables", "version": XED["version"], "url": XED["url"], "licence": XED["licence"], "detail": f"Commit {XED['commit']}. Names, extensions, flags and privilege only."}, "official": out}, f"{len(out):,} of {len(forms):,} forms, from {len(rows):,} patterns"


def save(table, name):
    path = DATA / "more" / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(gzip.compress(json.dumps(table, separators=(",", ":"), sort_keys=True).encode(), 9, mtime=0))
    print(f"  {path.relative_to(HERE.parents[1])}, {path.stat().st_size // 1000} kB")


def forms_of(arch):
    return json.loads(gzip.decompress((DATA / f"{arch}.json.gz").read_bytes()))["forms"]


def fetch(tmp):
    """Both, unpacked in folders of their own. Arm's must have the checksum above, and XED's is taken at one commit."""
    a, x = tmp / "arm", tmp / "xed"
    a.mkdir(), x.mkdir()
    pack = tmp / "arm.tar.gz"
    subprocess.run(["curl", "-sSfL", "--max-filesize", "100000000", "-o", str(pack), ARM["url"]], check=True)
    if (got := hashlib.sha256(pack.read_bytes()).hexdigest()) != ARM["sha256"]:
        raise SystemExit(f"Arm's file has changed: its SHA-256 is {got}. Read its licence again, then change the one in official.py.")
    subprocess.run(["tar", "xzf", str(pack), "-C", str(a), "Instructions.json", "docs/notice.html"], check=True)
    pack.unlink()
    git = ["git", "-C", str(x), "-c", "core.hooksPath=/dev/null"]
    for c in (["init", "-q"], ["remote", "add", "origin", XED["url"] + ".git"], ["config", "core.sparseCheckout", "true"]):
        subprocess.run([*git, *c], check=True)
    (x / ".git/info").mkdir(exist_ok=True)
    (x / ".git/info/sparse-checkout").write_text("/datafiles/\n/LICENSE\n")
    subprocess.run([*git, "fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", XED["commit"]], check=True)
    subprocess.run([*git, "checkout", "-q", "FETCH_HEAD"], check=True)
    return a, x


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--arm", type=Path)
    p.add_argument("--xed", type=Path)
    a = p.parse_args()
    if not (a.fetch or a.arm or a.xed):
        p.error("say --fetch, or where the unpacked copies are")
    with tempfile.TemporaryDirectory(prefix="isa-official-") as tmp:
        where = fetch(Path(tmp)) if a.fetch else (a.arm, a.xed)
        for folder, make, arch, name in zip(where, (arm_table, xed_table), ("arm64", "x86_64"), ("arm64-arm.json.gz", "x86_64-xed.json.gz")):
            if folder:
                table, how = make(folder, forms_of(arch))
                print(f"{table['source']['title']} {table['source']['version']}: {how}")
                save(table, name)


if __name__ == "__main__":
    main()
