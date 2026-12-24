"""Documented numbers for Tenstorrent chips. Every one is a published peak or latency, so anything computed from them is `modelled`.

DOCS is tt-isa-documentation at 8c71bed (WormholeB0/NoC, WormholeB0/DRAMTile, BlackholeA0/NoC); METAL is tt-metal v0.84.0
(tech_reports); REPORT is tt-perf-report 0f3b70b.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Chip:
    id: str
    name: str
    clock: float            # Hz; a log states its own and that one is used
    grid: tuple             # NoC columns, rows
    link: int               # bytes a cycle on one NoC link
    hop: int                # cycles a hop
    dram: float             # peak bytes a second, the whole chip
    dram_reached: float     # the part of that peak published measurements reach with a good access pattern
    channels: tuple         # DRAM controller -> its NoC 0 coordinates
    pair: int               # GDDR6 channels behind one controller; the coordinates can't tell them apart
    dram_note: str

    def dram_channel(self, xy):
        return next((i for i, c in enumerate(self.channels) if xy in c), None)

    def hops(self, a, b, noc):
        """Links a packet crosses. NoC 0 goes right then down, NoC 1 up then left; both wrap round."""
        w, h = self.grid
        dx, dy = (b[0] - a[0], b[1] - a[1]) if noc == 0 else (a[0] - b[0], a[1] - b[1])
        return dx % w + dy % h

    def path(self, a, b, noc):
        """The links from a to b, each as (noc, x, y, direction)."""
        w, h = self.grid
        x, y = a
        step = 1 if noc == 0 else -1
        for axis in ("x", "y") if noc == 0 else ("y", "x"):
            while (x != b[0]) if axis == "x" else (y != b[1]):
                yield noc, x, y, axis
                if axis == "x":
                    x = (x + step) % w
                else:
                    y = (y + step) % h


def _xy(text):
    return tuple(tuple(tuple(map(int, p.split("-"))) for p in c.split(",")) for c in text.split())


CHIPS = {
    # DOCS: 12 channels of 24 GB/s behind 6 controllers; WormholeB0/DRAMTile/README.md measures 92% of it with large, spread reads
    "wormhole_b0": Chip("wormhole_b0", "Wormhole", 1.0e9, (10, 12), 32, 9, 288e9, 0.92,
                        _xy("0-0,0-1,0-11 0-5,0-6,0-7 5-0,5-1,5-11 5-2,5-9,5-10 5-3,5-4,5-8 5-5,5-6,5-7"), 2,
                        "288 GB/s of GDDR6 (n150, or each chip of an n300)"),
    # REPORT: 512 GB/s on a p150, 448 GB/s on a p100. The larger one is used, so a limit is never set too high.
    # No published table says which part of it Blackhole reaches; Wormhole's figure stands in and a caveat says so
    "blackhole": Chip("blackhole", "Blackhole", 1.35e9, (17, 12), 64, 9, 512e9, 0.92,
                      _xy("0-0,0-1,0-11 0-2,0-10,0-3 0-9,0-4,0-8 0-5,0-7,0-6 9-0,9-1,9-11 9-2,9-10,9-3 9-9,9-4,9-8 9-5,9-7,9-6"), 1,
                      "512 GB/s of GDDR6 (p150; a p100 has 448)"),
}


def tiles(chip: Chip) -> dict:
    """NoC 0 coordinates -> what stands there, by DOCS (NoC/Coordinates.md and the layout in each chip's README). "" is a router with no tile."""
    w, h = chip.grid
    out = {(x, y): "tensix" for x in range(w) for y in range(h)}
    if chip.id == "blackhole":
        out.update({(8, y): "" for y in range(h)} | {(x, 0): "" for x in range(w)} | {(x, 1): "ethernet" for x in range(1, w) if x not in (8, 9)})
        out.update({(8, 0): "arc", (8, 2): "security", (2, 0): "pcie", (11, 0): "pcie"} | {(8, y): "l2cpu" for y in (3, 5, 7, 9)})
    else:
        out.update({(x, y): "ethernet" for x in range(w) for y in (0, 6)} | {(x, y): "" for x in (0, 5) for y in range(h)} | {(0, 3): "pcie", (0, 10): "arc"})
    return out | {xy: "dram" for c in chip.channels for xy in c}


def find(arch: str) -> Chip | None:
    a = (arch or "").strip().lower()
    return CHIPS.get("wormhole_b0" if a.startswith("wormhole") else a)
