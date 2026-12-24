"""Turns LLVM's raw forms into what a page shows: its name, the extensions it needs, its size, ARM's bit fields, and the C that becomes it."""
from __future__ import annotations

import re
from collections import defaultdict

import x86

FP = r"(ps|pd|ph|ss|sd|sh)"


def page(arch, form):
    """The name on the form's page: conditions are folded, so that jne and je share `jcc`, and vcmpltps and vcmpeqps share `vcmpps`."""
    n = re.sub(r"^\{\w+\} ", "", form["plain"]).split()[0]
    if arch == "arm64":
        return {"b.ne": "b.cond", "bc.ne": "bc.cond"}.get(n, n)
    op = form["op"]
    for rx, name in ((r"JCC_", "jcc"), (r"SETZUCC", "setzucc"), (r"SETCC", "setcc"), (r"CFCMOV", "cfcmovcc"), (r"CMOV\d", "cmovcc"), (r"CCMP", "ccmpcc"), (r"CTEST", "ctestcc"), (r"CMPCCXADD", "cmpccxadd")):
        if re.match(rx, op):
            return name
    n = re.sub(rf"^(v?cmp)lt{FP}$", r"\1\2", n)
    return re.sub(r"^vp(cmp|com)l[te](u?[bwdq])$", r"vp\1\2", n)


# ---------------------------------------------------------------- extensions

def arm_needs(said):
    """LLVM's sentence as a list where every entry must hold: a name, or a list of which one is enough. `a+b` means both."""
    said = said.removeprefix("instruction requires: ")
    if not said:
        return []
    if said.startswith("expected"):
        return ["system registers"]
    said = re.sub(r"\((\S+) and (\S+)\)", r"\1+\2", said)
    out, words = [], said.split()
    i = 0
    while i < len(words):
        one = [words[i]]
        while i + 2 < len(words) and words[i + 1] == "or":
            one.append(words[i + 2])
            i += 2
        out.append(one if len(one) > 1 else one[0])
        i += 1
    return out


# x86's assembler takes any instruction for any chip, so these come from clang's intrinsics where one exists and from the rules below
# elsewhere. build.py compares the two wherever both speak.
NAMED = [
    (r"(aes(enc|dec)\w*kl|encodekey\d+|loadiwkey)", "kl"), (r"aes\w+", "aes"), (r"pclmulqdq", "pclmul"), (r"sha(1|256)\w+", "sha"), (r"gf2p8\w+", "gfni"), (r"(extrq|insertq|movnts[sd])", "sse4a"),
    (r"(addsubp[sd]|h(add|sub)p[sd]|lddqu|mov(d|sh|sl)dup|fisttp)", "sse3"), (r"(monitor|mwait)", "sse3"), (r"(monitorx|mwaitx)", "mwaitx"), (r"(pshufb|ph(add|sub)(d|w|sw)|psign[bwd]|pmulhrsw|pabs[bwd]|palignr|pmaddubsw)", "ssse3"), (r"(pcmpgtq|pcmp[ei]str\w+)", "sse4.2"), (r"crc32", "crc32"),
    (r"(blendv?p[sd]|dpp[sd]|extractps|insertps|movntdqa|mpsadbw|packusdw|pblendvb|pblendw|pcmpeqq|pextr[bdq]|pinsr[bdq]|phminposuw|pmaxs[bd]|pmaxu[wd]|pmins[bd]|pminu[wd]|pmov[sz]x\w+|pmuldq|pmulld|ptest|round[ps][sd])", "sse4.1"),
    (r"popcnt", "popcnt"), (r"lzcnt", "lzcnt"), (r"(andn|bextr|blsi|blsr|blsmsk|tzcnt)", "bmi"), (r"(bzhi|mulx|pdep|pext|rorx|sarx|shlx|shrx)", "bmi2"), (r"(blc|bls|t1m|tzm)\w+", "tbm"), (r"ad[co]x", "adx"), (r"movbe", "movbe"), (r"rdrand", "rdrnd"), (r"rdseed", "rdseed"), (r"cmpxchg16b", "cx16"), (r"cmpxchg8b", "cx8"),
    (r"x(begin|end|abort|test)", "rtm"), (r"clflushopt", "clflushopt"), (r"clwb", "clwb"), (r"cldemote", "cldemote"), (r"clzero", "clzero"), (r"ptwrite", "ptwrite"), (r"rdpid", "rdpid"), (r"(rd|wr)(fs|gs)base", "fsgsbase"), (r"(rd|wr)pkru", "pku"), (r"invpcid", "invpcid"), (r"serialize", "serialize"), (r"hreset", "hreset"), (r"x(sus|res)ldtrk", "tsxldtrk"), (r"(tpause|umwait|umonitor)", "waitpkg"),
    (r"xsaveopt(64)?", "xsaveopt"), (r"xsavec(64)?", "xsavec"), (r"x(save|rstor)s(64)?", "xsaves"), (r"x(save|rstor)(64)?|x[gs]etbv", "xsave"), (r"fx(save|rstor)(64)?", "fxsr"), (r"(incssp[dq]|rdssp[dq]|saveprevssp|rstorssp|wru?ss[dq]|setssbsy|clrssbsy)", "shstk"), (r"(clui|stui|testui|uiret|senduipi)", "uintr"), (r"enqcmds?", "enqcmd"), (r"movdiri", "movdiri"), (r"movdir64b", "movdir64b"),
    (r"(aadd|aand|aor|axor)", "raoint"), (r"cmpccxadd", "cmpccxadd"), (r"prefetchit[01]", "prefetchi"), (r"prefetchrst2|movrs[bwdq]?", "movrs"), (r"prefetchwt1", "prefetchwt1"), (r"prefetchw?", "prfchw"), (r"prefetch\w+", "sse"), (r"u(rd|wr)msr", "usermsr"), (r"(rd|wr)msrlist", "msrlist"), (r"wrmsrns", "wrmsrns"), (r"rdpru", "rdpru"), (r"(llwpcb|slwpcb|lwpins|lwpval)", "lwp"), (r"(ldtilecfg|sttilecfg|tile(release|zero|loadd|loaddt1|stored))", "amx-tile"),
    (r"tdpb[su]{2}d", "amx-int8"), (r"tdpbf16ps", "amx-bf16"), (r"tdpfp16ps", "amx-fp16"), (r"tcmm\w+", "amx-complex"), (r"tileloaddrs(t1)?", "amx-movrs"), (r"(tcvtrow\w+|tilemovrow)", "amx-avx512"), (r"tdp[bh]\w+", "amx-fp8"), (r"xstorerng|xcrypt\w+|xsha\w+|montmul", "padlock"), (r"(enclu|encls|enclv)", "sgx"), (r"[ls]fence|ldmxcsr|stmxcsr", "sse2"), (r"mfence|clflush|movnti|pause", "sse2"),
    (r"p(f[a-z]\w*|i2f[dw]|avgusb|mulhrw|swapd)|femms", "3dnow"), (r"(rdtscp)", "rdtscp"), (r"cmovcc", "cmov"), (r"vm(run|load|save|mcall)|clgi|stgi|skinit|invlpga", "svm"), (r"invlpgb|tlbsync", "invlpgb"), (r"(psmash|pvalidate|rmp\w+)", "snp"), (r"pconfig|pbndkb", "pconfig"), (r"sfence|maskmovq|movntq|movntps", "sse"),
]
VEX = [
    (r"vfn?m(add|sub)(132|213|231)?\w+|vfm(addsub|subadd)\w+", lambda n: "fma" if re.search(r"132|213|231", n) else "fma4"), (r"vcvtph2ps|vcvtps2ph", "f16c"), (r"vgather\w+|vpgather\w+", "avx2"), (r"(vbroadcasti128|vextracti128|vinserti128|vpblendd|vpbroadcast\w+|vperm(d|q|ps|pd|2i128)|vpmaskmov[dq]|vps[lr][la]v[dq])", "avx2"),
    (r"vpdp(busd|wssd)s?", "avxvnni"), (r"vpdpb\w+", "avxvnniint8"), (r"vpdpw\w+", "avxvnniint16"), (r"vpmadd52\w+", "avxifma"), (r"vsha512\w+", "sha512"), (r"vsm3\w+", "sm3"), (r"vsm4\w+", "sm4"), (r"vbcst\w+|vcvtne\w+", "avxneconvert"), (r"k(and|andn|or|xor|xnor|not|mov|ortest)w|kunpckbw|kshift[lr]w", "avx512f"), (r"k\w+b|kaddw|ktestw", "avx512dq"), (r"k\w+", "avx512bw"),
    (r"(andn|bextr|blsi|blsr|blsmsk)", "bmi"), (r"(bzhi|mulx|pdep|pext|rorx|sarx|shlx|shrx)", "bmi2"), (r"cmpccxadd", "cmpccxadd"), (r"u(rd|wr)msr", "usermsr"),
]
EVEX = [
    (r"v(pmovrs|movrs)\w+", "avx10.2,movrs"), (r"vbmacx?or16x16x16|vbitrevb", "avx512bmm"), (r"vcvtneps2bf16|vcvtne2ps2bf16|vdpbf16ps", "avx512bf16"), (r"\w*bf16|vcvt2?\w*2[bh]f8s?|vcvthf82ph|vcvtbiasph\w+|vcvt2ps2phx|vcvtt?\w+2iu?bs|vcvttp[sd]2u?[dq]qs|vcvtts[sd]2u?sis|vu?comxs[sdh]|vminmax\w+|vmpsadbw|vdpphps|vpdpb(ss|su|uu)ds?|vpdpw(su|us|uu)ds?", "avx10.2"), (r"vsm4\w+", "avx10.2,sm4"),
    (r"vgf2p8affine\w+|vgf2p8mulb", "gfni"), (r"vaes\w+", "vaes"), (r"vpclmulqdq", "vpclmulqdq"), (r"vpdp(busd|wssd)s?", "avx512vnni"), (r"vpmadd52\w+", "avx512ifma"), (r"vp2intersect[dq]", "avx512vp2intersect"), (r"vpopcnt[dq]", "avx512vpopcntdq"), (r"vpopcnt[bw]|vpshufbitqmb", "avx512bitalg"), (r"vpermb|vperm[it]2b|vpmultishiftqb", "avx512vbmi"), (r"vp(compress|expand)[bw]|vpsh[lr]dv?[wdq]", "avx512vbmi2"), (r"vpconflict[dq]|vplzcnt[dq]|vpbroadcastm\w+", "avx512cd"),
    (r"v(rcp28|rsqrt28|exp2)\w+", "avx512er"), (r"v(gather|scatter)pf\w+", "avx512pf"), (r"v4f\w+", "avx5124fmaps"), (r"vp4dp\w+", "avx5124vnniw"),
    (r"v(andn?|x?or)p[sd]|vpmullq|v(cvtt?p[sd]2u?qq|cvtu?qq2p[sd])|v(range|reduce|fpclass)[ps][sd]|vpmov[dq]2m|vpmovm2[dq]|v(broadcast|insert|extract)[fi](32x2|64x2|32x8)|vpextr[dq]|vpinsr[dq]", "avx512dq"),
    (r"vpabs[bw]|vpadd(u?s)?[bw]|vpsub(u?s)?[bw]|vpavg[bw]|vp(max|min)[su][bw]|vpcmp(eq|gt)?u?[bw]|vpmul(hrsw|hu?w|lw)|vpmadd(wd|ubsw)|vpack\w+|vpalignr|vpblendm[bw]|vpbroadcast[bw]|vperm[it]2w|vpermw|vpext\w[bw]|vpextr[bw]|vpinsr[bw]|vpmov(wb|swb|uswb|[sz]xbw|[bw]2m|m2[bw])|vmovdqu(8|16)|vpsadbw|vdbpsadbw|vpshuf(b|hw|lw)|vps(ll|rl|ra)v?w|vps[lr]ldq|vptestn?m[bw]|vpunpck[hl](bw|wd)|vpcmp\w*[bw]", "avx512bw"),
]
ORDER = ["", "cmov", "mmx", "fxsr", "sse", "sse2", "sse3", "ssse3", "sse4.1", "sse4.2", "aes", "pclmul", "xsave", "avx", "f16c", "fma", "bmi", "bmi2", "avx2", "avx512f", "avx512cd", "avx512dq", "avx512bw", "avx512vl"]


def tidy(needs):
    needs = {x.strip() for x in needs if x.strip()}
    if any(x.startswith("avx512") and x != "avx512f" for x in needs):
        needs.discard("avx512f")
    if "avx10.2" in needs:
        needs = {x for x in needs if not x.startswith("avx512")}
    if "gfni" in needs or "vpclmulqdq" in needs or "vaes" in needs:
        needs = {x for x in needs if x not in ("avx512bw", "avx512dq")} | ({"avx512f"} if needs & {"avx512bw", "avx512dq"} and "avx512vl" not in needs else set())
    if "sse4.2" in needs:
        needs.discard("sse4.1")
    return sorted(needs)


def rank(needs):
    return max((ORDER.index(x) if x in ORDER else 99 for x in needs), default=0), len(needs)


def x86_rule(form, name, split):
    """The extensions the encoding and the name imply, by our own rules."""
    text, kind, op = form["text"], split["kind"], form["op"]
    legacy = lambda n: next((f for rx, f in NAMED if re.fullmatch(rx, n)), None)  # noqa: E731
    if kind in ("legacy", "rex2"):
        apx = ["apx"] if kind == "rex2" else []
        vector = "xmm" in text
        if vector and re.fullmatch(r"(movsd|cmpsd)", name):
            return ["sse2"]
        f = legacy(name)
        if f:
            return tidy([f, *apx])
        if vector:
            two = re.search(r"p[ds]2|2p[ds]|s[ds]2|2s[ds]|dq|pd$|sd$|^p|^mov[dq]$|^movq2", name)
            return [("sse2" if re.search(r"pd|sd|dq|^p|^mov[dq]$|movq|pi2pd", name) else "sse") if two else "sse"]
        if re.search(r"\bmm\d", text):
            if name in ("paddq", "psubq", "pmuludq") or re.search(r"pd", name):
                return ["sse2"]
            return ["sse" if re.fullmatch(r"pshufw|pavg[bw]|p(max|min)(sw|ub)|pmulhuw|psadbw|pextrw|pinsrw|pmovmskb|cvt\w+", name) else "mmx"]
        if name == "emms":
            return ["mmx"]
        if re.match(r"f(?!s$|xsave|xrstor)|wait", name) and (split["map"] == 0 and 0xD8 <= split["opcode"] <= 0xDF or name == "wait"):
            return ["cmov", "x87"] if "cmov" in name else ["sse3"] if name == "fisttp" else ["x87"]
        return apx
    if kind == "xop":
        return ["lwp" if name.startswith("lwp") or "wpcb" in name else "tbm" if re.match(r"(blc|bls|t1m|tzm|bextr)", name) else "xop"]
    if kind == "vex":
        for rx, f in VEX:
            if re.fullmatch(rx, name):
                return [f(name) if callable(f) else f]
        f = legacy(name)
        if f and f.startswith("amx"):
            return [f]
        plain = legacy(name[1:]) if name.startswith("v") else None
        wide = "ymm" in text
        integer = re.match(r"v(p(?!ermil|test|ermpd|ermps|erm2f)|mpsadbw|movntdqa)", name)
        if wide and plain in ("aes", "pclmul"):
            return ["vaes" if plain == "aes" else "vpclmulqdq"]
        if plain in ("aes", "pclmul", "gfni"):
            return tidy(["avx", plain])
        if op.startswith("VBROADCASTS") and "rm" not in op:
            return ["avx2"]
        return ["avx2" if wide and integer else "xop" if op.startswith("VPERMIL2") or name == "vpcmov" else "avx"]
    # EVEX
    if split["map"] == 4 or (re.fullmatch("|".join(rx for rx, f in NAMED if f in ("bmi", "bmi2")), name)):
        f = legacy(name)
        return tidy(["apx", *([f] if f and f != "cmov" else [])])
    vl = ["avx512vl"] if re.search(r"Z(128|256)", op) else []
    if legacy(name) and legacy(name).startswith("amx"):
        return tidy([legacy(name), *(["avx10.2"] if name.startswith("t") and "zmm" in text else [])])
    if op in ("VMOVZPDILo2PDIZrr", "VMOVZPWILo2PWIZrr"):      # register to register, clearing the rest
        return ["avx10.2"]
    for rx, f in EVEX:
        if re.fullmatch(rx, name):
            need = f.split(",")
            if f in ("gfni", "vaes", "vpclmulqdq") and not vl:
                need.append("avx512f")
            return tidy(need + vl)
    if split["map"] in (5, 6) or re.search(r"p[hs]x|ph|sh\b|sh2|2sh", name) and not re.match(r"vcvtp[sh]2p[sh]$|vps|vpsh", name):
        return tidy(["avx512fp16", *vl])
    return tidy(["avx512f", *vl])


def x86_needs(forms, said):
    """Sets each form's `ext`, and `by`: "clang" where an intrinsic that compiles to just this form asks for the same, else "rule".

    An intrinsic can also ask for more than the instruction needs, as when one for a newer chip compiles to an older instruction. So where
    the two differ the rule stands, and the pair is returned for a person to read. said: {opcode: [needs, ...]} from the intrinsics."""
    disagree, both = [], 0
    for f in forms:
        f["ext"], f["by"] = x86_rule(f, f["m"], f["split"]), "rule"
        options = [tidy(n) for n in said.get(f["op"], [])]
        if options and (f["ext"] or f["split"]["kind"] != "legacy"):
            both += 1
            if f["ext"] in options:
                f["by"] = "clang"
            else:
                disagree.append((f["op"], min(options, key=rank), f["ext"]))
    return both, disagree


# ---------------------------------------------------------------- sizes and fields

def size(arch, form):
    """(bits in the widest register, what one element is) or (0, "")."""
    text = form["text"]
    if arch == "arm64":
        m = re.search(r"\bv\d+\.(\d+)([bhsdq])\b", text)
        fp = re.match(r"b?f(?!ene)|scvtf|ucvtf", form["m"])
        el = lambda k: (("bf" if form["m"].startswith("bf") else "f") if fp and k != "b" else "i") + str(dict(b=8, h=16, s=32, d=64, q=128)[k])  # noqa: E731
        if m:
            return int(m[1]) * dict(b=8, h=16, s=32, d=64, q=128)[m[2]], f"{m[1]} × {el(m[2])}"
        m = re.search(r"\b[zp]\d+\.([bhsdq])", text)
        if m:
            return 0, f"scalable × {el(m[1])}"
        m = re.search(r"\b([bhsdqxw])\d+\b", text)
        if m:
            return dict(b=8, h=16, s=32, w=32, d=64, x=64, q=128)[m[1]], ("f" if fp else "i") + str(dict(b=8, h=16, s=32, w=32, d=64, x=64, q=128)[m[1]])
        return 0, ""
    wide = next((w for r, w in (("zmm", 512), ("ymm", 256), ("xmm", 128), ("tmm", 8192)) if re.search(rf"\b{r}\d|{r}word ptr", text)), 0)
    if re.search(r"\bmm\d", text):
        wide = wide or 64
    m = re.search(r"(bf16|ps|pd|ph|ss|sd|sh)$", form["m"])
    if wide and m:
        bits = dict(ps=32, pd=64, ph=16, ss=32, sd=64, sh=16, bf16=16)[m[1]]
        kind = "bf16" if m[1] == "bf16" else f"f{bits}"
        return (bits, kind) if m[1][0] == "s" else (wide, f"{wide // bits} × {kind}")
    if wide and wide < 8192:
        m = re.search(r"([bwdq])$", form["m"])
        if m and re.match(r"v?p", form["m"]) and not form["m"].endswith("dq"):
            bits = dict(b=8, w=16, d=32, q=64)[m[1]]
            return wide, f"{wide // bits} × i{bits}"
        return wide, ""
    regs = [o.get("class", "") for o in form["ops"]]
    n = max((int(m[1]) for c in regs for m in [re.match(r"GR(8|16|32|64)", c)] if m and not (c.startswith("GR64") and "ptr [" in text and len(regs) > 6)), default=0)
    m = re.search(r"\b(byte|word|dword|qword) ptr", text)
    n = max(n if not m else 0, dict(byte=8, word=16, dword=32, qword=64)[m[1]] if m else 0) or n
    return n, f"i{n}" if n else ""


def arm_fields(form):
    """[[name, bits from high to low, operand number]], and the bits no operand owns that can still change."""
    out, seen = [], set()
    memory = {"load", "store"} & set(form["is"])
    for n, o in enumerate(form["ops"]):
        bits = tuple(sorted(o.get("bits", []), reverse=True))
        if not bits or bits in seen or "tied" in o:
            continue
        seen.add(bits)
        low, w, cls = bits[-1], len(bits), o.get("class", "")
        if cls:
            kind = "Z" if cls.startswith("ZPR") else "P" if cls.startswith(("PPR", "PNR")) else "ZA" if cls.startswith(("MPR", "ZT")) else "R"
            if kind == "P" and low >= 10 and not o.get("def"):
                name = "Pg" if low < 13 else "Pm"
            elif low < 5:
                name = kind + ("t" if kind != "P" and (memory or not o.get("def") and "branch" in form["is"]) else "d")
            elif low < 10:
                name = kind + "n"
            elif low < 16:
                name = kind + ("t2" if memory and "GPR" in cls + "GPR" and re.match(r"(ld|st)\w*p|ld\w*xp|st\w*xp", form["m"]) else "v" if cls.startswith("MatrixIndex") else "a")
            else:
                name = kind + ("s" if {"load", "store"} <= set(form["is"]) or re.match(r"st\w*x[rp]", form["m"]) else "m")
        else:
            text = form["text"]
            if form["m"] in ("b.cond", "bc.cond") and low == 0 or "NZCV" in form["reads"] and w == 4 and low == 12:
                name = "cond"
            elif w >= 7 and bits[0] == 23 and low == 10 and re.search(r"(lsl|lsr|asr|ror) #", text) or re.search(r"(lsl|lsr|asr|ror) #\d+$", text) and low == 10 and w > 2:
                name = "shift"
            elif re.search(r"[us]xt[bhwx]", text) and 10 <= low <= 13 and not memory:
                name = "extend"
            elif re.search(r"\]\[\d+\]|\.[bhsd]\[\d+\]", text) and (11 in bits or bits[0] in (20, 21, 30)) and w <= 5:
                name = "index"
            elif form["m"] in ("tbz", "tbnz") and low == 19:
                name = "bit"
            elif bits[0] == 22 and low == 10 and w in (12, 13) and form["m"] in ("and", "ands", "orr", "eor"):
                name = "N:immr:imms"
            elif form["m"] in ("ubfx", "sbfx", "bfm", "bfxil", "bfi") and low in (10, 16):
                name = "immr" if low == 16 else "imms"
            elif memory and w == 1 and low in (12, 15) and re.search(r", ([wx]\d+)(, |\])", text):
                name = "extend" if low == 15 else "scale"
            else:
                name = f"imm{w}"
        bits = list(bits)
        if name in ("shift", "extend") and bits[0] > 13 and low == 10 and w > 2:     # two fields that LLVM keeps in one operand
            top = [x for x in bits if x > (15 if name == "shift" else 12)]
            pieces = [[name, top], ["amount", [x for x in bits if x not in top]]]
        elif not cls and 11 in bits and 21 in bits and form["m"] not in ("hinte",) and not {10, 12} & set(bits):
            pieces = [[name, [11] + [x for x in bits if x != 11]]]                   # a lane number is spelt H, L, M: bit 11 comes first
        elif form["m"] in ("adr", "adrp") and low == 5:
            pieces = [[name, [x for x in bits if x < 29] + [30, 29]]]                # the two lowest bits are kept at the top
        else:
            pieces = [[name, bits]]
        for name, bits in pieces:
            while any(name == f[0] for f in out):
                name += "'"
            out.append([name, bits, n])
    return out


# ---------------------------------------------------------------- everything together

def finish(arch, walk, got):
    forms = walk["forms"]
    if arch == "x86_64":
        forms = [f for f in forms if not re.fullmatch(r"(DATA16|ADDR32|REX64|[C-GS]S)_PREFIX|\w+_BAD", f["op"])]
    seen = {}
    for f in forms:
        f["m"] = page(arch, f)
        f["w"], f["e"] = size(arch, f)
        if f["plain"] == f["text"]:
            del f["plain"]
        if arch == "arm64":
            f["ext"] = arm_needs(f.pop("needs", ""))
            f["fields"] = arm_fields(f)
            f.pop("enough", None)
        else:
            code = bytes.fromhex(f["hex"])
            f["split"] = {"kind": "legacy", "map": 0, "opcode": code[0]} if f["op"].endswith("_PREFIX") else {k: v for k, v in x86.parts(code).items() if k in ("kind", "map", "opcode")}
        for o in f["ops"]:
            for k in ("type",):
                o.pop(k, None)
        if f["exact"]:
            del f["exact"]
        seen[f["op"]] = f
    if arch == "x86_64":
        said = defaultdict(list)
        for v in got["x86"]["got"].values():
            if len(v["rows"]) == 1:
                said[v["rows"][0][0]].append(v["needs"])
        both, disagree = x86_needs(forms, said)
        finish.check = both, disagree
        for f in forms:
            f["enc"] = f.pop("split")["kind"]
    return forms


def pages(forms):
    import describe
    arch = "x86_64" if any("enc" in f for f in forms[:5]) else "arm64"
    out = {}
    for f in forms:
        p = out.get(f["m"])
        if p is None:
            say, kind = describe.about(arch, f["m"])
            p = out[f["m"]] = {"say": say, "kind": kind, "n": 0}
        p["n"] += 1
        for name, (text, code) in f.get("also", {}).items():
            a = p.setdefault("also", {})
            if name not in a:
                a[name] = [f["op"], text, code, *(describe.ALIASES.get(name) or [None])[:1]]
    return out


def c_code(arch, got, known):
    """[[what was written, its instructions here, on the other architecture, header or "", needs]]: compiled, never remembered."""
    out = []
    rows = lambda r: [[op, t] for op, t in r][:12]  # noqa: E731
    mine, other = ("arm64", "x86_64") if arch == "arm64" else ("x86_64", "arm64")
    for (say, a), (_, b) in zip(got["plain"][mine], got["plain"][other]):
        if a and len(a) <= 12:
            out.append([say, rows(a), rows(b), "", []])
    for kind in ("neon", "acle", "sve") if arch == "arm64" else ("x86",):
        for k, v in got[kind]["got"].items():
            if len(v["rows"]) <= 6 and any(op in known for op, _ in v["rows"]):
                out.append([v["proto"], rows(v["rows"]), rows(got[kind]["across"].get(k, [])), v["header"] or {"neon": "arm_neon", "acle": "arm_acle", "sve": "arm_sve"}.get(kind, ""), v["needs"]])
    # the other architecture's intrinsics that one instruction here does as well
    there = []
    for kind in ("x86",) if arch == "arm64" else ("neon", "acle"):
        for k, v in got[kind]["got"].items():
            a = got[kind]["across"].get(k, [])
            if len(a) == 1 and len(v["rows"]) == 1:
                there.append([v["proto"], rows(a), rows(v["rows"])])
    return {"c": out, "there": there}
