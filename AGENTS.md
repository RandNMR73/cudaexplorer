# AGENTS.md — Blackwell SASS & CUDA Explorer

Repo contents: CUDA Explorer (assembler/disassembler, KernelScope & KernelBox MCP), with overviews of the measured Blackwell laws ([uarch-wiki/README.md](uarch-wiki/README.md)) and the Pure-SASS playbook ([agent-wiki/README.md](agent-wiki/README.md)). The wiki pages those overviews describe are not published here.

- **Developing CUDA Explorer?** See [docs/development.md](docs/development.md).
- **Optimizing kernels (`B200 sm_100a`, `B300 sm_103a`, `GB202 sm_120a`)?** Follow the 5 rules below.

## Headspace Rules

1. **Roofline & architecture first:** Check useful bytes / measured DRAM ceiling and ideal L2-overlap bound before touching inner-loop ALU. Design waves, dual-die balance, warp roles, `c[0x3]` tables, and `tcgen05` TS folding first.
2. **Whole-scope `__sass__` + `else` twin:** Own addressing, scoreboards, loop, compute, and stores inside one `__sass__` block. Verify via `run {compare: true, ref: "stated", repeat: 5}` (plain `compare: true` without `ref` refuses on inline-SASS builds).
3. **CPU checks before GPU:** Build (`propose_version`), check syntax/safety (`inline_sass {dry_run: true}`, `sass_check` for both `all_exact` & `all_safe`), audit the **applied patch** (`sass_range {patch_id, opcodes: true}`, `sass_diagnose`, `sass_textedit {dump_only: true, columns: ["live", "bif"]}`, `sass_pipe`, `sass_banks` — `propose_version`'s census is the pre-apply marker build!), and preflight `ktime {check: true}` on CPU first.
4. **Right instrument per level (and `ktime` v1 BEFORE refactoring):** Profile your first verified v1 baseline with `ktime` before blindly refactoring geometry. Cold NCU (`profile`) for chip DRAM/L2/stalls → `ktime` (`.mark` in `__sass__`, `__mark__` in CUDA; `direct` + `loops: "immediate"` if `loop_uncaptured` dominates) for cross-SM/warp critical paths → native single-dispatch **`sweep`** (`help {topic: "speed"}`, NEVER sequential Python `for`-loop `run()`) for shape sweeps and same-board `bench_pair` ABBA for close races → `run {hang_snapshot: true}` (`bench: false`) / `run {sanitize: true}` for hangs & faults.
5. **Check settled laws first & verify `repeat: 5`:** Look for a settled law or a known dead end before testing a mechanism; require `repeat.stable == true` across tails and ring wraps.

## Routing Table

| Need | Reference |
|---|---|
| Whole-scope `__sass__`, `UR0..79`, scoreboards, `CREDUX` | `help {topic: "inline_sass"}`, [sass_atlas/08](studio/kerneltools/python/kerneltools/sass_atlas/08_shuffle_warp_special.md) |
| NCU, `ktime` SQL, `bench_pair`, hang/fault triage | `help {topic: "ktime"}`, `help {topic: "lenses"}` |
| `25.45 KiB` megakernel & verified idioms | [llama1b_b200_sass.cu](studio/kernelscope/demos/starting/llama1b_b200_sass/llama1b_b200_sass.cu) |
| Measured Blackwell laws: conventions and evidence tags | [uarch-wiki/README.md](uarch-wiki/README.md) |
| MCP setup for another repository | [docs/clients.md](docs/clients.md) |
