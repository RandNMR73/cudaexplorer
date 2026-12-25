"""Makes the counter files the tests read: python3 perf/backends/trace/planted/counter_make.py

All of them are made up, in the layout Nsight Compute and rocprofv3 write. No GPU ran. counter_answers.json was written first.
"""
from __future__ import annotations

import csv
import io
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUN = ["100", "made_up", "127.0.0.1"]
LEFT = ["ID", "Process ID", "Process Name", "Host Name", "Kernel Name", "Context", "Stream", "Block Size", "Grid Size", "Device", "CC"]
DETAIL = LEFT + ["Section Name", "Metric Name", "Metric Unit", "Metric Value", "Rule Name", "Rule Type", "Rule Description", "Estimated Speedup Type", "Estimated Speedup"]


def table(rows, before="") -> str:
    out = io.StringIO()
    csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\n").writerows(rows)
    return before + out.getvalue()


def details(kernel, metrics, rules=()) -> str:
    """`--page details --csv`, with the lines ncu prints before the table."""
    left = ["0", *RUN, kernel, "1", "7", "(256, 1, 1)", "(4096, 1, 1)", "0", "12.0"]
    rows = [DETAIL] + [left + [s, n, u, v, "", "", "", "", ""] for s, n, u, v in metrics] + [left + [s, "", "", "", r, "OPT", text, kind, most] for s, r, text, kind, most in rules]
    return table(rows, "==PROF== Connected to process 100 (made_up)\n==PROF== Disconnected from process 100\n")


def raw(kernel, counters) -> str:
    """`--page raw --csv`: one row for each launch, the units in the row under the names."""
    left = ["0", *RUN, kernel, "1", "7", "(256, 1, 1)", "(4096, 1, 1)", "0", "12.0"]
    return table([LEFT + [n for n, _, _ in counters], [""] * len(LEFT) + [u for _, u, _ in counters], left + [v for _, _, v in counters]])


def source() -> str:
    """`--page source --print-source cuda,sass`: each line of the program, and under it the instructions it became, which must not be counted again."""
    reasons = ["stall_barrier", "stall_long_sb", "stall_selected"]
    head = ["Line No", "Source", "Address", "Source", "Warp Stall Sampling (All Samples)", "Warp Stall Sampling (Not-issued Samples)", "# Samples", "Instructions Executed", "Thread Instructions Executed"]
    head += reasons + [f"{r} (Not Issued)" for r in reasons]
    line = [["12", "__syncthreads();", "-", "-", "850", "800", "850", "50", "1600", "800", "0", "50", "800", "0", "0"],
            ["", "", "0x100", "BAR.SYNC.DEFER_BLOCKING 0x0", "850", "800", "850", "50", "1600", "800", "0", "50", "800", "0", "0"],
            ["15", "s += a[i];", "-", "-", "150", "100", "150", "50", "1600", "0", "100", "50", "0", "100", "0"],
            ["", "", "0x110", "LDG.E R2, [R4]", "0", "0", "0", "25", "800", "0", "0", "0", "0", "0", "0"],
            ["", "", "0x120", "FADD R1, R1, R2", "150", "100", "150", "25", "800", "0", "100", "50", "0", "100", "0"]]
    return table([["File Path", "/home/ann/src/reduce.cu"], ["Function Name", "void reduce<float>(const float *, float *, int)"], head, *line])


def rocprof() -> list:
    """(dispatch, kernel, start, end, counters)."""
    scale = {"SQ_WAVES": 1000, "SQ_WAVE_CYCLES": 4000, "SQ_ACTIVE_INST_ANY": 1000, "SQ_WAIT_ANY": 2500, "SQ_WAIT_INST_ANY": 500, "TCC_HIT_sum": 3_000_000, "TCC_MISS_sum": 1_000_000,
             "TCP_TOTAL_CACHE_ACCESSES_sum": 8_000_000, "TCP_TCC_READ_REQ_sum": 3_000_000, "TCP_TCC_WRITE_REQ_sum": 1_000_000, "TCP_TCC_ATOMIC_WITH_RET_REQ_sum": 0, "TCP_TCC_ATOMIC_WITHOUT_RET_REQ_sum": 0,
             "TCC_EA0_RDREQ_sum": 1_000_000, "TCC_EA0_RDREQ_32B_sum": 0, "TCC_BUBBLE_sum": 0, "TCC_EA0_WRREQ_sum": 500_000, "TCC_EA0_WRREQ_64B_sum": 500_000}
    sort = {"SQ_WAVES": 1000, "SQ_WAVE_CYCLES": 8000, "SQ_ACTIVE_INST_ANY": 2000, "SQ_WAIT_ANY": 5000, "SQ_WAIT_INST_ANY": 1000, "SQ_LDS_IDX_ACTIVE": 3000, "SQ_LDS_BANK_CONFLICT": 1000}
    return [(1, "scale(float*, float const*, int)", 1_000_000, 2_000_000, scale), (2, "sort(int*, int)", 3_000_000, 5_000_000, sort)]


def files() -> dict:
    cols = ["Correlation_Id", "Dispatch_Id", "Agent_Id", "Queue_Id", "Process_Id", "Thread_Id", "Grid_Size", "Kernel_Id", "Kernel_Name", "Workgroup_Size", "LDS_Block_Size", "Scratch_Size", "VGPR_Count", "Accum_VGPR_Count", "SGPR_Count",
            "Counter_Name", "Counter_Value", "Start_Timestamp", "End_Timestamp"]
    long = [cols] + [[i, i, "Agent 1", 1, 100, 100, 1048576, i, k, 64, 0, 0, 8, 0, 16, n, f"{v:.6f}", a, b] for i, k, a, b, c in rocprof() for n, v in c.items()]
    names = list(dict.fromkeys(n for *_, c in rocprof() for n in c))
    wide = [["Dispatch_ID", "Kernel_Name", "GPU_ID", "Grid_Size", "Workgroup_Size", *names, "Start_Timestamp", "End_Timestamp"]] + [[i, k, 4, 1048576, 64, *(c.get(n, "") for n in names), a, b] for i, k, a, b, c in rocprof()]
    return {
        "nsight_details.csv": details("void scale<float>(float *, const float *, int)", [
            ("GPU Speed Of Light Throughput", "Elapsed Cycles", "cycle", "1,000,000"), ("GPU Speed Of Light Throughput", "SM Active Cycles", "cycle", "980,000"), ("GPU Speed Of Light Throughput", "Duration", "nsecond", "1,000,000"),
            ("GPU Speed Of Light Throughput", "Memory Throughput", "%", "85.00"), ("GPU Speed Of Light Throughput", "DRAM Throughput", "%", "85.00"), ("Memory Workload Analysis", "Memory Throughput", "byte/second", "200,000,000,000"),
            ("Memory Workload Analysis", "L1/TEX Hit Rate", "%", "20"), ("Memory Workload Analysis", "L2 Hit Rate", "%", "30"), ("Scheduler Statistics", "One or More Eligible", "%", "10.00"),
            ("Warp State Statistics", "Avg. Not Predicated Off Threads Per Warp", "", "32"), ("Warp State Statistics", "Stall Long Scoreboard", "inst", "45.0"), ("Warp State Statistics", "Stall Wait", "inst", "5.0"),
            ("Warp State Statistics", "Stall Not Selected", "inst", "1.0"), ("Occupancy", "Achieved Occupancy", "%", "75")],
            [("WarpStateStats", "CPIStall", "On average, each warp of this kernel waits for memory. Made up.", "global", "80.0")]),
        "nsight_raw.csv": raw("tiny(float *)", [("gpu__time_duration.sum", "ns", "100000"), ("sm__cycles_elapsed.max", "cycle", "100000"), ("sm__cycles_active.avg", "cycle", "8000"), ("sm__cycles_active.max", "cycle", "10000"),
                                              ("smsp__issue_active.avg.pct_of_peak_sustained_active", "%", "50"), ("smsp__thread_inst_executed_per_inst_executed.ratio", "", "32")]),
        "nsight_lanes.csv": raw("branchy(float *)", [("gpu__time_duration.sum", "ms", "2"), ("sm__cycles_elapsed.max", "cycle", "2000000"), ("sm__cycles_active.avg", "cycle", "2000000"), ("sm__cycles_active.max", "cycle", "2000000"),
                                                   ("smsp__issue_active.avg.pct_of_peak_sustained_active", "%", "80"), ("smsp__thread_inst_executed_per_inst_executed.ratio", "", "8")]),
        "nsight_full.csv": details("fma_loop(float *)", [
            ("GPU Speed Of Light Throughput", "Elapsed Cycles", "cycle", "1000000"), ("GPU Speed Of Light Throughput", "SM Active Cycles", "cycle", "990000"), ("GPU Speed Of Light Throughput", "Duration", "nsecond", "1000000"),
            ("Scheduler Statistics", "One or More Eligible", "%", "95.00"), ("Warp State Statistics", "Avg. Not Predicated Off Threads Per Warp", "", "32")]),
        "nsight_source.csv": source(), "rocprof_counters.csv": table(long), "rocprof_wide.csv": table(wide)}


if __name__ == "__main__":
    for name, text in files().items():
        (HERE / name).write_text(text)
