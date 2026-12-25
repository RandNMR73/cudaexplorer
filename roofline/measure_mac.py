"""Measures the ceilings of the Apple chip in this Mac into roofline/measured/ID.json: how much arithmetic of each type a core can do, and how many bytes
a second each level gives in each mix of reads and writes. One performance core, one efficiency core, all of a kind, and all together.

    python3 roofline/measure_mac.py             what isn't measured yet, a few seconds a question
    python3 roofline/measure_mac.py --turn      about 40 seconds of it, saved; ends with 1 when nothing is left
    python3 roofline/measure_mac.py --minutes N --into FILE    the same for at most N minutes, into a file of its own that starts empty: for a time when nothing else runs
    python3 roofline/measure_mac.py --again ID  one more run of that question (an id, or a part of one)

Every question is run three times, the others in between, and all runs are kept. A roof is the best of them, since nothing makes a core do more than it can. Where the
runs differ by more than 3%, the roof carries their range (ceilings.py).

One core's rates are counted in its own cycles, so a busy Mac hardly changes them. Several cores need the Mac to themselves: a sample counts only when
every thread had its core at least 90% of the time, and what never got such a sample isn't written down as a ceiling.
"""
from __future__ import annotations

import datetime
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "measured"
KB, MB = 1 << 10, 1 << 20
RUNS, TRIES = 3, 9                  # runs of each question, and how often to try for them

# id: (type, scalar or vector, what is done, instruction, operations each does). Twenty-four results in flight, so that no instruction waits for another.
ARITHMETIC = {
    "f64.scalar.add": ("f64", "scalar", "add", "fadd d{i}, d{i}, d30", 1), "f64.scalar.fma": ("f64", "scalar", "fma", "fmadd d{i}, d30, d31, d{i}", 2),
    "f64.vector.add": ("f64", "vector", "add", "fadd v{i}.2d, v{i}.2d, v30.2d", 2), "f64.vector.fma": ("f64", "vector", "fma", "fmla v{i}.2d, v30.2d, v31.2d", 4),
    "f32.scalar.add": ("f32", "scalar", "add", "fadd s{i}, s{i}, s30", 1), "f32.scalar.fma": ("f32", "scalar", "fma", "fmadd s{i}, s30, s31, s{i}", 2),
    "f32.vector.add": ("f32", "vector", "add", "fadd v{i}.4s, v{i}.4s, v30.4s", 4), "f32.vector.fma": ("f32", "vector", "fma", "fmla v{i}.4s, v30.4s, v31.4s", 8),
    "f16.scalar.add": ("f16", "scalar", "add", "fadd h{i}, h{i}, h30", 1), "f16.scalar.fma": ("f16", "scalar", "fma", "fmadd h{i}, h30, h31, h{i}", 2),
    "f16.vector.add": ("f16", "vector", "add", "fadd v{i}.8h, v{i}.8h, v30.8h", 8), "f16.vector.fma": ("f16", "vector", "fma", "fmla v{i}.8h, v30.8h, v31.8h", 16),
    "bf16.vector.dot": ("bf16", "vector", "dot", "bfdot v{i}.4s, v30.8h, v31.8h", 16), "bf16.vector.matrix": ("bf16", "vector", "matrix", "bfmmla v{i}.4s, v30.8h, v31.8h", 32),
    "i8.vector.add": ("i8", "vector", "add", "add v{i}.16b, v{i}.16b, v30.16b", 16), "i8.vector.dot": ("i8", "vector", "dot", "sdot v{i}.4s, v30.16b, v31.16b", 32),
    "i8.vector.matrix": ("i8", "vector", "matrix", "smmla v{i}.4s, v30.16b, v31.16b", 64),
    "i16.vector.add": ("i16", "vector", "add", "add v{i}.8h, v{i}.8h, v30.8h", 8), "i16.vector.fma": ("i16", "vector", "fma", "mla v{i}.8h, v30.8h, v31.8h", 16),
    "i32.vector.add": ("i32", "vector", "add", "add v{i}.4s, v{i}.4s, v30.4s", 4), "i32.vector.fma": ("i32", "vector", "fma", "mla v{i}.4s, v30.4s, v31.4s", 8),
    "i64.vector.add": ("i64", "vector", "add", "add v{i}.2d, v{i}.2d, v30.2d", 2),
    "f32.scalar.div": ("f32", "scalar", "div", "fdiv s{i}, s30, s31", 1), "f32.vector.div": ("f32", "vector", "div", "fdiv v{i}.4s, v30.4s, v31.4s", 4),
    "f64.scalar.div": ("f64", "scalar", "div", "fdiv d{i}, d30, d31", 1), "f64.vector.div": ("f64", "vector", "div", "fdiv v{i}.2d, v30.2d, v31.2d", 2),
    "f32.scalar.sqrt": ("f32", "scalar", "sqrt", "fsqrt s{i}, s30", 1), "f32.vector.sqrt": ("f32", "vector", "sqrt", "fsqrt v{i}.4s, v30.4s", 4),
    "f64.scalar.sqrt": ("f64", "scalar", "sqrt", "fsqrt d{i}, d30", 1), "f64.vector.sqrt": ("f64", "vector", "sqrt", "fsqrt v{i}.2d, v30.2d", 2),
}
# mix: (arrays read, arrays written, the 256 bytes of each that one turn moves). `scale` writes where it read; `triad` reads two arrays and writes a third.
MIXES = {"read": (1, 0), "write": (0, 1), "copy": (1, 1), "scale": (1, 1), "triad": (2, 1)}
SIZES = {"P": {"l1": 48 * KB, "l2": 4 * MB, "mem": 96 * MB}, "E": {"l1": 24 * KB, "l2": 1 * MB, "mem": 96 * MB}}
MAIN = r"""
#include <libproc.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>
typedef uint64_t u64;
extern int thread_selfcounts(uint32_t type, void *buf, size_t size);   /* xnu's sys/resource_private.h: instructions, cycles; P then E */
static u64 now(void) { return clock_gettime_nsec_np(CLOCK_UPTIME_RAW); }
static u64 cpu(void) { return clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID); }
static u64 joules(void) { struct rusage_info_v6 u; memset(&u, 0, sizeof u); proc_pid_rusage(getpid(), RUSAGE_INFO_V6, (rusage_info_t *)&u); return u.ri_energy_nj; }
#ifdef MATRIX
extern void cblas_sgemm(int, int, int, int, int, int, float, const float *, int, const float *, int, float, float *, int);
extern void cblas_dgemm(int, int, int, int, int, int, double, const double *, int, const double *, int, double, double *, int);
#endif
KERNELS
static int threads, slow, samples; static u64 window, bytes; static atomic_int ready, go_, round_;
typedef struct { u64 units, wall, cpu, cycles, other, nj; } Got;
static Got got[64];
static void *work(void *x) {
  int me = (int)(intptr_t)x;
  pthread_set_qos_class_self_np(slow ? QOS_CLASS_BACKGROUND : QOS_CLASS_USER_INTERACTIVE, 0);
  char *m = 0;
  if (bytes) {
    m = mmap(0, bytes + 65536, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE, -1, 0);
    if (m == MAP_FAILED) exit(2);
    for (u64 i = 0; i < bytes; i += 4) *(float *)(m + i) = 1.0f;
  }
  for (int s = 0; s < samples; s++) {
    atomic_fetch_add(&ready, 1);
    if (!me) { while (atomic_load(&ready) < threads * (s + 1)) {} atomic_store(&go_, s + 1); } else while (atomic_load(&go_) < s + 1) {}
    run(m, bytes, 1);
    u64 a[4], b[4], units = 0, e = threads == 1 ? joules() : 0, t = now(), c = cpu();
    thread_selfcounts(2, a, sizeof a);
    do units += run(m, bytes, 1); while (now() - t < window);
    thread_selfcounts(2, b, sizeof b);
    u64 w = now() - t; c = cpu() - c; e = threads == 1 ? joules() - e : 0;
    got[me] = (Got){units, w, c, b[1] - a[1], b[3] - a[3], e};
    atomic_fetch_add(&round_, 1);
    if (!me) { while (atomic_load(&round_) < threads * (s + 1)) {}
      for (int i = 0; i < threads; i++) printf("%d %d %llu %llu %llu %llu %llu %llu\n", s, i, got[i].units, got[i].wall, got[i].cpu, got[i].cycles, got[i].other, got[i].nj);
      atomic_store(&go_, -s - 1); } else while (atomic_load(&go_) != -s - 1 && atomic_load(&go_) < s + 2) {}
  }
  return 0;
}
int main(int argc, char **argv) {
  threads = atoi(argv[1]); slow = atoi(argv[2]); samples = atoi(argv[3]); window = strtoull(argv[4], 0, 10) * 1000; bytes = strtoull(argv[5], 0, 10);
  if (slow) pthread_set_qos_class_self_np(QOS_CLASS_BACKGROUND, 0);      /* who waits for a thread lends it its own priority, and that took it to a fast core */
  pthread_t t[64];
  for (int i = 0; i < threads; i++) pthread_create(&t[i], 0, work, (void *)(intptr_t)i);
  for (int i = 0; i < threads; i++) pthread_join(t[i], 0);
  return 0;
}
"""


def arithmetic(instruction):
    """run(): a few microseconds of one instruction, 96 to a turn."""
    body = "\\n".join(instruction.format(i=i) for i in range(24)) + "\\n"
    used = ", ".join(f'"v{i}"' for i in range(32))
    return ("static u64 run(char *m, u64 bytes, int n) { (void)m; (void)bytes; u64 k = 4000 * n;\n"
            '  __asm__ volatile("fmov v30.4s, #1.0\\nfmov v31.4s, #1.0\\n1:\\n' + body * 4 + f'subs %0, %0, #1\\nb.ne 1b\\n" : "+r"(k) :: "cc", {used});\n  return 4000ull * n * 96; }}\n')


def stream(mix):
    """run(): one pass over the arrays, 256 bytes of each a turn, with pairs of vector registers. Returns the bytes the instructions moved."""
    reads, writes = MIXES[mix]
    arrays = 1 if mix == "scale" else reads + writes
    code = []
    for at in range(0, 256, 32):
        code += [f"ldp q{4 * a}, q{4 * a + 1}, [x{9 + a}, #{at}]" for a in range(reads)]
        code += [f"stp q{0 if reads else 16}, q{1 if reads else 17}, [x{9 + (0 if mix == 'scale' else reads)}, #{at}]"] if writes else []
    code += [f"add x{9 + a}, x{9 + a}, #256" for a in range(arrays)]
    setup = "".join(f"add x{9 + a}, %1, %2, lsl #{0}\\n" if a == 1 else f"add x{9 + a}, %1, %2, lsl #1\\n" if a == 2 else "mov x9, %1\\n" for a in range(arrays))
    body = "\\n".join(code) + "\\n"
    # the arrays start two lines and a page apart, so that they never want the same place in a cache
    return (f"static u64 run(char *m, u64 bytes, int n) {{ (void)n; u64 each = bytes / {arrays} / 256 * 256, k = each / 256, step = each;\n"
            f'  __asm__ volatile("{setup}1:\\n{body}subs %0, %0, #1\\nb.ne 1b\\n" : "+r"(k) : "r"(m), "r"(step) : "cc", "memory", "x9", "x10", "x11", "v0", "v1", "v4", "v5", "v16", "v17");\n'
            f"  return each * {reads + writes}; }}\n")


def matrix(kind):
    """run(): one matrix multiply by Apple's own library, the only documented way to the matrix unit of a chip without SME."""
    c, t = ("s", "float") if kind == "f32" else ("d", "double")
    return (f"#define N 768\nstatic u64 run(char *m, u64 bytes, int n) {{ (void)n; (void)bytes; {t} *a = ({t} *)m, *b = a + N * N, *c = b + N * N;\n"
            f"  cblas_{c}gemm(101, 111, 111, N, N, N, 1, a, N, b, N, 0, c, N); return 2ull * N * N * N; }}\n")


def questions(p, e):
    """[(id, facts about it, code, threads, slow, bytes, samples, microseconds)]. p and e: how many cores of each kind."""
    out = []
    for core, slow in (("P", 0), ("E", 1)) if e else (("P", 0),):
        for k, (type_, form, how, ins, ops) in ARITHMETIC.items():
            out.append((f"{core}1.{k}", {"kind": "arithmetic", "cores": core, "threads": 1, "type": type_, "form": form, "how": how, "each": ops, "instruction": ins.split()[0]}, arithmetic(ins), 1, slow, 0, 60, 500))
        for level, size in SIZES[core].items():
            for mix in MIXES:
                out.append((f"{core}1.{level}.{mix}", {"kind": "bytes", "cores": core, "threads": 1, "level": level, "mix": mix, "size": size}, stream(mix), 1, slow, size, 60, 6000 if level == "mem" else 1000))
    for name, threads, slow in (("P", p, 0), ("E", e, 1), ("all", p + e, 0)):
        if not threads:
            continue
        core = "E" if name == "E" else "P"
        k = "f32.vector.fma"
        type_, form, how, ins, ops = ARITHMETIC[k]
        out.append((f"{name}{threads}.{k}", {"kind": "arithmetic", "cores": name, "threads": threads, "type": type_, "form": form, "how": how, "each": ops, "instruction": "fmla"}, arithmetic(ins), threads, slow, 0, 150, 5000))
        for level in ("l1", "l2", "mem"):
            size = SIZES["E" if name != "P" else "P"][level] if level != "l2" else SIZES[core]["l2"] // threads
            if name == "all" and level == "l2":
                size = 512 * KB                             # fits both kinds' second caches
            for mix in MIXES:
                out.append((f"{name}{threads}.{level}.{mix}", {"kind": "bytes", "cores": name, "threads": threads, "level": level, "mix": mix, "size": size}, stream(mix), threads, slow, size,
                            100 if level == "mem" else 80, 20000 if level == "mem" else 4000))
    for type_, size in (("f32", 3 * 768 * 768 * 4), ("f64", 3 * 768 * 768 * 8)):
        out.append((f"P1.{type_}.unit.matrix", {"kind": "arithmetic", "cores": "P", "threads": 1, "type": type_, "form": "unit", "how": "matrix", "each": 1, "instruction": f"cblas_{'s' if type_ == 'f32' else 'd'}gemm"},
                    matrix(type_), 1, 0, size, 40, 10000))
    return out


def ask(q):
    """Builds and runs one question. {"cycle": per cycle, "second": per second, ...} or {"refused": why}."""
    ident, about, code, threads, slow, size, samples, us = q
    unit = about["form"] == "unit" if about["kind"] == "arithmetic" else False
    with tempfile.TemporaryDirectory(prefix="roof-") as tmp:
        Path(tmp, "m.c").write_text(MAIN.replace("KERNELS", code))
        subprocess.run(["clang", "-O2", "-w", "-march=armv8.6-a+fp16", *(["-DMATRIX", "-framework", "Accelerate"] if unit else []), "m.c", "-o", "m"], cwd=tmp, check=True, capture_output=True, text=True)
        env = dict(os.environ, VECLIB_MAXIMUM_THREADS="1")
        run = subprocess.run([f"{tmp}/m", *map(str, (threads, slow, samples, us, size))], env=env, capture_output=True, text=True, timeout=240)
    if run.returncode:
        return {"refused": f"This chip doesn't have the instruction {about.get('instruction', '')}." if run.returncode == -4 else f"The run ended with code {run.returncode}."}
    rounds = {}
    for line in run.stdout.splitlines():
        s, _, *v = map(int, line.split())
        rounds.setdefault(s, []).append(v)
    each, good = about.get("each", 1), []
    for rows in rounds.values():
        mine, other = sum(r[3] for r in rows), sum(r[4] for r in rows)
        if about["cores"] == "E":
            mine, other = other, mine
        if about["cores"] != "all" and mine < 0.98 * (mine + other):
            continue                                        # it ran on the other kind of core
        share = min(r[2] / r[1] for r in rows)
        good.append({"share": share, "second": sum(r[0] * each / r[1] for r in rows) * 1e9, "cycle": sum(r[0] * each / max(1, r[3] + r[4]) for r in rows),
                     "ghz": statistics.mean((r[3] + r[4]) / max(1, r[2]) for r in rows), "nj": rows[0][5] / (rows[0][0] * each) if len(rows) == 1 else None})
    if len(good) < 3:
        return {"refused": "Fewer than three samples stayed on this kind of core."}
    alone = [g for g in good if g["share"] >= 0.9]
    if threads > 1 or about.get("level") == "mem":
        if len(alone) < 3:
            return {"refused": f"The Mac was too busy: in {len(alone)} of {len(good)} samples every thread had its core."}
    use = alone if len(alone) >= 3 else good
    by = sorted(use, key=lambda g: g["second"])
    cyc = sorted(g["cycle"] for g in use)
    best = by[-1]
    nj = sorted(g["nj"] for g in use if g["nj"])
    return {"second": best["second"], "middle": by[len(by) // 2]["second"], "cycle": cyc[int(0.9 * (len(cyc) - 1))], "cycle_middle": statistics.median(cyc), "cycle_low": cyc[0], "cycle_high": cyc[-1], "ghz": max(g["ghz"] for g in use),
            "samples": len(use), "of": len(rounds), "nj": statistics.median(nj) if nj else None}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    say = lambda k: subprocess.run(["/usr/sbin/sysctl", "-n", k], capture_output=True, text=True).stdout.strip()  # noqa: E731
    name = say("machdep.cpu.brand_string")
    if not name.startswith("Apple"):
        raise SystemExit("This measures Apple chips only.")
    ident = name.lower().replace(" ", "_")
    file = Path(argv[argv.index("--into") + 1]) if "--into" in argv else OUT / f"{ident}.json"
    most = float(argv[argv.index("--minutes") + 1]) * 60 if "--minutes" in argv else 40 if "--turn" in argv else None
    kept = json.loads(file.read_text()) if file.is_file() else {"chip": ident, "name": name, "p_cores": int(say("hw.perflevel0.physicalcpu") or 0), "e_cores": int(say("hw.perflevel1.physicalcpu") or 0),
                                                              "how": "python3 roofline/measure_mac.py", "answers": {}}
    again = argv[argv.index("--again") + 1] if "--again" in argv else None
    have = lambda q: kept["answers"].get(q[0], {})  # noqa: E731
    left = [q for q in questions(kept["p_cores"], kept["e_cores"]) if again and again in q[0] or not again and len(have(q).get("runs", [])) < RUNS and have(q).get("tries", 0) < TRIES]
    left.sort(key=lambda q: have(q).get("tries", 0))        # all of them once before any of them twice, so that the runs of one lie apart
    start, whole = time.time(), list(left)
    while left and "--minutes" in argv and len(whole) < RUNS * len(left):     # the rounds that --turn makes one after another
        whole += left
    for q in whole:
        if most and time.time() - start > most:
            break
        old, got = have(q), ask(q)
        runs, tries = old.get("runs", []), old.get("tries", 0) + 1
        if "refused" not in got:
            runs = [*runs, {**{k: float(f"{v:.5g}") if isinstance(v, float) else v for k, v in got.items()}, "when": datetime.datetime.now().isoformat(timespec="minutes"), "load": round(os.getloadavg()[0], 1)}]
        kept["answers"][q[0]] = {**q[1], "tries": tries, "runs": runs, **({} if runs else {"refused": got["refused"]})}
        kept["answers"] = dict(sorted(kept["answers"].items()))
        part = file.with_suffix(".part")                    # it may be stopped at any moment
        part.write_text(json.dumps(kept, indent=0) + "\n")
        part.replace(file)
        print(q[0], got.get("refused") or f"{got['cycle']:.2f} a cycle, {got['second'] / 1e9:.1f} G a second, {got['samples']} of {got['of']} samples", flush=True)
    return 1 if "--turn" in argv and not left else 0


if __name__ == "__main__":
    raise SystemExit(main())
