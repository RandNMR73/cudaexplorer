"""One ttsim run, in a process of its own: ttsim ends the whole process on any error, and says why on stdout.

    python3 -I driver.py job.json     job: {lib, chip, load: [[address, file]], cores, buffers: [[name, address, bytes]], clocks}

It loads the images into one Tensix tile over the simulated PCIe bus, lets the cores out of reset, steps the clock until
every core's done flag is set, and writes the buffers to files. There is no TT-Metal in between.
"""
import ctypes
import json
import struct
import sys

BAR0 = 0x100000000                  # where ttsim's device 0 comes up (src/pcie.cpp)
TLB_CONFIG = 0x1FC00000             # the TLB registers in BAR0
SOFT_RESET = 0xFFB121B0             # RISCV_DEBUG_REG_SOFT_RESET_0 in the tile
RESET_BIT = {"brisc": 0x800, "unpack": 0x1000, "math": 0x2000, "pack": 0x4000}
ALL_RESET = 0x47800
DONE = 0x12000                      # one word a core, set by the start code after the kernel returns
TILE = {"wh": (18, 18), "bh": (1, 2)}   # a Tensix tile in translated coordinates
WINDOW = {"wh": 20, "bh": 21}


class Tile:
    def __init__(self, lib, chip):
        self.sim, self.chip = ctypes.CDLL(lib), chip
        self.sim.libttsim_pci_mem_wr_bytes.argtypes = [ctypes.c_uint64, ctypes.c_char_p, ctypes.c_uint32]
        self.sim.libttsim_pci_mem_rd_bytes.argtypes = [ctypes.c_uint64, ctypes.c_void_p, ctypes.c_uint32]
        self.sim.libttsim_init()
        self.sim.libttsim_pci_config_wr32(0, 4, 2)          # let the BARs decode
        self.at = None

    def _window(self, addr):
        """Aim the first TLB window at the tile, and give the bus address of addr in it."""
        bits = WINDOW[self.chip]
        page = addr >> bits
        if page != self.at:
            x, y = TILE[self.chip]
            if self.chip == "wh":                           # 16 address bits, x, y (8-byte entries)
                raw = struct.pack("<Q", page | x << 16 | y << 22)
            else:                                           # 43 address bits, x, y (12-byte entries)
                raw = struct.pack("<QI", page | x << 43 | y << 49, 0)
            for i in range(0, len(raw), 4):
                self.sim.libttsim_pci_mem_wr_bytes(BAR0 + TLB_CONFIG + i, raw[i:i + 4], 4)
            self.at = page
        return BAR0 + (addr & ((1 << bits) - 1))

    def write(self, addr, data):
        for i in range(0, len(data), 4096):
            part = data[i:i + 4096]
            self.sim.libttsim_pci_mem_wr_bytes(self._window(addr + i), part, len(part))

    def read(self, addr, size):
        out = b""
        while len(out) < size:
            n = min(4096, size - len(out))
            buf = ctypes.create_string_buffer(n)
            self.sim.libttsim_pci_mem_rd_bytes(self._window(addr + len(out)), buf, n)
            out += buf.raw
        return out


def main():
    job = json.load(open(sys.argv[1]))
    tile = Tile(job["lib"], job["chip"])
    tile.write(SOFT_RESET, struct.pack("<I", ALL_RESET))
    for addr, file in job["load"]:
        tile.write(addr, open(file, "rb").read())
    tile.write(DONE, bytes(16))
    held = ALL_RESET
    for core in job["cores"]:
        held &= ~RESET_BIT[core]
    tile.write(SOFT_RESET, struct.pack("<I", held))
    clocks, step, left = 0, 64, []
    while clocks < job["clocks"]:
        tile.sim.libttsim_clock(step)
        clocks += step
        step = min(step * 2, 65536)
        flags = struct.unpack("<4I", tile.read(DONE, 16))
        left = [c for c in job["cores"] if not flags[list(RESET_BIT).index(c)]]
        if not left:
            break
    for name, addr, size in job["buffers"]:
        open(name + ".out", "wb").write(tile.read(addr, size))
    json.dump({"finished": not left, "waiting": left}, open("result.json", "w"))


main()
