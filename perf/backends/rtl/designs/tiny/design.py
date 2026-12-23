"""The tiny vector accelerator, written for this project so that every reason to wait is known. docs/PERF_RTL.md says what each name means."""
from .assembler import model
from .assembler import program as assemble

TITLE = "Tiny vector accelerator"
ABOUT = "2 cores of 8 lanes, each with a scratchpad and a DMA engine, and one shared memory. Written for this tool."
SOURCE = {"files": ["tiny.sv", "core.sv"], "licence": "this repository's"}
SUFFIXES = (".tva",)
LANGUAGE = ASSEMBLY = "asm"
TOP, CLOCK, RESET, DONE = "tiny", "clk", "rst", "done"
READABLE = ["tiny", "core"]                 # modules whose signals can be watched and loaded
TARGETS = {"tiny": {"name": "Tiny accelerator, 2 cores x 8 lanes", "flags": []},
           "tiny-far-memory": {"name": "Tiny accelerator with its memory 200 cycles away", "flags": ["-GMEM_LATENCY=200"]}}
PARAMS = {"MEM_LATENCY": {"default": 40, "about": "cycles from asking the shared memory to its answer"}}
CLOCK_HZ = 1e9                              # only to draw a run in seconds; this design was never made into a chip
INDEX = {"c": 2}

CORE = "tiny.g_core[{c}].core."
SIGNALS = {n + "[c]": CORE + n for n in (
    "running fetch pc tag redirect after_jump id_valid id_pc id_tag issue i_vector i_control i_lanes "
    "src_busy src_tag w_dep w_dep_div w_dep_bank w_dep_mem w_div w_lq_bank w_lq w_dma w_dma_order w_dma_wait w_drain w_barrier "
    "is_ls is_dma div_busy div_done lq_n mq_n ls_conflict ls_mem_wait ls_spm ls_sent ls_pop ls_answer dma_busy dma_left dma_port dma_answer dma_sent dma_out dma_tag "
    "dma_bank ls_bank quiet t_alu t_alu_tag t_mul t_mul_tag t_mul_any t_div_tag t_spm t_spm_tag t_head_tag t_mem_tag t_store t_dma_end").split()}
SIGNALS |= {"m_valid": "tiny.m_valid", "m_ready": "tiny.m_ready", "m_write": "tiny.m_write", "r_valid": "tiny.r_valid", "at_barrier": "tiny.at_barrier",
            "all_running": "tiny.running"}
WINDOW = {"va[c]": CORE + "va", "vb[c]": CORE + "vb", "vd[c]": CORE + "vd", "mask[c]": CORE + "mask", "r_data": "tiny.r_data"}     # wide: only in the window

# What starts one instruction after another. At most one starts in a cycle in each `slot`; every other cycle gets the first of `waits` that is true.
ISSUE = {
    "unit": "core {c}", "kind": "core", "parent": "chip", "slot": "core {c}",
    "alive": "running[c]", "fires": "issue[c]", "valid": "id_valid[c]", "pc": "id_pc[c]", "tag": "id_tag[c]",
    "lanes": 8, "active": "i_lanes[c]", "lanes_word": "lanes switched off by the mask",
    "work": [{"when": "i_vector[c]", "cause": "compute", "detail": "vector instruction started"},
             {"when": "i_control[c]", "cause": "overhead", "detail": "loop, address and control instructions"}],
    "waits": [
        {"when": "!id_valid[c] and after_jump[c]", "cause": "branch", "detail": "empty after a jump", "signals": ["redirect[c]", "after_jump[c]", "id_valid[c]", "pc[c]"]},
        {"when": "!id_valid[c]", "cause": "launch", "detail": "first fetch", "signals": ["running[c]", "fetch[c]", "id_valid[c]"]},
        {"when": "w_dep[c]", "cause": "dependency", "detail": "register still being computed", "by": "src_tag[c]", "signals": ["src_busy[c]", "src_tag[c]", "w_dep[c]", "t_mul_any[c]", "t_mul[c]", "t_alu[c]", "t_spm[c]"]},
        {"when": "w_dep_div[c]", "cause": "divide", "detail": "register comes from the divider", "by": "src_tag[c]", "signals": ["src_busy[c]", "src_tag[c]", "w_dep_div[c]", "div_busy[c]", "div_done[c]"]},
        {"when": "w_div[c]", "cause": "divide", "detail": "the one divider is taken", "by": "t_div_tag[c]", "signals": ["w_div[c]", "div_busy[c]", "div_done[c]", "t_div_tag[c]"]},
        {"when": "w_dep_bank[c]", "cause": "sharing", "detail": "scratchpad bank conflict with the DMA engine", "by": "src_tag[c]", "signals": ["w_dep_bank[c]", "ls_conflict[c]", "ls_bank[c]", "dma_bank[c]", "dma_port[c]", "lq_n[c]"]},
        {"when": "w_lq_bank[c]", "cause": "sharing", "detail": "load/store queue full behind a scratchpad bank conflict", "by": "t_head_tag[c]", "signals": ["w_lq_bank[c]", "ls_conflict[c]", "ls_bank[c]", "dma_bank[c]", "dma_port[c]", "lq_n[c]"]},
        {"when": "w_dep_mem[c]", "cause": "memory", "detail": "register comes from main memory", "by": "src_tag[c]", "signals": ["w_dep_mem[c]", "src_tag[c]", "ls_sent[c]", "mq_n[c]", "ls_answer[c]", "m_valid", "r_valid"]},
        {"when": "w_lq[c]", "cause": "memory", "detail": "load/store queue full behind main memory", "by": "t_head_tag[c]", "signals": ["w_lq[c]", "lq_n[c]", "mq_n[c]", "ls_sent[c]", "ls_answer[c]", "m_valid", "m_ready"]},
        {"when": "w_dma[c]", "cause": "memory", "detail": "the DMA engine is still copying", "by": "dma_tag[c]", "signals": ["w_dma[c]", "dma_busy[c]", "dma_left[c]", "dma_answer[c]"]},
        {"when": "w_dma_wait[c]", "cause": "memory", "detail": "waiting for the DMA engine", "by": "dma_tag[c]", "signals": ["w_dma_wait[c]", "dma_busy[c]", "dma_left[c]", "dma_answer[c]", "m_valid", "r_valid"]},
        {"when": "w_dma_order[c]", "cause": "dependency", "detail": "earlier loads and stores before a copy", "by": "t_head_tag[c]", "signals": ["w_dma_order[c]", "lq_n[c]", "ls_pop[c]"]},
        {"when": "w_drain[c]", "cause": "memory", "detail": "earlier work ending before a barrier or halt", "signals": ["w_drain[c]", "quiet[c]", "lq_n[c]", "mq_n[c]", "dma_busy[c]"]},
        {"when": "w_barrier[c]", "cause": "imbalance", "detail": "at the barrier, the other core is not", "signals": ["w_barrier[c]", "at_barrier", "all_running"]}],
    "idle": [{"when": "all_running != 0", "cause": "imbalance", "detail": "finished, the other core is not", "signals": ["running[c]", "all_running"]},
             {"when": "all_running == 0", "cause": "launch", "detail": "starting and stopping", "signals": ["running[c]", "all_running"]}]}

# Where an instruction is, in order. `at` is true in the first cycle of the stage for the instruction `tag`, `after` cycles later if given.
STAGES = [
    {"name": "Fetch", "at": "fetch[c]", "tag": "tag[c]", "pc": "pc[c]"},
    {"name": "Decode", "at": "id_valid[c]", "tag": "id_tag[c]"},
    {"name": "Start", "at": "issue[c]", "tag": "id_tag[c]"},
    {"name": "Queue", "at": "issue[c] and is_ls[c]", "tag": "id_tag[c]", "after": 1},
    {"name": "Execute", "at": "issue[c] and i_vector[c] and !is_ls[c] and !is_dma[c]", "tag": "id_tag[c]", "after": 1},
    {"name": "Memory", "at": "issue[c] and is_dma[c]", "tag": "id_tag[c]", "after": 1},
    {"name": "Memory", "at": "ls_sent[c]", "tag": "t_head_tag[c]", "after": 1},
    {"name": "Done", "at": "issue[c] and i_control[c]", "tag": "id_tag[c]", "end": True},
    {"name": "Done", "at": "t_alu[c]", "tag": "t_alu_tag[c]", "end": True},
    {"name": "Done", "at": "t_mul[c]", "tag": "t_mul_tag[c]", "end": True},
    {"name": "Done", "at": "div_done[c]", "tag": "t_div_tag[c]", "end": True},
    {"name": "Done", "at": "t_spm[c]", "tag": "t_spm_tag[c]", "end": True},
    {"name": "Done", "at": "t_store[c]", "tag": "t_head_tag[c]", "end": True},
    {"name": "Done", "at": "ls_answer[c]", "tag": "t_mem_tag[c]", "end": True},
    {"name": "Done", "at": "t_dma_end[c]", "tag": "dma_tag[c]", "end": True}]

PARTS = [
    {"unit": "memory", "kind": "memory", "parent": "chip", "busy": "m_valid != 0"},
    {"unit": "core {c} adders", "kind": "adder pipe", "parent": "core {c}", "busy": "t_alu[c]"},
    {"unit": "core {c} multipliers", "kind": "multiplier pipe", "parent": "core {c}", "busy": "t_mul_any[c]"},
    {"unit": "core {c} divider", "kind": "divider", "parent": "core {c}", "busy": "div_busy[c]"},
    {"unit": "core {c} load/store", "kind": "load/store unit", "parent": "core {c}", "busy": "lq_n[c] != 0 or mq_n[c] != 0"},
    {"unit": "core {c} DMA", "kind": "DMA engine", "parent": "core {c}", "busy": "dma_busy[c]"},
    {"unit": "core {c} scratchpad", "kind": "scratchpad", "parent": "core {c}", "busy": "dma_port[c] or ls_spm[c]"}]
MOVES = [
    {"from": "memory", "to": "core {c} scratchpad", "bytes": "32 * dma_answer[c]", "most": 32},
    {"from": "core {c} scratchpad", "to": "memory", "bytes": "32 * (dma_sent[c] and dma_out[c])", "most": 32},
    {"from": "memory", "to": "core {c}", "bytes": "32 * ls_answer[c]", "most": 32},
    {"from": "core {c}", "to": "memory", "bytes": "32 * (ls_sent[c] and t_store[c])", "most": 32}]
LIMITS = [{"reason": "one vector instruction started a cycle in each core", "each": "i_vector[c]"},
          {"reason": "main memory takes one row a cycle", "all": "m_valid != 0"}]
# `also`: causes that go away together with this one when the advice is followed
ADVICE = {
    "dependency": {"try": "Give the unit independent work while it waits: take several rows at a time, or keep several running totals and add them at the end."},
    "divide": {"try": "Replace the division: a shift for a power of two, or a multiplication by the reciprocal and a shift. Those start every cycle."},
    "memory": {"try": "Copy larger blocks into the scratchpad with dma.in, before they are needed, and load from there."},
    "sharing": {"try": "Put the rows being copied and the rows being worked on in different scratchpad banks (256 rows each)."},
    "branch": {"try": "Use a hardware loop (loop ... endloop), which costs nothing to go round, instead of a jump.", "also": ["overhead"]},
    "overhead": {"try": "Step addresses in the load or store itself, (x2)+1, and use a hardware loop, so no instruction only counts."},
    "imbalance": {"try": "Share the rows out evenly between the cores."},
    "divergence": {"try": "Do the work once for all lanes with constants chosen for each lane, or jump over it when no lane needs it, instead of a masked pass for each case."}}


def load(path, function, inputs, threads):
    """The program as the design wants it: what goes in each memory, and which source line each program counter is."""
    p = assemble(path, function, inputs, threads)
    return {"memories": {"tiny.imem": p["words"], "tiny.mem": p["mem"], "tiny.use_cores": [p["cores"]]}, "rows": p["rows"], "function": p["function"],
            "inputs": p["params"], "generated": True, "check": ["tiny.mem"], "program": p, "used": {"c": p["cores"]}}


def check(loaded, dumps):
    """Whether the design computed what the instruction set says it should: None, or what is wrong."""
    want = model(loaded["program"])["mem"]
    got = dumps["tiny.mem"]
    bad = next((i for i, (a, b) in enumerate(zip(want, got)) if a != b), None)
    return None if bad is None else f"Row {bad // 8}, lane {bad % 8} of memory is {got[bad]:#x} and should be {want[bad]:#x}."


def answer(loaded, dumps):
    """What the program was asked for, to see that a faster version still gives it."""
    at = loaded["program"]["out"]
    return list(dumps["tiny.mem"][at[0] * 8:sum(at) * 8]) if at else None
