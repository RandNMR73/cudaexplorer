"""Writes the made-up recordings: python3 perf/backends/linux/planted/make.py

They follow perf's documented CSV and the script's own format. They test the reading and the reasoning, not a machine, and every one says `made_up yes`.
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent
X86 = ["arch x86_64", "cpu model_name Made-up Xeon", "cpu vendor_id GenuineIntel", "cores 16", "kernel 6.12.0"]
ARM = ["arch aarch64", "cpu CPU_implementer 0x41", "cpu CPU_part 0xd4f", "cores 64", "kernel 6.8.0"]
RISCV = ["arch riscv64", "cpu isa rv64gcv", "cpu uarch made,up-core", "cores 8", "kernel 6.6.0"]
POWER = ["arch ppc64le", "cpu cpu POWER10 (made up)", "cores 32", "kernel 6.4.0"]
Z = ["arch s390x", "cpu machine 3931", "cores 4", "kernel 5.14.0"]


def topdown(work, front, wrong, back, style="intel", memory=None, mispredicts=None, counted=100.0):
    """Four slot shares in percent, as perf prints them for each maker, and the second level when `memory` is given."""
    names = {"intel": ("tma_retiring", "tma_frontend_bound", "tma_bad_speculation", "tma_backend_bound"), "amd": ("retiring", "frontend_bound", "bad_speculation", "backend_bound")}
    names["arm"] = names["amd"]
    rows = [f"{1000 * v:.0f},,made_up_event_{i},2000000000,{counted:.2f},{v:.1f},%  {n}" for i, (n, v) in enumerate(zip(names[style], (work, front, wrong, back)))]
    if memory is not None:
        two = {"intel": ("tma_memory_bound", "tma_core_bound"), "amd": ("backend_bound_memory", "backend_bound_cpu")}[style]
        rows += [f",,,,,{memory:.1f},%  {two[0]}", f",,,,,{back - memory:.1f},%  {two[1]}"]
    if mispredicts is not None:
        two = {"intel": ("tma_branch_mispredicts", "tma_machine_clears"), "amd": ("bad_speculation_mispredicts", "bad_speculation_pipeline_restarts")}[style]
        rows += [f",,,,,{mispredicts:.1f},%  {two[0]}", f",,,,,{wrong - mispredicts:.1f},%  {two[1]}"]
    return rows


def log(machine, program, seconds, moments, threads, user, system, counts=(), functions=(), lines=(), energy=(), more=(), perf=True):
    """`moments` in percent; `threads` as (looks, running, seconds on a core, seconds in line, name)."""
    out = ["linuxlog 1", "made_up yes", *machine, f"program {program}", "load 0.2", "paranoid 1", "exit 0", f"wall {seconds:.2f}", f"user {user:.2f}", f"system {system:.2f}", "minor_faults 420", "major_faults 0", *more]
    out += [f"energy_state {'yes' if energy else 'refused'}", *(f"energy {e}" for e in energy)]
    looks = seconds * 20
    out += ["watched", *(f"moment {looks * v / 100:.0f} {k}" for k, v in moments.items())]
    out += [f"thread {n} {r} {ran * 1e9:.0f} {wait * 1e9:.0f} {name}" for n, r, ran, wait, name in threads]
    if perf:
        out += ["counts", f"{seconds * 1e9:.0f},ns,duration_time,{seconds * 1e9:.0f},100.00,,", f"{(user + system) * 1e3:.2f},msec,task-clock,{(user + system) * 1e9:.0f},100.00,{(user + system) / seconds:.3f},CPUs utilized",
                "37,,context-switches,2000000000,100.00,18.500,/sec", *counts]
        out += ["functions cycles", *(f"{s:.2f}%|{program}|{lib}|[.] {fn}" for s, lib, fn in functions), "lines", *(f"{s:.2f}%|{at}|[.] {fn}" for s, at, fn in lines)]
    return "\n".join([*out, "end", ""])


ONE = {"running": 100}


def one(seconds, name):
    return [(int(seconds * 20), int(seconds * 20), seconds * 0.995, seconds * 0.001, name)]


CASES = {
    # tuned on
    "graph": log(X86, "graph", 4, ONE, one(4, "graph"), 3.95, 0.03, topdown(8, 3, 1, 88, memory=82), [(91.2, "graph", "follow")], [(90.8, "graph.c:12", "follow")], ["intel-rapl:0 package-0 1000000 121000000 262143328850"]),
    "sorter": log(X86[:1] + ["cpu model_name Made-up EPYC", "cpu vendor_id AuthenticAMD", "cores 32", "kernel 6.9.0"], "sorter", 2, ONE, one(2, "sorter"), 1.97, 0.02,
                  topdown(28, 12, 52, 8, "amd", memory=2, mispredicts=51), [(83.0, "sorter", "pick")], [(80.1, "sorter.c:9", "pick")]),
    "fetcher": log(ARM, "fetcher", 5, {"running": 6, "sk_wait_data": 60, "futex_wait_queue+inet_csk_accept+do_epoll_wait": 34}, [(100, 6, 0.28, 0.0, "fetcher"), (100, 1, 0.02, 0.0, "worker")], 0.2, 0.1, topdown(30, 30, 10, 30, "arm")),
    "adder": log(X86, "adder", 3, ONE, one(3, "adder"), 2.98, 0.01, topdown(93, 2, 1, 4, memory=1), [(98.0, "adder", "add")]),
    "ledger": log(RISCV, "ledger", 6, {"running": 21, "futex_wait_queue": 79}, [(120, 13, 0.6, 0.01, "ledger"), (120, 13, 0.6, 0.01, "ledger")], 1.1, 0.1, perf=False, more=["no_perf perf isn't installed"]),
    # held out: written before the rules were tuned, and not looked at while tuning
    "importer": log(Z, "importer", 8, {"running": 22, "D:folio_wait_bit_common": 70, "D:io_schedule": 8}, [(160, 35, 1.7, 0.02, "importer")], 1.2, 0.5, perf=False, more=["no_perf perf isn't installed"]),
    "crowd": log(POWER, "crowd", 4, ONE, [(80, 80, 1.0, 3.0, f"crowd-{i}") for i in range(8)], 7.9, 0.1, ["9000000000,,cycles,2000000000,100.00,,", "12000000000,,instructions,2000000000,100.00,1.33,insn per cycle"]),
    "clerk": log(X86, "clerk", 3, {"running": 9, "hrtimer_nanosleep": 91}, [(60, 5, 0.25, 0.0, "clerk")], 0.2, 0.05, topdown(40, 25, 10, 25, memory=15)),
    "mapper": log(ARM, "mapper", 2, ONE, one(2, "mapper"), 0.3, 1.68, topdown(35, 20, 5, 40, "arm"), [(70.0, "[kernel.kallsyms]", "clear_page")], more=["container_limit 0 0 0 0"]),
    "browser": log(X86, "browser", 3, ONE, one(3, "browser"), 2.95, 0.04, topdown(22, 61, 6, 11, memory=5, mispredicts=5), [(12.0, "browser", "render"), (9.0, "browser", "style")]),
    "solver": log(X86, "solver", 3, ONE, one(3, "solver"), 2.98, 0.01, topdown(24, 1, 1, 74, memory=3), [(97.0, "solver", "step")], [(96.0, "solver.rs:41", "step")]),
}
if __name__ == "__main__":
    for name, text in CASES.items():
        (HERE / f"{name}.linuxlog").write_text(text)
