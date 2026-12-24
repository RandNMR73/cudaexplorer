# Chip forensics

One die is sold as several products with some of its units switched off. This says which die a chip is, how many units the whole design has, which
are off in this one, and which products it could be.

    python3 explorer.py forensics                # this computer
    python3 explorer.py forensics --time         # also measure it (macOS, about a minute)
    python3 explorer.py forensics --save FILE    # a reading to open on another computer
    python3 explorer.py forensics FILE           # that reading, or nvidia_probe.py's output; --json for data
    python3 explorer.py forensics dies GB202     # a die and what is cut from it; without a name, all of them
    python3 explorer.py forensics FILE.yaml      # a Tenstorrent card: the file tt-umd's `topology -f FILE.yaml` writes
    python3 forensics/nvidia_probe.py > FILE     # on Linux with an NVIDIA GPU: one file, copy it alone

The page is at `/forensics/` when `python3 explorer.py` runs, and behind "Which chip is this?" on the CPU page. Its floor grid is a diagram of counts and groups, not of the silicon. A hollow red
square is off and the hardware said which; a dashed one is off, but only the number is known, so it is drawn last.

## What each statement rests on

| Word | Means |
| --- | --- |
| Read | the hardware or its driver said so |
| Measured | found by timing |
| Documented | a source says so; it is linked |
| Inferred | worked out from the others |

Certainty is high when the chip's own number names the die and the driver's design count is the same as the catalogue's. Any disagreement between
sources lowers it, and is printed. If several products have the same counts, all are listed.

Certainty is about the die and what is switched on. A spare that no driver mentions doesn't show, here or anywhere else in software.

## What is read, and how far it was checked

| Where | What | Checked |
| --- | --- | --- |
| Mac: `uname`, sysctl | chip number, CPU family, cores and L2 by kind | on an M3 |
| Mac: the registry's `cpus` node | cores by cluster | on an M3 |
| Mac: the GPU's `GPUConfigurationVariable` | `num_cores`, the slots in the design; `core_mask_list`, one mask a cluster of those that are on | on an M3 with all on, and against registry listings people published for an M2 Pro (19 of 20) and an M3 Max (30 of 40), where the masks add up to `gpu-core-count` |
| NVIDIA: `nvidia_probe.py`, NVML and CUDA | SMs, bus width, PCI number | on an L4: 58 SMs by both, 192 bits |
| NVIDIA: `nvidia_probe.py`, the driver | GPC and TPC masks, memory partitions, size of the L2 | on an L4, no other card: 5 GPCs and 29 of 30 TPCs on, which is 58 SMs again. Struct sizes and numbers compared with NVIDIA's open headers |
| AMD GPU: KFD topology | compute units on, and slots in the design | **not on hardware**; made-up files |
| AMD RDNA GPU: `AMDGPU_INFO_DEV_INFO` | which compute units are on. Dropped if it doesn't add up to KFD's count | **not on hardware**. Offsets compared with the kernel's header |
| Tenstorrent: the cluster descriptor | the harvesting masks: Tensix columns (Blackhole) or rows (Wormhole), memory banks, Ethernet and CPU tiles | **not on a card**; the masks in Tenstorrent's published example reports |
| AMD and Intel processors: `/proc/cpuinfo`, sysfs | cores sharing an L3, and gaps in APIC ids | **not on hardware**; made-up files. No Intel dies are in the catalogue |

Apple doesn't document its registry fields; their meaning above is inferred from those listings. Two of the published M3 Max masks are identical, so the
positions may be logical slots and not the place of a defect. APIC ids can skip numbers with nothing switched off, so a gap is a hint.

The L4 corrected two things. The driver also gives counts that look like the design's, but for an AD104 it said 12 GPCs and 6 memory partitions, which are
AD102's. They are limits of the family, so the full design of an NVIDIA die comes from the catalogue, and certainty there is medium at most. And on a
shared computer the driver's list holds other people's GPUs, which it refuses to open, so the script looks for its own by PCI address and leaves the rest alone.

On that card TPC 2 of GPC 0 was off. That is one card: which TPC is off differs from card to card, and another L4 can have it elsewhere.

One question had no answer there, `FB_GET_FS_INFO`, the cache slices by partition. The driver's table lets any program ask it, but the card was in a gVisor
sandbox, which passes it on only to a container with NVIDIA's "profiling" capability and otherwise says "not supported" itself. (Read in gVisor's source, not
tried.) The totals still show that no slice is off in the partitions that are on: 24 slices in 6 caches of 4. `FB_GET_INFO` fails there for the same reason,
without "graphics", and `FB_GET_INFO_V2` gives the same values.

A Tenstorrent mask counts columns or rows in NoC 0 order. The reader also gives their places on the die by the table in Tenstorrent's driver library.
In its example reports for a p100 and a p150 the two columns that are off are the last two places in that table, so they may be the firmware's
choice and not where a defect is (inferred). A p150 reads 140 cores with firmware before 19.5 and 120 after, by Tom's Hardware.

It only reads. Serial numbers, UUIDs, ECIDs and die ids aren't asked for. Any that turn up in a file are dropped, since a reading is rebuilt
from a short list of allowed fields and any text that could hold such a number is thrown away.

## Timing

`timing.c` passes a cache line between two threads and notes which cores they ran on. The pairs are split at the widest gap in their times, without
being told how many clusters there are. It also follows a chain of loads through 16 KB to 128 MB and finds where they get slower.

On the M3 it found cores 0 to 3 and 4 to 7, 84 ns inside a group and 227 ns across, as sysctl says.

It can show how the cores that are on are grouped, and roughly where a cache ends. It can't show a core that is off, tell a cut cache from
a smaller one, or give an exact size: address translation, the system cache and other programs blur the steps. macOS lets no program choose
its core, so it waits for chance to cover the pairs.

## NVIDIA: which SMs share a TPC or a GPC (a plan; nothing here was run)

1. Start one block for each SM and read `%smid` in each, so work can be aimed: a block does the work only if it finds itself on a chosen SM.
   NVIDIA calls `%smid` volatile, so read it again at the end and throw the run away if it changed.
2. For every pair of SMs, time a loop alone and then both together. Use a loop that leans on something the pair might share, and one that uses only
   the SM's own registers as the control, which should not slow down.
3. For a TPC, try what is thought to sit there, such as the path out of the TPC, with many small loads that miss L1. For a GPC, use L2 loads from
   several SMs at once, enough to fill the GPC's link to the crossbar, and GPC-wide address translation misses.
4. Cluster the slowdowns blindly, as on the Mac. Expect pairs first, then groups of up to the GPC's size. Compare them with the driver's masks:
   the sizes of the groups should be the masks' bit counts.
5. Repeat with the clock noted, in another order and on another day. Power limits slow every pair and can look like sharing.

This could show how the SMs that are on are grouped, and so which GPCs are short. It can't say which numbered place in a GPC is the empty one, and a full
GPC that is off looks the same as one that was never there.

## Changing the catalogue

`forensics/dies.json` holds the dies. Each number is a pair: the count and its source, which is a key of `sources` (`key#page=N` for a page), a link, or
`inferred: ` and the reason. Where sources disagree, add to `disputes` and keep both. Then run `python3 explorer.py forensics export`, which writes
`chips/die-*.json` for the chip pages, and the tests:

    python3 -m unittest discover -s forensics/tests
