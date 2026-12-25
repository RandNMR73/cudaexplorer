"""Any C or C++ function in the CPU explorer, by way of calls/callplan.py: what the harness, the emulators and the views need of one.

core.plan() reads a function called `kernel` that takes n, numbers and pointers to numbers. For everything else it comes here, and gets a plan of the same shape with
`call` in it: callplan's own. Then `unit` is the file to build for a run (the source, and under it the C that fills the arguments and makes the call), and
`source` the one to build for a listing.
"""
from __future__ import annotations

import re
import struct
import sys

import core

CALLS = core.HERE.parent / "calls"
FIT, MOST = 48 << 10, 4096          # made-up inputs: what fits a first cache and the longest loop, by the rule `explorer.py why` has (perf/backends/cpu/source.py), so both answer for one n
BARE_FIT = 64 << 10                 # what an emulated machine should fill and print


def callplan():
    if str(CALLS) not in sys.path:
        sys.path.append(str(CALLS))
    import callplan as c
    return c


def _target(target, lang):
    """One target stands for its architecture: a type has the same size on all its chips. Each chip's build still gets that chip's own flags."""
    arch = core.TARGETS[target]["arch"]
    same = {"arm64": "arm-native", "x86_64": "x86-v3"}.get(arch, target)
    compiler = "clang" if "clang" in core.tools()["compilers"] else "apple-clang"
    cmd, flags, _, _ = core._base(compiler, same, lang)
    return {"command": [*cmd, *flags, "-fno-exceptions"], "key": (compiler, same, lang), "small": FIT, "most": MOST}


def plan(source, target, lang, function):
    if target not in core.TARGETS:
        raise core.Refused("Unknown target.")
    c = callplan()
    p = c.plan(source, _target(target, lang), lang, function)
    scaled = p["said_n"] or p["free"] or any(x["is_size"] for x in p["numbers"]) or any(re.search(r"\bn\b", v) for v in p["given"].values())
    unit = "#define main em_users_main\n#line 1\n" + p["source"].rstrip() + "\n" + (CALLS / "em.h").read_text() + "\n".join(x for x in c.adapter(p, lang).splitlines() if not x.startswith("#include"))
    got = {"params": [], "n": p["n"], "flops": p["flops"], "tolerance": p["tolerance"], "reference": p["reference"], "unknown": p["unknown"], "call": p, "scaled": bool(scaled), "several": not scaled or sum(x["is_size"] or x["name"] == "n" for x in p["numbers"]) > 1, "function": p["function"],
            "symbol": p["symbol"], "source": p["source"], "unit": unit + "\n", "says": p["says"], "functions": p["functions"], "line": p["line"]}
    import fits
    where = fits.leaves(got, fits.of_target(target))
    return {**got, "says": " ".join(filter(None, [got["says"], p["free"] and fits.another(p["n"]), where])), "leaves": where}


def said(p, n, chip=None):
    """What was made up for a call of this size. When nobody chose the size: how to, and which ones leave each cache of the chip (a file's id in chips/, or this Mac's)."""
    import fits
    return " ".join(filter(None, [sized(p, n)["says"], n == p["n"] and p["call"]["free"] and fits.another(n), n == p["n"] and fits.leaves(p, chip)]))


def names(source):
    """The functions with a body in a file, by a quick look: what a list to choose from offers. plan() has the compiler's word on the one chosen."""
    code, out = core.blank_comments(source), []
    for m in re.finditer(r"(?<![\w.>])([A-Za-z_]\w*)\s*\((?:[^;{}()]|\([^;{}()]*\))*\)\s*(?:const\b|noexcept\b|\s)*\{", code):
        if m[1] not in ("if", "for", "while", "switch", "catch", "return", "sizeof", "reference") and m[1] not in out:
            out.append(m[1])
    return out[:200]


def sizes(p):
    """How many of its numbers were given n: with two, the work grows as n times n."""
    return sum(x["is_size"] or x["name"] == "n" for x in p["call"]["numbers"])


def own_loops(built):
    """The loops of the function that was asked for. Another function's are not what this one costs."""
    if not built["plan"] or "symbol" not in built["plan"]:
        return built["loops"]
    name = core.symbol_name(built["plan"]["symbol"])
    return [x for x in built["loops"] if x["function"] == name]


def sized(p, n):
    return callplan().sized(p["call"], n if p["scaled"] else p["n"])


def words(p, n):
    """What the adapter reads for one size, as 48 whole numbers."""
    packed = callplan().packed(p["call"], sized(p, n))
    return list(struct.unpack(f"<{len(packed) // 8}q", packed))


def fitting(p, n, most=BARE_FIT):
    """The largest n, halving down from this one, whose data fits an emulated machine."""
    while p["scaled"] and n > 4 and sized(p, n)["bytes"] > most:
        n //= 2
    return n


MAIN = '''#include "harness.h"
#undef MOST
#include "shared.h"
void em_setup(void), em_target(void), em_reference(void), em_dump(void);
static FILE *out_;
static void em_out(const void *p, unsigned n) { fwrite(p, 1, n, out_); }
typedef struct { void *at, *was; size_t bytes; } Kept;
static Kept *kept_;
static size_t many_, room_;
static void *em_room(size_t bytes, Block **b) {
  *b = malloc(sizeof **b);
  char *at = 0;
  if (posix_memalign((void **)&at, bytes < 4096 ? 16 : 16384, bytes + 16384)) { fprintf(stderr, "harness: out of memory\\n"); exit(65); }
  if (bytes >= 4096) at += 256 * (many_ & 31);                     /* apart, so two buffers never share a page offset */
  if (many_ == room_) kept_ = realloc(kept_, (room_ = room_ * 2 + 64) * sizeof *kept_);
  kept_[many_++] = (Kept){at, 0, bytes};
  return at;
}
static void again_(void) { for (size_t i = 0; i < many_; i++) memcpy(kept_[i].at, kept_[i].was, kept_[i].bytes); }
static void written_(FILE *f) { out_ = f; em_dump(); em_flush(); }
static void call(size_t n) { (void)n; em_FUNCTION(); }
int main(int argc, char **argv) {
  static const Param none[1];
  if (argc != 6 + MOST) return 64;
  for (int i = 0; i < MOST; i++) args[i] = strtoll(argv[6 + i], 0, 10);
  em_setup();
  for (size_t i = 0; i < many_; i++) memcpy(kept_[i].was = malloc(kept_[i].bytes + 1), kept_[i].at, kept_[i].bytes);
  restore_ = again_; dump_ = written_;
  run(none, 0, 0, call, 6, argv);
  return 0;
}
'''


def main(function):
    """main.c for this Mac: the arguments come after harness.h's own, and each sample starts from the same data."""
    return MAIN.replace("FUNCTION", "reference" if function == "reference" else "target")


def mapped(p, sites):
    """main.c for the memory map: the same buffers, each named to it, and which buffer each is written to blocks.txt."""
    text = MAIN.replace('#include "harness.h"\n', '#include "harness.h"\n#include "memtrace.h"\n').replace("FUNCTION", "target")
    text = text.replace("  if (many_ == room_)", "  if (many_ < 16) { mt_lo[many_] = (u64)at; mt_hi[many_] = (u64)at + bytes; mt_past[many_] = (u64)at + bytes + 4096; mt_np = (int)many_ + 1; }\n  if (many_ == room_)")
    text = text.replace("if (argc != 6 + MOST) return 64;", "if (argc != 10 + MOST) return 64;").replace("argv[6 + i]", "argv[10 + i]")
    text = text.replace("  run(none, 0, 0, call, 6, argv);\n  return 0;", '  FILE *f = fopen("blocks.txt", "w");\n  for (Block *b = first; b; b = b->next) fprintf(f, "%d %llu\\n", b->site, (u64)(b->count * b->size));\n  fclose(f);\n'
                                                                       "  return mt_run(none, 0, 0, call, 10, argv);")
    table = ", ".join("{%d,%d,%d}" % (x["row"], x["size"], x["kind"]) for x in sites) or "{0,0,0}"
    return text + f"const Site mt_sites[] = {{ {table} }};\nconst int mt_nsites = {max(1, len(sites))};\n"


def blocks(p, said):
    """The first 16 buffers a call was given, in the order they were made, as the memory map lists them: [{name, type}] and their bytes."""
    seen, buffers, lengths = {}, [], []
    for line in said.splitlines()[:16]:
        site, size = map(int, line.split())
        name = p["call"]["sites"][site]["name"]
        seen[name] = seen.get(name, 0) + 1
        buffers.append({"name": name if seen[name] == 1 else f"{name} #{seen[name]}", "role": "buffer", "type": ""})
        lengths.append(size)
    return buffers, lengths


def job(p, n):
    """job.h for bare.c."""
    return "#define CALLS 1\nstatic const long long given[] = {" + ", ".join(f"(long long){x % 2 ** 64}ull" for x in words(p, n)) + "};\n"


def compare(p, a, b):
    return callplan().compare(p["call"], a, b)
