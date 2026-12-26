"""What Tenstorrent's documents say of Wormhole and Blackhole, written to chips/wormhole.json and chips/blackhole.json.

    python3 tt/chip_facts.py            write both files
    python3 tt/chip_facts.py --check    open every cited page and look for the figure in it (needs the copy `tt-setup` fetches)

Every fact names its page and the words that carry the figure there, so a wrong or outdated one fails the check. ttsim is never a source.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tt"))

REPORT = "https://github.com/tenstorrent/tt-perf-report/tree/0f3b70b"
METAL = "https://github.com/tenstorrent/tt-metal/blob/345c4fbe5710dc5881d50fecd9b644fe060386be/"
NOC_TIMES = METAL + "tt_metal/impl/experimental/noc_estimator/latencies/noc_latencies.yaml"
DRAM_REPORT = METAL + "tech_reports/Saturating_DRAM_bandwidth/Saturating_DRAM_bandwidth.md"
LINK_REPORT = METAL + "tech_reports/CCLs/CCL_bandwidth.md"
HOST_REPORT = METAL + "tech_reports/PCIe_bandwidth/PCIe_bandwidth.md"
COUNTERS = METAL + "tt_metal/tt-llk/docs/performance_counters/hardware_reference.md"
WH, BH = "wormhole", "blackhole"
NAMES = {WH: "Wormhole", BH: "Blackhole"}
T, C = "TensixTile/", "TensixTile/TensixCoprocessor/"
RV, NOC = T + "BabyRISCV/README.md", "WormholeB0/NoC/README.md"

# id, name, parent, count (Wormhole, Blackhole; None: not on that chip), one sentence
UNITS = [
    ("tensix", "Tensix tile", None, 80, 140, "A compute tile: its own memory, five small RISC-V cores and one coprocessor for matrices and vectors."),
    ("l1", "L1 memory", "tensix", 1, 1, "The tile's own plain memory, which programs manage themselves. It isn't a cache."),
    ("riscv", "RISC-V cores", "tensix", 5, 5, "B and NC move data; T0, T1 and T2 push instructions to the coprocessor's unpack, math and pack threads."),
    ("coprocessor", "Tensix coprocessor", "tensix", 1, 1, "Runs three instruction threads at once on nine shared execution units."),
    ("unpacker", "Unpackers", "coprocessor", 2, 2, "Bring data from L1 into the source registers and convert its format. 0 fills SrcA or Dst, 1 fills SrcB."),
    ("src", "SrcA and SrcB", "coprocessor", 2, 2, "Two staging registers for the matrix unit. Each has two banks, so one fills while the other is used."),
    ("matrix", "Matrix unit (FPU)", "coprocessor", 1, 1, "Multiplies small matrices from SrcA and SrcB and adds the result to Dst, at low precision."),
    ("dst", "Dst", "coprocessor", 1, 1, "The register the matrix and vector units write results to, before a packer takes them to L1."),
    ("vector", "Vector unit (SFPU)", "coprocessor", 1, 1, "Works on 32 values of 32 bits at once, for what the matrix unit can't do or needs more precision for."),
    ("packer", "Packers", "coprocessor", 4, 1, "Take results from Dst to L1 and convert their format."),
    ("scalar", "Scalar unit (ThCon)", "coprocessor", 1, 1, "Integer arithmetic on the coprocessor's own registers, and atomic operations on L1."),
    ("sync", "Sync unit", "coprocessor", 1, 1, "Semaphores and mutexes that keep the three threads in step."),
    ("mover", "Mover", "tensix", 1, 1, "Copies or clears L1 without a RISC-V core touching the data."),
    ("noc", "Networks on chip", None, 2, 2, "Two separate networks join every tile in a ring both ways. NoC 0 goes right then down, NoC 1 up then left."),
    ("dram", "DRAM tiles", None, 18, 24, "Doors to the GDDR6 memory. Three tiles open onto the same memory, so traffic can be spread over them."),
    ("ethernet", "Ethernet tiles", None, 16, 14, "Links to other Tenstorrent chips, each with its own memory and RISC-V."),
    ("pcie", "PCI Express tiles", None, 1, 2, "The link to the host computer."),
    ("l2cpu", "L2CPU tiles", None, None, 4, "Four 64-bit SiFive x280 processors each, which can run ordinary programs."),
    ("arc", "ARC tile", None, 1, 1, "Runs the board's own management firmware, not your programs."),
    ("security", "Security tile", None, None, 1, "Chip and board management, not your programs."),
]
T_MEASURED = "Tenstorrent measured this; nobody measured it here."
WH_PAGE, BH_PAGE = "WormholeB0/README.md", "BlackholeA0/README.md"
# unit, name, value, unit of the value, page, the words that carry it there, note
BOTH = [
    ("l1", "Narrow write or atomic: how long its bank is busy", 5, "cycles", T + "L1.md", r"Narrow writes of less than 128 bits.*five cycles", "Any write under 128 bits."),
    ("riscv", "How it runs", "in order, one instruction a cycle", None, RV, r"32-bit in-order single-issue", ""),
    ("riscv", "Integer division", "2, or 6 to 33", "cycles", RV, r"between six and 33 cycles", "2 when dividing by zero or one."),
    ("riscv", "Instruction cache of B, T0 and T2", 2048, "bytes", T + "BabyRISCV/InstructionCache.md", r"\|2 KiB\|2 KiB\|512 bytes\|2 KiB\|512 bytes\|", "Each."),
    ("riscv", "Instruction cache of T1 and NC", 512, "bytes", T + "BabyRISCV/InstructionCache.md", r"\|2 KiB\|2 KiB\|512 bytes\|2 KiB\|512 bytes\|", "Each."),
    ("riscv", "Fastest load from L1 itself", 8, "cycles", RV, r"L1 scratchpad RAM \((1464|1536) KiB\).*≥ 8", "At least; more when ports or banks collide. 7 independent instructions can hide it."),
    ("riscv", "Load from the core's own data memory", 2, "cycles", RV, r"(Core-local data RAM.*<td>2</td>|L0 data cache hit \| 2)", ""),
    ("coprocessor", "Instructions started per thread", 1, "instructions/cycle", C + "README.md", r"up to one instruction per thread per cycle", "Three threads."),
    ("coprocessor", "Execution units", 9, None, C + "README.md", r"nine on Wormhole and Blackhole", ""),
    ("coprocessor", "Replay buffer", 32, "instructions", C + "REPLAY.md", r"Wormhole and Blackhole have 32 entries per thread", "For each thread."),
    ("coprocessor", "Wait after an expanded MOP", 1, "cycles", C + "MOPExpander.md", r"one cycle transition penalty", "Only when the next instruction isn't a MOP too."),
    ("unpacker", "L1 read by one unpacker alone", 64, "bytes/cycle", T + "L1.md", r"four 128-bit reads from L1 per cycle", "In theory, plus exponents for BFP formats. The page draws Wormhole's ports."),
    ("unpacker", "L1 read by both unpackers together", 80, "bytes/cycle", T + "L1.md", r"jointly achieve five 128-bit reads", "In theory, plus exponents for BFP formats: together they don't get twice one."),
    ("src", "Rows in a bank", 64, "rows", C + "SrcASrcB.md", r"2 banks of 64 rows of 16 columns of 19-bit data", "16 columns of 19 bits, and 2 banks in each of SrcA and SrcB."),
    ("matrix", "MVMUL: shapes", "8x16 by 16x16", None, C + "MVMUL.md", r"aligned 8x16 matrix.*aligned 16x16 matrix", "SrcB times SrcA, added to 8x16 of Dst."),
    ("matrix", "MVMUL, DOTPV, GAPOOL, ELWMUL: rate", 1, "instructions/cycle", C + "MatrixUnit.md", r"`MVMUL`, `DOTPV`, `GAPOOL`, `ELWMUL`\|1 ", "One instruction for each fidelity phase, so 4 phases take 4 times as long."),
    ("matrix", "MVMUL, DOTPV, GAPOOL, ELWMUL: latency", 5, "cycles", C + "MatrixUnit.md", r"`ELWMUL`\|1 \(†\)\|5\|", ""),
    ("matrix", "GMPOOL, ELWADD, ELWSUB: rate", 1, "instructions/cycle", C + "MatrixUnit.md", r"`GMPOOL`, `ELWADD`, `ELWSUB`\|1\|5\|", "They need no fidelity phases."),
    ("matrix", "SHIFTXB: rate", 0.5, "instructions/cycle", C + "MatrixUnit.md", r"`SHIFTXB`\|0\.5\|2\|", ""),
    ("matrix", "Bits of SrcA one phase multiplies", 5, "bits", C + "MVMUL.md", r"at most 5 bits of `SrcA`", "At most. More phases use more of the number."),
    ("matrix", "Bits of SrcB one phase multiplies", 7, "bits", C + "MVMUL.md", r"at most 7 bits of `", "At most."),
    ("dst", "Size", 32768, "bytes", C + "Dst.md", r"1024 rows and 16 columns of 16-bit data", "1,024 rows of 16 values of 16 bits, or 512 rows of 16 values of 32 bits."),
    ("dst", "Block can't be read after the matrix unit writes it", 5, "cycles", C + "Dst.md", r"for the next five cycles, the aligned 8x16 block", "So work through at least six 8x16 blocks in turn to lose no cycles."),
    ("vector", "Lanes", 32, None, C + "VectorUnit.md", r"32 lanes of 32 bits", "32 bits each."),
    ("vector", "Multiply-add (SFPMAD): rate", 1, "instructions/cycle", C + "VectorUnit.md", r"`SFPMAD`\]\(SFPMAD\.md\) \| 1 \| 2 cycles", ""),
    ("vector", "Multiply-add (SFPMAD): latency", 2, "cycles", C + "VectorUnit.md", r"`SFPMAD`\]\(SFPMAD\.md\) \| 1 \| 2 cycles", ""),
    ("vector", "General registers", 8, None, C + "LReg.md", r"LReg\[7\]", "Of 17. The others hold constants or serve SFPLOADMACRO."),
    ("scalar", "Registers", 192, None, C + "ScalarUnit.md", r"\? 4 : 3\]\[64\]", "64 for each thread, 32 bits each."),
    ("scalar", "Add, compare or multiply", "3 or 4", "cycles", C + "ScalarUnit.md", r"`MULDMAREG`.*\|3 or 4\|", ""),
    ("mover", "Copy in L1, alone", 93.1, "bits/cycle", T + "Mover.md", r"93\.1 bits copied per cycle", T_MEASURED),
    ("mover", "Copy in L1, with others using L1", 32, "bits/cycle", T + "Mover.md", r"32 bits copied per cycle", T_MEASURED),
    ("mover", "Clear L1, alone", 128, "bits/cycle", T + "Mover.md", r"128 bits written per cycle", T_MEASURED),
    ("noc", "Router to router", 9, "cycles", NOC, r"Router to neighbouring router.*9 cycles", "For each hop."),
    ("noc", "Tile to its router, and back", 5, "cycles", NOC, r"NIU to directly connected router.*~5 cycles", "About, each way."),
    ("noc", "Data in the longest packet", 256, "flits", NOC, r"up to 256 data flits", "Plus one header flit, so long packets waste least."),
]
ONLY = {
    WH: [
        ("tensix", "In use on a product", "64, 72 or 80", None, WH_PAGE, r"either 64 or 72 or 80 will be available", "The rest are switched off at the factory."),
        ("tensix", "Clock", 1.0, "GHz", NOC, r"1 GHz → 1\.35 GHz", "The networks run on the same clock."),
        ("l1", "Size", 1464 * 1024, "bytes", T + "README.md", r"1464 KiB \(Wormhole\)", "1,464 KiB."),
        ("l1", "Banks", 16, None, T + "L1.md", r"16 banks of 91\.5 KiB", "91.5 KiB each, behind 16 access ports, some shared by several units. Two users of one bank in the same cycle: one waits."),
        ("l1", "One bank", 16, "bytes/cycle", T + "L1.md", r"one 128-bit read or one 128-bit write per cycle", "A read or a write."),
        ("l1", "Access ports", 16, None, T + "L1.md", r"16 access ports", "Some are shared by several units."),
        ("riscv", "Instruction set", "RV32IM", None, T + "README.md", r"RV32IM on Wormhole", ""),
        ("riscv", "Data memory of B and NC", 4096, "bytes", RV, r"4 KiB \(B, NC\) or 2 KiB \(T0, T1, T2\)", "Each."),
        ("riscv", "Data memory of T0, T1 and T2", 2048, "bytes", RV, r"4 KiB \(B, NC\) or 2 KiB \(T0, T1, T2\)", "Each. The call stack belongs here, not in L1."),
        ("riscv", "Instruction memory of NC", 16384, "bytes", T + "BabyRISCV/InstructionRAM.md", r"16 KiB core-local instruction RAM", ""),
        ("riscv", "Wrongly guessed branch", 2, "cycles", RV, r"mispredicted branch causes a two cycle pipeline bubble", ""),
        ("riscv", "Multiply", 2, "cycles", RV, r"occupy the Integer Unit for two cycles", "The next instruction waits."),
        ("riscv", "Stores to L1", 0.2, "stores/cycle", RV, r"at most one store every five cycles", "At most."),
        ("packer", "L1 write by one packer", 16, "bytes/cycle", T + "L1.md", r"four \[packers\].*one 128-bit write per cycle", "In theory; four of them."),
        ("sync", "Mutexes", 7, None, C + "SyncUnit.md", r"number of mutexes from seven to four", ""),
        ("matrix", "MVMUL at 1 GHz, one phase", 4.096, "TFLOP/s", C + "MatrixUnit.md", r"`BroadcastSrcBRow==false`\|4\.096 TFLOP/s", "The most one unit can do."),
        ("matrix", "Element-wise multiply at 1 GHz, one phase", 0.256, "TFLOP/s", C + "MatrixUnit.md", r"`ELWMUL`\|0\.256 TFLOP/s", "A sixteenth of MVMUL."),
        ("vector", "SFPMAD at 1 GHz", 0.064, "TFLOP/s", C + "SFPMAD.md", r"64 FP32 operations total\. Running at Wormhole's standard 1 GHz", "At FP32: 64 operations an instruction."),
        ("noc", "One link", 32, "bytes/cycle", NOC, r"256 bits \(32 bytes\) on Wormhole", "Each way, each axis: 32 GB/s at 1 GHz."),
        ("noc", "Address width", 36, "bits", NOC, r"36 bits → 64 bits", ""),
        ("dram", "Memory", 12 * 2**30, "bytes", WH_PAGE, r"exposing 12 GiB of GDDR6", "12 GiB, in 12 channels."),
        ("dram", "One channel", 24, "GB/s", "WormholeB0/DRAMTile/README.md", r"theoretically capable of reading at 24 GB/s", "In theory, reads and writes together, at 12 GT/s."),
        ("dram", "All channels", 288, "GB/s", "WormholeB0/DRAMTile/README.md", r"this is 288 GB/s in aggregate", "In theory, for one chip."),
        ("dram", "Read by 12 tiles, places chosen with care", 265.5, "GB/s", "WormholeB0/DRAMTile/README.md", r"\|12, carefully chosen\|DRAM to L1 \(read\)\|Static \(‡\)\|NoC #0\|265\.5", T_MEASURED),
        ("dram", "Read by 12 tiles anywhere, NoC 0", 189.8, "GB/s", "WormholeB0/DRAMTile/README.md", r"\|12, randomly chosen\|DRAM to L1 \(read\)\|Static \(‡\)\|NoC #0\|189\.8", T_MEASURED),
        ("dram", "Read by 12 tiles anywhere, NoC 1", 82.1, "GB/s", "WormholeB0/DRAMTile/README.md", r"\|12, randomly chosen\|DRAM to L1 \(read\)\|Static \(‡\)\|NoC #1\|82\.1", T_MEASURED + " The same reads over the other network ran at less than half the speed."),
        ("ethernet", "One link", 100, "Gb/s", WH_PAGE, r"bidirectional 100 GbE", "Each way."),
        ("ethernet", "Its own memory", 256 * 1024, "bytes", "WormholeB0/EthernetTile/README.md", r"256 KiB of RAM called L1", ""),
        ("ethernet", "RISC-V cores", 1, None, "WormholeB0/EthernetTile/README.md", r"1x \"Baby\" RISCV", ""),
        ("pcie", "Link", "PCI Express 4.0 x16", None, WH_PAGE, r"PCI Express 4\.0 x16", ""),
        ("pcie", "Most it can carry", 32, "GB/s", "WormholeB0/PCIExpressTile/README.md", r"theoretical maximum bandwidth of 32 GB/s in each direction", "In theory, each way."),
        ("pcie", "DMA to the card", 24.04, "GB/s", "WormholeB0/PCIExpressTile/README.md", r"\|DMA to device\|WC or UC\|Posted writes\|24\.04 GB/s", "Tenstorrent measured this on one desktop (Ryzen 9 9950X); nobody measured it here."),
    ],
    BH: [
        ("tensix", "In use on p100, p150 and p300", 120, None, BH_PAGE, r"p100, p150 and p300 boards leaves 120 enabled", "Two columns of ten are off; which two differs from chip to chip."),
        ("tensix", "Clock", 1.35, "GHz", NOC, r"1 GHz → 1\.35 GHz", "The networks run on the same clock."),
        ("l1", "Size", 1536 * 1024, "bytes", T + "README.md", r"1536 KiB \(Blackhole\)", "1,536 KiB."),
        ("riscv", "Instruction set", "RV32IM with Zicsr, Zaamo, Zba, Zbb and parts of Zicntr, F and Zfh; T2 also part of V", None, RV, r"plus all of \"Zicsr\" / \"Zaamo\" / \"Zba\" / \"Zbb\"", ""),
        ("riscv", "Data memory of B and NC", 8192, "bytes", RV, r"8 KiB \(B, NC\) or 4 KiB \(T0, T1, T2\)", "Each."),
        ("riscv", "Data memory of T0, T1 and T2", 4096, "bytes", RV, r"8 KiB \(B, NC\) or 4 KiB \(T0, T1, T2\)", "Each. The call stack belongs here, not in L1."),
        ("riscv", "Instruction memory of NC", 16384, "bytes", T + "BabyRISCV/InstructionRAM.md", r"16 KiB core-local instruction RAM", "This page says it is for both chips. The page on the cores says otherwise."),
        ("riscv", "Instruction memory of NC, by the page on the cores", "none", None, RV, r"Instructions can only be fetched and executed from L1", "That page says instructions come only from L1. The two disagree and nothing here settles it."),
        ("riscv", "Data cache", 64, "bytes", RV, r"L0 data cache.*64 bytes|64[- ]byte.*L0 data cache|four .*16.byte", "Four lines of 16 bytes for each core. A hit takes 2 cycles."),
        ("riscv", "Wrongly guessed branch", 4, "cycles", RV, r"mispredicted branch causes a four cycle pipeline bubble", "Twice Wormhole's."),
        ("riscv", "Atomic operation on L1", 12, "cycles", RV, r"with atomic instruction \| ≥ 12", "At least."),
        ("coprocessor", "Instructions a core can queue", 32, "instructions", T + "BabyRISCV/PushTensixInstruction.md", r"first FIFO has a capacity of 32 instructions", "Four .ttinsn at a time; it takes no more above 28."),
        ("packer", "Reads of Dst", 4, None, C + "Packers/README.md", r"single packer with four `Dst` read interfaces", "One packer in place of Wormhole's four."),
        ("sync", "Mutexes", 4, None, C + "SyncUnit.md", r"number of mutexes from seven to four", ""),
        ("noc", "One link", 64, "bytes/cycle", NOC, r"512 bits \(64 bytes\) on Blackhole", "Each way, each axis: 86.4 GB/s at 1.35 GHz."),
        ("noc", "Address width", 64, "bits", NOC, r"36 bits → 64 bits", ""),
        ("dram", "Memory", 32 * 2**30, "bytes", BH_PAGE, r"exposing 32 GiB of GDDR6", "32 GiB; 28 on a p100. The top 16 MiB of each 4 GiB can't be reached over the network."),
        ("ethernet", "One link", 400, "Gb/s", BH_PAGE, r"bidirectional 400 GbE", "Each way. 8 are connected on a p150, none on a p100."),
        ("ethernet", "Its own memory", 512 * 1024, "bytes", "BlackholeA0/EthernetTile/README.md", r"512 KiB of RAM called L1", "The top 64 KiB belong to the firmware."),
        ("ethernet", "RISC-V cores", 2, None, "BlackholeA0/EthernetTile/README.md", r"2x \"Baby\" RISCV", ""),
        ("pcie", "Link", "PCI Express 5.0 x16", None, BH_PAGE, r"PCI Express 5\.0 x16", "One of the two tiles is in use."),
        ("l2cpu", "Processors in a tile", 4, None, BH_PAGE, r"coherent cluster of four SiFive x280", "16 on the chip."),
        ("l2cpu", "First-level data cache", 32768, "bytes", "BlackholeA0/L2CPUTile/Caches.md", r"32 KiB 4-way", "For each processor. One miss at a time, so scattered reads are slow."),
        ("l2cpu", "Second-level cache", 131072, "bytes", "BlackholeA0/L2CPUTile/Caches.md", r"128 KiB 8-way", "For each processor."),
        ("l2cpu", "Third-level cache", 2 * 2**20, "bytes", "BlackholeA0/L2CPUTile/Caches.md", r"total capacity of 2 MiB", "For each tile. It starts as 128 KiB of cache; software turns the rest on."),
    ],
}
# Not from a page: worked out, from another repository, or not known. unit, name, value, unit of the value, kind, source, note
OTHER = {
    WH: [
        ("dram", "Which tiles are best placed for each channel", "the one beside it", None, "documented", DRAM_REPORT, "One reader for each channel, in the row of its DRAM tile and next to it, so that no two answers share a link. Two readers in one row use different virtual channels. Where that row is switched off, the reader moves to a free row."),
        ("vector", "Time of a whole function such as exp or sqrt", None, "cycles", "unknown", C + "VectorUnit.md", "The documents give single instructions. A whole function has to be measured on a card. tt-metal's repository keeps no table of them."),
        ("noc", "Read of 64 bytes from another tile", 293, "cycles", "documented", NOC_TIMES, "From Tenstorrent's own measurements, in tt-metal. One read over NoC 1, there and back; 205 when the tiles share a row or a column."),
        ("noc", "Write of 64 bytes to another tile", 293, "cycles", "documented", NOC_TIMES, "From Tenstorrent's own measurements, in tt-metal. One write over NoC 0, until it is confirmed; 210 when the tiles share a row or a column."),
        ("noc", "Slow case: stream of 64-byte writes", 2.8, "bytes/cycle", "modelled", NOC_TIMES, "Worked out from Tenstorrent's measurement: 256 writes over NoC 0 take 5907 cycles. Writes of 1 KB reach 29 and writes of 8 KB 31."),
        ("dram", "One tile reads one channel, 4 KB at a time", 22.2, "bytes/cycle", "modelled", NOC_TIMES, "Worked out from Tenstorrent's measurement: 256 reads over NoC 0 take 47337 cycles. Reads of 256 bytes, a slow case, reach 11."),
        ("ethernet", "One link, each way", 12.5, "GB/s", "documented", LINK_REPORT, "The line rate."),
        ("ethernet", "Part of the line rate that data can use", 96, "%", "documented", LINK_REPORT, "From Tenstorrent's own measurements, in tt-metal. The rest is packet headers."),
        ("ethernet", "One more chip on the way", 711, "ns", "documented", LINK_REPORT, "From Tenstorrent's own measurements, in tt-metal. Routing in one dimension; 874 in two."),
        ("ethernet", "Slow case: small collectives", "fixed cost first", None, "documented", LINK_REPORT, "From Tenstorrent's own measurements, in tt-metal. Starting costs microseconds whatever the size: 1.2 to launch and 0.8 to connect, then two barriers that grow by 0.95 for each chip on the way."),
        ("dram", "Read by the best-placed tiles at 14 Gbit/s", 310, "GB/s", "documented", DRAM_REPORT, "From Tenstorrent's own measurements, in tt-metal. Of 336. The chip in this file runs at 12 Gbit/s."),
        ("dram", "Slow case: readers in the outer rows or columns", "crowded links", None, "documented", DRAM_REPORT, "Twelve readers side by side make the answers of several channels share links, and the memory can't be used in full."),
    ],
    BH: [
        ("dram", "All channels, p150", 512, "GB/s", "documented", REPORT, "From Tenstorrent's tt-perf-report, not the chip's documentation."),
        ("dram", "All channels, p100", 448, "GB/s", "documented", REPORT, "From Tenstorrent's tt-perf-report, not the chip's documentation."),
        ("dram", "Part of that a program can reach", None, "GB/s", "unknown", LINK_REPORT, "No figure for the whole chip. The report says that one bank measured alone gives 64 GB/s, all that its share of 512 allows."),
        ("l1", "Banks and ports", None, None, "unknown", COUNTERS, "The counters see six groups of eight ports on L1, against two groups on Wormhole. Neither this page nor the documentation on L1 gives banks or bytes a cycle."),
        ("matrix", "MVMUL at 1.35 GHz, one phase", 5.53, "TFLOP/s", "modelled", C + "MatrixUnit.md", "Worked out: 8 x 16 x 16 multiply-adds, one MVMUL a cycle, 1.35 GHz. The page's own figures are for Wormhole only."),
        ("vector", "SFPMAD at 1.35 GHz", 0.0864, "TFLOP/s", "modelled", C + "VectorUnit.md", "Worked out: 64 operations, one instruction a cycle, 1.35 GHz."),
        ("vector", "Time of a whole function such as exp or sqrt", None, "cycles", "unknown", C + "VectorUnit.md", "The documents give single instructions. A whole function has to be measured on a card. tt-metal's repository keeps no table of them."),
        ("pcie", "Speed to and from the host", 26.2, "GB/s", "documented", HOST_REPORT, "From Tenstorrent's own measurements, in tt-metal. To the card in pieces of 4 MB, read off a chart for the p150. From the card about 15.8 at best, in pieces of 1 MB."),
        ("noc", "Read of 64 bytes from another tile", 373, "cycles", "documented", NOC_TIMES, "From Tenstorrent's own measurements, in tt-metal. One read over NoC 1, there and back; 226 when the tiles share a row or a column."),
        ("noc", "Write of 64 bytes to another tile", 358, "cycles", "documented", NOC_TIMES, "From Tenstorrent's own measurements, in tt-metal. One write over NoC 0, until it is confirmed; 208 when the tiles share a row or a column."),
        ("noc", "Slow case: stream of 64-byte writes", 2.6, "bytes/cycle", "modelled", NOC_TIMES, "Worked out from Tenstorrent's measurement: 256 writes over NoC 0 take 6228 cycles. Writes of 1 KB reach 42 and writes of 8 KB 61."),
        ("dram", "One tile reads one group, 4 KB at a time", 40.3, "bytes/cycle", "modelled", NOC_TIMES, "Worked out from Tenstorrent's measurement: 256 reads over NoC 0 take 26034 cycles. Reads of 256 bytes, a slow case, reach 11."),
        ("ethernet", "One link, each way", 50, "GB/s", "documented", LINK_REPORT, "The line rate. Links in a Galaxy run at half of it, says the report."),
        ("ethernet", "Part of the line rate that data can use", 96, "%", "documented", LINK_REPORT, "From Tenstorrent's own measurements, in tt-metal. The rest is packet headers."),
        ("ethernet", "One more chip on the way", 515, "ns", "documented", LINK_REPORT, "From Tenstorrent's own measurements, in tt-metal. Routing in one dimension; 619 in two."),
        ("ethernet", "Slow case: small collectives", "fixed cost first", None, "documented", LINK_REPORT, "From Tenstorrent's own measurements, in tt-metal. Starting costs microseconds whatever the size: 1.4 to launch and 0.7 to connect, then two barriers that grow by 0.64 for each chip on the way."),
        ("dram", "One group, measured", 64, "GB/s", "documented", LINK_REPORT, "From Tenstorrent's own measurements, in tt-metal. As much as its share of 512 GB/s allows."),
        ("pcie", "Slow case: 4 KB at a time from the card", 0.3, "GB/s", "documented", HOST_REPORT, "From Tenstorrent's own measurements, in tt-metal. Read off a chart for the p150. To the card about 4.9."),
    ],
}
FLOPS = {"Matrix multiply (MVMUL)": (4.096, 2.048, 1.366, 1.024), "Column average or sum (GAPOOL)": (2.048, 1.024, 0.683, 0.512), "Element-wise multiply (ELWMUL)": (0.256, 0.128, 0.085, 0.064)}


IC, CPU, DRAM_T = T + "BabyRISCV/InstructionCache.md", "BlackholeA0/L2CPUTile/Caches.md", "WormholeB0/DRAMTile/README.md"
SIZES = r"\|2 KiB\|2 KiB\|512 bytes\|2 KiB\|512 bytes\|"


def D(value, unit, page, words, note=""):
    """A documented value: its page and the words that carry it there."""
    return {"value": value, "unit": unit, "kind": "documented", "source": page, "words": words, "note": note}


def W(value, unit, page, note):
    """Worked out from what a page says."""
    return {"value": value, "unit": unit, "kind": "modelled", "source": page, "note": note}


def U(page, note):
    return {"value": None, "unit": None, "kind": "unknown", "source": page, "note": note}


def memory(chip) -> list[dict]:
    """Every level from registers to DRAM, nearest DRAM first. `next` is where a level is filled from; a scratchpad or buffer is filled by the program."""
    wh = chip == WH
    big, small = (4096, 2048) if wh else (8192, 4096)
    ram = r"4 KiB \(B, NC\) or 2 KiB \(T0, T1, T2\)" if wh else r"8 KiB \(B, NC\) or 4 KiB \(T0, T1, T2\)"
    l1_load = D(8, "cycles", RV, rf"L1 scratchpad RAM \({'1464' if wh else '1536'} KiB\).*≥ 8", "A load by a RISC-V core, at least.")
    own_load = D(2, "cycles", RV, r"(Core-local data RAM.*<td>2</td>|L0 data cache hit \| 2)")
    out = [
        {"id": "dram", "name": "GDDR6 memory", "kind": "main", "next": None, "count": 1, "shared_by": "every tile, over the networks",
         "about": "The card's main memory. Programs copy from it to L1 and back; nothing caches it for a Tensix.",
         "size": D(12 * 2**30, "bytes", WH_PAGE, r"exposing 12 GiB of GDDR6") if wh else D(32 * 2**30, "bytes", BH_PAGE, r"exposing 32 GiB of GDDR6", "28 GiB on a p100."),
         "banks": D(12, "channels", DRAM_T, r"collectively exposing 12x 1 GiB channels", "1 GiB each, two behind each group of three tiles.") if wh
         else D(8, "groups", "BlackholeA0/NoC/MemoryMap.md", r"DRAM tiles: group index rather than tile index, i\.e\. a value between `0` and `7`", "4 GiB each, seen through three tiles. A p100 has 7."),
         "latency": {"value": 397 if wh else 481, "unit": "cycles", "kind": "documented", "source": NOC_TIMES, "note": "From Tenstorrent's own measurements, in tt-metal. One 64-byte read by a tile, there and back over NoC 1, so the network is in it. 500 over NoC 0." if wh
                     else "From Tenstorrent's own measurements, in tt-metal. One 64-byte read by a tile, there and back, so the network is in it. The same over both NoCs."},
         "bandwidth": D(288, "GB/s", DRAM_T, r"this is 288 GB/s in aggregate", "In theory, reads and writes together.") if wh
         else {"value": 512, "unit": "GB/s", "kind": "documented", "source": REPORT, "note": "A p150, from Tenstorrent's tt-perf-report. A p100 has 448."}},
        {"id": "l1", "name": "L1 memory", "kind": "scratchpad", "next": "dram", "count": 1, "shared_by": "everything in one Tensix tile, and other tiles over the networks",
         "about": "Plain memory, not a cache, despite its name. The program decides what is in it: circular buffers, tensors and kernel code."
                  + ("" if wh else " A block that searches it for tags can help software build a cache in it."),
         "size": D(1464 * 1024, "bytes", T + "README.md", r"1464 KiB \(Wormhole\)") if wh else D(1536 * 1024, "bytes", T + "README.md", r"1536 KiB \(Blackhole\)"),
         "banks": D(16, None, T + "L1.md", r"16 banks of 91\.5 KiB", "91.5 KiB each, behind 16 access ports, some shared by several units. Two users of one bank in the same cycle: one waits.") if wh
         else U(T + "L1.md", "The page describes Wormhole's banks and ports and gives no number for Blackhole. tt-metal's page on the counters names six groups of eight ports and no width."),
         "line": D(16, "bytes", T + "L1.md", r"one 128-bit read or one 128-bit write per cycle", "The width of one access, not a cache line. A smaller write takes five cycles.") if wh
         else U(T + "L1.md", "The page gives the width of Wormhole's banks only. tt-metal's page on the counters names six groups of eight ports and no width."),
         "latency": l1_load,
         "bandwidth": W(256, "bytes/cycle", T + "L1.md", "16 banks of 16 bytes each. A unit reaches only its own ports: one unpacker 64, both 80, a packer 16, each network 32 in and 32 out.") if wh
         else U(T + "README.md", "The page says Blackhole has more than Wormhole, without a number. tt-metal's page on the counters names six groups of eight ports and no width.")},
        {"id": "iram", "name": "Instruction memory of NC", "kind": "scratchpad", "next": "l1", "count": 1, "shared_by": "one RISC-V core, NC",
         "about": "Plain memory for code. The mover fills it when the program asks.",
         "size": D(16384, "bytes", T + "BabyRISCV/InstructionRAM.md", r"16 KiB core-local instruction RAM", "" if wh else "That page covers both chips. The page on the cores says Blackhole fetches instructions only from L1.")},
    ]
    for id_, who, n, size in (("icache_big", "B, T0 and T2", 3, 2048), ("icache_small", "T1 and NC", 2, 512)):
        out.append({"id": id_, "name": f"Instruction cache of {who}", "kind": "cache", "next": "l1", "count": n, "shared_by": "one RISC-V core",
                    "holds": "instructions",
                    "about": "A real cache, for code only. A program has to clear it after writing new code to L1. It can fetch the lines that follow once software turns that on.",
                    "coherent": D(False, None, IC, r"If writing new instructions to L1 and then writing to `RISCV_IC_INVALIDATE_InvalidateAll` to flush", "Software clears it."),
                    "size": D(size, "bytes", IC, SIZES), "line": D(16, "bytes", IC, r"requests the 16-byte cache lines after the current one"),
                    "ways": U(IC, "The page doesn't say how lines are placed. tt-metal's kernel library documents and its reports don't say either."), "replacement": U(IC, "The page doesn't say. tt-metal's kernel library documents and its reports don't say either.")})
    if not wh:
        out.append({"id": "dcache", "name": "Data cache of each RISC-V core", "kind": "cache", "next": "l1", "count": 5, "shared_by": "one RISC-V core",
                    "about": "A real cache, for loads from L1. It doesn't notice when another unit writes to L1, so a program must clear it with a fence. About 1 request in 125 clears it anyway.",
                    "size": D(64, "bytes", RV, r"a mere 64 bytes: 4 lines of 16 bytes each"), "line": D(16, "bytes", RV, r"4 lines of 16 bytes each"),
                    "ways": U(RV, "The page doesn't say how lines are placed. tt-metal's kernel library documents and its reports don't say either."), "replacement": U(RV, "The page doesn't say. tt-metal's kernel library documents and its reports don't say either."),
                    "coherent": D(False, None, RV, r"The entire L0 data cache will be flushed by any `fence`", "A fence clears it."),
                    "write": D("through", None, RV, r"the L0 data cache is never dirty", "A store drops the line from the cache."), "latency": own_load})
    for id_, who, n, size in (("local_big", "B and NC", 2, big), ("local_small", "T0, T1 and T2", 3, small)):
        out.append({"id": id_, "name": f"Local memory of {who}", "kind": "scratchpad", "next": "l1", "count": n, "shared_by": "one RISC-V core",
                    "about": "Plain memory for the call stack and variables." + (" Wormhole's cores have no data cache, so every load from L1 goes to L1." if wh else ""),
                    "size": D(size, "bytes", RV, ram), "latency": own_load})
    src = D(2, None, C + "SrcASrcB.md", r"2 banks of 64 rows of 16 columns of 19-bit data", "One fills while the matrix unit uses the other.")
    out += [
        {"id": x, "name": f"Src{x[-1].upper()}", "kind": "scratchpad", "next": "l1", "count": 1, "shared_by": "the matrix unit and an unpacker",
         "about": f"Staging registers. Unpacker {n} fills it from L1 and converts the format.",
         "size": W(4864, "bytes", C + "SrcASrcB.md", "2 banks of 64 rows of 16 values of 19 bits."), "banks": src,
         "line": W(38, "bytes", C + "SrcASrcB.md", "One row: 16 values of 19 bits.")} for n, x in enumerate(("srca", "srcb"))]
    out += [
        {"id": "dst", "name": "Dst", "kind": "scratchpad", "next": "l1", "count": 1, "shared_by": "the matrix unit, vector unit, packers and unpacker 0",
         "about": "Results wait here for a packer to take them to L1.",
         "size": W(32768, "bytes", C + "Dst.md", "1,024 rows of 16 values of 16 bits, or 512 rows of 32 bits."),
         "line": W(32, "bytes", C + "Dst.md", "One row: 16 values of 16 bits."),
         "latency": D(5, "cycles", C + "Dst.md", r"for the next five cycles, the aligned 8x16 block", "How long a block can't be read after the matrix unit writes it.")},
        {"id": "lreg", "name": "Vector registers", "kind": "scratchpad", "next": "dst", "count": 1, "shared_by": "the vector unit alone",
         "about": "Eight registers for programs, filled from Dst. Nine more hold constants or serve SFPLOADMACRO.",
         "size": W(1024, "bytes", C + "LReg.md", "8 registers of 32 lanes of 32 bits."),
         "line": W(128, "bytes", C + "VectorUnit.md", "One register: 32 lanes of 32 bits.")},
        {"id": "gpr", "name": "Scalar registers", "kind": "scratchpad", "next": "l1", "count": 1, "shared_by": "the three coprocessor threads",
         "about": "64 registers of 32 bits for each thread, used for addresses and settings.",
         "size": W(768, "bytes", C + "ScalarUnit.md", "3 threads of 64 registers of 32 bits."), "latency": D(4, "cycles", RV, r"Tensix GPRs.*≥ 4", "A load by a RISC-V core, at least.")},
        {"id": "eth_l1", "name": "L1 of an Ethernet tile", "kind": "scratchpad", "next": "dram", "count": 1, "shared_by": "one Ethernet tile, and other tiles over the networks",
         "about": "Plain memory. Tenstorrent's firmware uses part of it.",
         "size": D(256 * 1024, "bytes", "WormholeB0/EthernetTile/L1.md", r"256 KiB of scratchpad RAM") if wh else D(512 * 1024, "bytes", "BlackholeA0/EthernetTile/README.md", r"512 KiB of RAM called L1"),
         "banks": D(16, None, "WormholeB0/EthernetTile/L1.md", r"16 banks of 16 KiB") if wh else U("BlackholeA0/EthernetTile/L1.md", "The page describes Wormhole's. tt-metal's kernel library documents and its reports don't say either.")},
    ]
    if not wh:
        line = D(64, "bytes", CPU, r"with 64-byte lines")
        one = {"count": 4, "shared_by": "one x280 processor", "line": line}
        out += [
            {"id": "cpu_l3", "name": "Third-level cache of an L2CPU tile", "kind": "cache", "next": "dram", "count": 1, "shared_by": "four x280 processors",
             "about": "A real cache. It starts with one way; software turns the rest on, and until then they are plain memory.",
             "size": D(2 * 2**20, "bytes", CPU, r"total capacity of 2 MiB", "128 KiB until software turns on more ways."), "line": line, "ways": D(16, None, CPU, r"16x 128 KiB pieces", "1 after a reset."),
             "sets": W(2048, None, CPU, "128 KiB a way, 64 bytes a line."), "inclusive": D(True, None, CPU, r"coherent with, and inclusive of, the L2 and L1D caches")},
            {"id": "cpu_l2", "name": "Second-level cache of an x280", "kind": "cache", "next": "cpu_l3", **one, "about": "A real cache, with a prefetcher.",
             "size": D(131072, "bytes", CPU, r"128 KiB 8-way cache"), "ways": D(8, None, CPU, r"128 KiB 8-way cache"), "sets": W(256, None, CPU, "128 KiB, 8 ways, 64-byte lines."),
             "write": D("back", None, CPU, r"Evicting modified data from L2 will write it back to L3")},
            {"id": "cpu_l1d", "name": "First-level data cache of an x280", "kind": "cache", "next": "cpu_l2", **one, "about": "A real cache. It handles one miss at a time, so scattered reads are slow.",
             "size": D(32768, "bytes", CPU, r"32 KiB 4-way"), "ways": D(4, None, CPU, r"32 KiB 4-way"), "sets": W(128, None, CPU, "32 KiB, 4 ways, 64-byte lines."),
             "write": D("back", None, CPU, r"Evicting modified data from L1D will write it back to L2"), "misses_in_flight": D(1, None, CPU, r"only one outstanding cache line fill at a time")},
            {"id": "cpu_l1i", "name": "First-level instruction cache of an x280", "kind": "cache", "next": "cpu_l2", **one, "holds": "instructions", "about": "A real cache, for code. It doesn't notice changes in the other levels.",
             "coherent": D(False, None, CPU, r"L1 instruction cache is not coherent with any higher level caches"),
             "size": D(32768, "bytes", CPU, r"32 KiB 2-way"), "ways": D(2, None, CPU, r"32 KiB 2-way"), "sets": W(256, None, CPU, "32 KiB, 2 ways, 64-byte lines.")},
        ]
        for id_, name, to, size, ways, words, start in (("cpu_tlb2", "Second-level TLB", None, 1024, 1, r"1024 entry direct-mapped L2 TLB", {}), ("cpu_dtlb", "Data TLB", "cpu_tlb2", 64, "full", r"64 entry fully-associative L1D TLB", {"for": "cpu_l1d"}),
                                                        ("cpu_itlb", "Instruction TLB", "cpu_tlb2", 64, "full", r"64 entry fully-associative L1I TLB", {"for": "cpu_l1i", "holds": "instructions"})):
            out.append({"id": id_, "name": f"{name} of an x280", "kind": "tlb", "next": to, "count": 4, "shared_by": "one x280 processor", **start, "about": "Remembers address translations, when the program uses virtual memory.",
                        "size": D(size, "pages", CPU, words, "One address translation each."), "line": W(4096, "bytes", "BlackholeA0/L2CPUTile/MemoryMap.md", "The smallest page. Pages of 2 MiB, 1 GiB and 512 GiB exist too, and the documents don't say whether an entry can hold one whole."), "ways": D(ways, None, CPU, words),
                        "coherent": D(False, None, CPU, r"The MMU TLB caches are not coherent")})
    return out


USERS = {"l1": (5, "RISC-V cores"), "gpr": (3, "coprocessor threads"), "cpu_l3": (4, "processors")}     # the rest serve one


def on_chip(m, chip) -> dict:
    """One level in the shared format of cache/FORMAT.md: how many the chip has and how many share one, each with where that comes from."""
    n = 3 if chip == WH else 4
    tiles = {u[0]: u[n] for u in UNITS}
    tile, name = ("ethernet", "Ethernet") if m["id"] == "eth_l1" else ("l2cpu", "L2CPU") if m["id"].startswith("cpu_") else ("tensix", "Tensix")
    page = m["size"]["source"]
    if m["id"] == "dram":
        count, users = {"value": 1, "unit": "", "kind": "documented", "source": page, "note": "One memory to a program. Its banks are listed below."}, (tiles["tensix"], "Tensix tiles")
    else:
        count = W(m["count"] * tiles[tile], "", WH_PAGE if chip == WH else BH_PAGE, f"{m['count']} in each of {tiles[tile]} {name} tiles.")
        users = USERS.get(m["id"], (1, ""))
    shared = {"value": users[0], "unit": users[1], "kind": "documented", "source": page, "note": m["shared_by"][0].upper() + m["shared_by"][1:] + "."}
    return m | {"count": count, "shared_by": shared}


def stages(chip) -> list[dict]:
    import pipeline_facts                       # it uses this file's helpers
    return pipeline_facts.stages(chip)


def work(chip) -> list[dict]:
    import pipeline_facts
    return pipeline_facts.work(chip)


def clean(row) -> dict:
    """A row as the chip file has it: links for pages, and no search words."""
    return {k: {n: x for n, x in v.items() if n != "words" and x is not None or n == "value"} | {"source": link(v["source"])} if isinstance(v, dict) else v for k, v in row.items()}


def values(level):
    return [(k, v) for k, v in level.items() if isinstance(v, dict)]


def link(page):
    return page if page.startswith("http") else f"https://github.com/tenstorrent/tt-isa-documentation/blob/{commit()}/{page}"


def commit():
    import ttcore
    return ttcore.DOCS["commit"]


def build(chip) -> dict:
    import pipeline_facts
    n = 3 if chip == WH else 4
    units = [{"id": u[0], "name": u[1], "parent": u[2], "count": u[n], "about": u[5]} for u in UNITS if u[n] is not None]
    facts = [{"unit": u, "name": name, "value": value, "unit_of": of, "kind": "documented", "source": link(page), "note": note}
             for u, name, value, of, page, _, note in BOTH + ONLY[chip]]
    facts += [{"unit": u, "name": name, "value": value, "unit_of": of, "kind": kind, "source": link(page), "note": note} for u, name, value, of, kind, page, note in OTHER[chip]]
    order = [u["id"] for u in units]
    facts.sort(key=lambda f: order.index(f["unit"]))
    source = link(C + "MatrixUnit.md")
    if chip == WH:
        curves = [{"unit": "matrix", "name": f"{what}: speed against fidelity", "x": "fidelity phases", "y": "TFLOP/s for one unit at 1 GHz",
                   "points": [[i + 1, v] for i, v in enumerate(row)], "kind": "documented", "source": source} for what, row in FLOPS.items()]
    else:
        curves = [{"unit": "matrix", "name": "Matrix multiply (MVMUL): speed against fidelity", "x": "fidelity phases", "y": "TFLOP/s for one unit at 1.35 GHz",
                   "points": [[p, round(4096 * 1.35e9 / p / 1e12, 3)] for p in (1, 2, 3, 4)], "kind": "modelled", "source": source,
                   "note": "Worked out from one MVMUL a cycle; the page's own figures are for Wormhole only."}]
    return {"id": chip, "name": NAMES[chip], "maker": "Tenstorrent", "kind": "accelerator", "page": "/tt/", "die": f"die-{chip}", "units": units, "facts": facts, "curves": curves,
            "memory": [clean(on_chip(m, chip)) for m in memory(chip)], "cores": pipeline_facts.CORES,
            "pipeline": [clean(x) for x in stages(chip)], "work": [clean(x) for x in work(chip)]}


def path(chip) -> Path:
    return ROOT / "chips" / f"{chip}.json"


def check(docs) -> list[str]:
    """What doesn't hold: a page that isn't there, or no longer says the figure."""
    bad = []
    rows = BOTH + ONLY[WH] + ONLY[BH]
    rows += [("matrix", what, v, "", C + "MatrixUnit.md", r"\|" + r"\|".join(re.escape(f"{x:.3f} TFLOP/s") for x in v), "") for what, v in FLOPS.items()]
    for u, name, _, _, page, words, _ in rows:
        file = Path(docs, page)
        if not file.is_file():
            bad.append(f"{u}, {name}: no page {page}")
        elif not re.search(words, file.read_text(encoding="utf-8")):
            bad.append(f"{u}, {name}: {page} doesn't say it")
    for chip in NAMES:
        for level in memory(chip) + stages(chip) + work(chip):
            for key, v in values(level):
                file = Path(docs, v["source"])
                if not v["source"].startswith("http") and not file.is_file():
                    bad.append(f"{chip} {level['id']}, {key}: no page {v['source']}")
                elif "words" in v and not re.search(v["words"], file.read_text(encoding="utf-8")):
                    bad.append(f"{chip} {level['id']}, {key}: {v['source']} doesn't say it")
    return bad + [f"{u}, {name}: no page {page}" for rows in OTHER.values() for u, name, _, _, _, page, _ in rows if not page.startswith("http") and not Path(docs, page).is_file()]


def main(argv) -> int:
    if "--check" in argv:
        import ttcore
        docs = ttcore.docs()
        bad = check(docs)
        levels = sum(bool(v.get("words")) for chip in NAMES for level in memory(chip) for _, v in values(level))
        steps = sum(bool(v.get("words")) for chip in NAMES for x in stages(chip) + work(chip) for _, v in values(x))
        print("\n".join(bad) or f"All {len(BOTH) + len(ONLY[WH]) + len(ONLY[BH])} documented facts, {levels} values of the memory levels and {steps} of the pipeline are on the pages they cite.")
        return 1 if bad else 0
    for chip in NAMES:
        path(chip).parent.mkdir(exist_ok=True)
        path(chip).write_text(json.dumps(build(chip), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(path(chip).relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
