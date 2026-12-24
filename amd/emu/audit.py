"""How far rocjitsu's results can be trusted: the same arithmetic built for an AMD chip and for this computer's own processor, compared bit by bit.

    python3 amd/emu/audit.py [--chip gfx942] [--save]

Each expression runs in vector registers (every lane its own numbers) and in scalar registers (one set of numbers for the whole wave), on random numbers
and on the awkward ones: zero, the largest, denormals, infinities, NaN. A difference is a mistake in the emulator, or in one of Clang's two back ends.
It compares results only. Which instructions were used, and so checked, is counted; the rest are not checked, and the answer says how many there are.
"""
from __future__ import annotations

import argparse
import array
import json
import math
import random
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import amdcore  # noqa: E402
import amdemu  # noqa: E402

FLAGS = "-O2 -ffp-contract=off -cl-fp32-correctly-rounded-divide-sqrt"
# x y z are uint, i j k int, f g h float, p q r ulong, a b c long, d e u double, s t v ushort, m n o short. The same text is C and OpenCL C.
INTS = """x+y; x-y; x*y; x&y; x|y; x^y; ~x; x&~y; x|~y; ~(x&y); ~(x|y); ~(x^y); x<<(y&31); x>>(y&31); i>>(y&31); x<y; i<j; x==y; x<=y?z:x; i>j?i:j; i<j?i:j; x>y?x:y; x<y?x:y;
 (x+y)+z; (x<<(y&31))+z; (x+y)<<(z&31); (x<<(y&31))|z; (x&y)|z; x|y|z; x^y^z; (x&y)|(~x&z); (x&y)|(x&z)|(y&z); x*y+z; (x&0xffffff)*(y&0xffffff); (x&0xffffff)*(y&0xffffff)+z;
 (uint)(((ulong)x*y)>>32); (uint)(((long)i*j)>>32); __builtin_popcount(x); x?__builtin_clz(x):99u; x?__builtin_ctz(x):99u; __builtin_bitreverse32(x); __builtin_bswap32(x);
 __builtin_rotateleft32(x,y&31); __builtin_rotateright32(x,y&31); (uint)((((ulong)x<<32)|y)>>(z&31)); (x>>5)&0x7ff; (i<<9)>>17; (int)(char)x; (int)(short)x; x&0xff; (x>>8)&0xff; (x>>16)&0xffff;
 x/(y|1); x%(y|1); i/((j|1)==-1?3:(j|1)); i%((j|1)==-1?3:(j|1)); x/1000u; i/7; i<0?-i:i; __builtin_add_sat_u(x,y); (uint)f_u(f); (uint)f_i(f); (x>y&&y>z)||x==z; (x&1)?(y&2?x+1:y*3):z>>1;
 (s+t)&0xffff; (s*t)&0xffff; (uint)(m*n); m>n?m:n; s<t?s:t; (uint)(s>>(t&15)); (uint)(m>>(t&15)); (uint)(ushort)(s<<(t&15)); (uint)__builtin_popcountl(p); p?(uint)__builtin_clzl(p):77u; p?(uint)__builtin_ctzl(p):77u"""
LONGS = """p+q; p-q; p*q; p&q; p|q; p^q; ~p; p<<(x&63); p>>(x&63); (ulong)(a>>(x&63)); p<q; a<b; p==q; p<q?p:q; a>b?a:b; (ulong)x*y; (ulong)((long)i*j); (ulong)x*y+p; (ulong)((long)i*j+a); (p<<3)+q;
 p/(q|1); p%(q|1); (ulong)(a/((b|1)==-1?3:(b|1))); (ulong)(long)i; (ulong)x; __builtin_bitreverse64(p); d_u(d); d_i(d); p&~q; __builtin_rotateleft64(p,x&63)"""
FLOATS = """f+g; f-g; f*g; f/g; __builtin_sqrtf(f); __builtin_fmaf(f,g,h); -f; __builtin_fabsf(f); __builtin_fminf(f,g); __builtin_fmaxf(f,g); __builtin_floorf(f); __builtin_ceilf(f); __builtin_truncf(f); __builtin_rintf(f);
 __builtin_copysignf(f,g); f<g?h:f; f>=g?f:h; f!=g?1.0f:2.0f; __builtin_isnan(f)?1.0f:0.0f; (float)x; (float)i; (float)(x&0xff); (float)((x>>8)&0xff); (float)p; (float)a; (float)d; __builtin_ldexpf(f,(int)(x&31)-16);
 f*2.0f; f*0.5f; (f+g)*h; f*g+h; f-__builtin_truncf(f); (float)(_Float16)f; (float)((_Float16)f+(_Float16)g); (float)((_Float16)f*(_Float16)g); 1.0f/f"""
DOUBLES = """d+e; d-e; d*e; d/e; __builtin_sqrt(d); __builtin_fma(d,e,u); -d; __builtin_fabs(d); __builtin_fmin(d,e); __builtin_fmax(d,e); __builtin_floor(d); __builtin_ceil(d); __builtin_trunc(d); __builtin_rint(d);
 d<e?u:d; (double)f; (double)x; (double)i; (double)p; (double)a; __builtin_ldexp(d,(int)(x&63)-32); d*e+u"""
GROUPS = {"uint": INTS, "ulong": LONGS, "float": FLOATS, "double": DOUBLES}
LETTER = {"uint": "I", "ulong": "Q", "float": "f", "double": "d"}
COMMON = """
static uint __builtin_add_sat_u(uint x, uint y) { uint r = x + y; return r < x ? 0xffffffffu : r; }
static uint f_u(float f) { return f >= 0.0f && f < 4294967040.0f ? (uint)f : 7u; }
static int f_i(float f) { return f > -2147483000.0f && f < 2147483000.0f ? (int)f : 7; }
static ulong d_u(double d) { return d >= 0.0 && d < 1.8e19 ? (ulong)d : 7ul; }
static ulong d_i(double d) { return d > -9.2e18 && d < 9.2e18 ? (ulong)(long)d : 7ul; }
#define VALUES(P, F, D) \\
  uint x = (uint)P[0], y = (uint)P[1], z = (uint)P[2]; int i = (int)x, j = (int)y, k = (int)z; ulong p = P[0], q = P[1], r = P[2]; long a = (long)p, b = (long)q, c = (long)r; \\
  ushort s = (ushort)x, t = (ushort)y, v = (ushort)z; short m = (short)s, n = (short)t, o = (short)v; float f = F[0], g = F[1], h = F[2]; double d = D[0], e = D[1], u = D[2]; \\
  (void)x; (void)y; (void)z; (void)i; (void)j; (void)k; (void)p; (void)q; (void)r; (void)a; (void)b; (void)c; (void)s; (void)t; (void)v; (void)m; (void)n; (void)o; (void)f; (void)g; (void)h; (void)d; (void)e; (void)u;
"""
ON_CARD = "#pragma OPENCL EXTENSION cl_khr_fp64 : enable\n#pragma OPENCL EXTENSION cl_khr_fp16 : enable\n#define _Float16 half\n" + COMMON
ON_HOST = "typedef unsigned uint; typedef unsigned long ulong; typedef unsigned short ushort;\n" + COMMON
SETS = 64               # sets of numbers in one run: one wave, or two of 32


def split(text):
    return [e.strip() for e in text.replace("\n", " ").split(";") if e.strip()]


def numbers(seed):
    rnd = random.Random(seed)
    odd_i = [0, 1, 2, 31, 32, 63, 0x7fffffff, 0x80000000, 0xffffffff, 0x100000000, 1 << 63, (1 << 64) - 1, (1 << 63) - 1, 0xffff, 0x8000]
    odd_f = [0.0, -0.0, 1.0, -1.0, 0.5, 1.5, 2.5, -2.5, 1e-40, -1e-45, 3.4e38, -3.4e38, math.inf, -math.inf, math.nan, 1.17549435e-38, 65504.0, 65536.0, 6e-8, 16777217.0]
    odd_d = [*odd_f, 5e-324, 1.7e308, 2.2250738585072014e-308, 9007199254740993.0]
    pick = lambda odd, other: [rnd.choice(odd) if rnd.random() < 0.35 else other() for _ in range(3 * SETS)]  # noqa: E731
    return (array.array("Q", pick(odd_i, lambda: rnd.getrandbits(rnd.choice((8, 16, 32, 64))))), array.array("f", pick(odd_f, lambda: rnd.uniform(-1, 1) * 2.0 ** rnd.randint(-30, 30))),
            array.array("d", pick(odd_d, lambda: rnd.uniform(-1, 1) * 2.0 ** rnd.randint(-60, 60))))


def card_source(kind, exprs, scalar):
    body = "".join(f"  out[at * {len(exprs)} + {i}] = ({kind})({e});\n" for i, e in enumerate(exprs))
    if scalar:          # the same numbers for every lane, read at an address every lane shares, so the compiler keeps them in scalar registers
        return ON_CARD + f"kernel void ops(global {kind} *restrict out, constant ulong *P0, constant float *F0, constant double *D0) {{\n  uint at = get_group_id(0);\n" \
            f"  constant ulong *P = P0 + at * 3; constant float *F = F0 + at * 3; constant double *D = D0 + at * 3;\n  VALUES(P, F, D)\n{body}}}\n"
    return ON_CARD + f"kernel void ops(global {kind} *restrict out, global const ulong *P0, global const float *F0, global const double *D0) {{\n  uint at = get_global_id(0);\n" \
        f"  global const ulong *P = P0 + at * 3; global const float *F = F0 + at * 3; global const double *D = D0 + at * 3;\n  VALUES(P, F, D)\n{body}}}\n"


def on_host(kind, exprs, nums, tmp):
    """The right answers, from this computer's own processor."""
    body = "".join(f"    out[at * {len(exprs)} + {i}] = ({kind})({e});\n" for i, e in enumerate(exprs))
    text = ON_HOST + f"#include <stdio.h>\nstatic ulong P0[{3 * SETS}]; static float F0[{3 * SETS}]; static double D0[{3 * SETS}]; static {kind} out[{len(exprs) * SETS}];\n" \
        "int main(void) {\n  if (!fread(P0, sizeof P0, 1, stdin) || !fread(F0, sizeof F0, 1, stdin) || !fread(D0, sizeof D0, 1, stdin)) return 1;\n" \
        f"  for (int at = 0; at < {SETS}; at++) {{\n    ulong *P = P0 + at * 3; float *F = F0 + at * 3; double *D = D0 + at * 3;\n    VALUES(P, F, D)\n{body}  }}\n  return fwrite(out, sizeof out, 1, stdout) != 1;\n}}\n"
    Path(tmp, "host.c").write_text(text.replace("(char)", "(signed char)"))
    sdk = subprocess.run(["xcrun", "--show-sdk-path"], capture_output=True, text=True).stdout.strip()
    done = subprocess.run([str(amdcore.core.LLVM / "clang"), "-O1", "-ffp-contract=off", "-w", *(["-isysroot", sdk] if sdk else []), "host.c", "-o", "host", "-lm"], cwd=tmp, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(done.stderr[:2000])
    return subprocess.run([str(Path(tmp, "host"))], input=b"".join(n.tobytes() for n in nums), capture_output=True, check=True).stdout


def same(x, y):
    return x == y and math.copysign(1, x) == math.copysign(1, y) or x != x and y != y


def audit(chip, seed=1, say=lambda *_: None):
    """{chip, expressions, wrong: the ones that differ, instructions: those the expressions used}"""
    checked, wrong, total, nums = set(), [], 0, numbers(seed)
    with tempfile.TemporaryDirectory(prefix="amdx-audit-") as tmp:
        for kind, text in GROUPS.items():
            exprs, letter = split(text), LETTER[kind]
            right = array.array(letter, on_host(kind, exprs, nums, tmp))
            for scalar in (False, True):
                size = len(exprs) * SETS
                data = {"out": bytes(size * struct.calcsize(letter)), **{n: v.tobytes() for n, v in zip(("P0", "F0", "D0"), nums)}}
                got = amdemu.run(card_source(kind, exprs, scalar), chip, FLAGS, inputs={"out": size, "P0": 3 * SETS, "F0": 3 * SETS, "D0": 3 * SETS, "grid": SETS,
                                                                                       "group": 1 if scalar else SETS}, data=data, keep=True)
                if not got["ok"] or got["strays"]:
                    wrong.append({"kind": kind, "scalar": scalar, "expression": "the whole run", "got": str(got["problem"] or got["stray"][:2]), "want": ""})
                    continue
                out = array.array(letter, next(a for a in got["args"] if a["name"] == "out")["after"])
                bad = {}
                for n, (x, y) in enumerate(zip(out, right)):
                    if not same(x, y):
                        bad.setdefault(n % len(exprs), (n // len(exprs), x, y))
                total += len(exprs)
                for i, (at, x, y) in sorted(bad.items()):
                    wrong.append({"kind": kind, "scalar": scalar, "expression": exprs[i], "got": repr(x), "want": repr(y),
                                  "numbers": [list(v[at * 3:at * 3 + 3]) for v in nums]})
                ops = {amdcore.base(got["built"]["rows"][i]["op"]) for i in got["at"]}
                checked |= ops
                say(f"  {kind:<7}{'scalar' if scalar else 'vector'}: {len(exprs) - len(bad)} of {len(exprs)} the same, {len(ops)} instructions")
    return {"chip": chip, "expressions": total, "wrong": wrong, "instructions": sorted(checked)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chip", action="append", choices=list(amdemu.CHIPS))
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--save", action="store_true", help="write amd/emu/audit.json")
    a, out = ap.parse_args(), {}
    for chip in a.chip or list(amdemu.CHIPS):
        print(chip)
        got = out[chip] = audit(chip, a.seed, print)
        for w in got["wrong"]:
            print(f"  differs: {'scalar' if w['scalar'] else 'vector'} {w['expression']}: {w['got']}, not {w['want']}")
        print(f"  {got['expressions'] - len(got['wrong'])} of {got['expressions']} the same; {len(got['instructions'])} instructions used")
    if a.save:
        (HERE / "audit.json").write_text(json.dumps({"rocjitsu": amdemu.COMMIT, "clang": amdcore.version(), "chips": out}, indent=1) + "\n")
    return 1 if any(g["wrong"] for g in out.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
