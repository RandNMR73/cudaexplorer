"""A made-up NVIDIA driver for the tests: it answers nvidia_probe.Driver's ioctls from a description of a GPU.

Its shape follows what a real L4 answered on 2026-12-23: gpcs, tpcs_per_gpc and fbps are the family's limits (AD102's), and FB_GET_FS_INFO may be refused.
"""
import ctypes as C
import struct


class Fake:
    def __init__(self, arch, impl, gpcs, tpc_masks, tpcs_per_gpc, fbps, fbp_mask, l2_mb, bus, slices_per_fbp=8, refuse=(), old_info=True, attached=(0x100,)):
        self.__dict__.update(locals())
        self.sent = []
        on = sum(bin(m).count("1") for m in tpc_masks.values())
        self.gr = {0x14: gpcs, 0x15: fbps, 0x17: tpcs_per_gpc, 0x20: 2, 0x07: len(tpc_masks), 0x1D: on * 256, 0x32: 4}
        self.fb = {0x0B: bus, 0x19: bin(fbp_mask).count("1"), 0x1A: fbp_mask, 0x1B: l2_mb << 20, 0x23: bin(fbp_mask).count("1") * slices_per_fbp}

    def __call__(self, number, data):
        if number == 0x2B:
            root, parent, new, cls, _, size, _ = struct.unpack("<4IQ2I", data)
            assert size == {0x41: 0, 0x80: 56, 0x2080: 4}[cls]
            if cls == 0x80 and self.asked != 0x100:                         # someone else's: the driver wants its device file open in this process
                return struct.pack_into("<I", data, 28, 0x1B)
            struct.pack_into("<I", data, 8, new or 0xC1D00001)
        elif number == 0x2A:
            client, thing, cmd, flags, at, size, _ = struct.unpack("<4IQ2I", data)
            assert client == 0xC1D00001 and flags == 0
            self.sent.append(cmd)
            body = bytearray(C.string_at(at, size))
            struct.pack_into("<I", data, 28, 0x1B if cmd in self.refuse else self.answer(cmd, body))
            C.memmove(at, bytes(body), size)

    def answer(self, cmd, b):
        if cmd == 0x201:
            struct.pack_into("<32I", b, 0, *self.attached, *[0xFFFFFFFF] * (32 - len(self.attached)))
        elif cmd == 0x205:
            assert len(b) == 32
            self.asked = struct.unpack_from("<I", b)[0]
        elif cmd == 0x20801701:
            struct.pack_into("<3I", b, 0, self.arch, self.impl, 0xA1)
        elif cmd in (0x20801201, 0x20801301):
            table = self.gr if cmd == 0x20801201 else self.fb
            assert len(b) == (32 if cmd == 0x20801201 else 16)
            n, at = struct.unpack_from("<I4xQ", b)
            index = struct.unpack("<I", C.string_at(at, 4))[0]
            if not self.old_info or index not in table:
                return 0x1F
            C.memmove(at + 4, struct.pack("<I", table[index]), 4)
        elif cmd in (0x20801228, 0x20801303):
            table = self.gr if cmd == 0x20801228 else self.fb
            if len(b) != (528 if cmd == 0x20801228 else 1028) or struct.unpack_from("<I", b, 4)[0] not in table:
                return 0x1F
            struct.pack_into("<I", b, 8, table[struct.unpack_from("<I", b, 4)[0]])
        elif cmd == 0x2080122A:
            struct.pack_into("<I", b, 16, sum(1 << g for g in self.tpc_masks))
        elif cmd == 0x2080122B:
            struct.pack_into("<I", b, 20, self.tpc_masks[struct.unpack_from("<I", b, 16)[0]])
        elif cmd == 0x20803801:
            assert len(b) == 1928                                      # sizeof in NVIDIA's header, as clang has it
            real = sorted(self.tpc_masks)
            for i in range(struct.unpack_from("<H", b)[0]):
                q = 8 + 20 * i
                kind, gpc = struct.unpack_from("<H", b, q)[0], struct.unpack_from("<I", b, q + 8)[0]
                if kind == 1:
                    struct.pack_into("<I", b, q + 8, len(real))
                elif kind == 2:
                    struct.pack_into("<I", b, q + 12, real[gpc])
                elif kind == 3:
                    struct.pack_into("<I", b, q + 12, self.tpc_masks[real[gpc]])
                else:
                    struct.pack_into("<I", b, q + 4, 0x56)
        elif cmd == 0x20801346:
            assert len(b) == 3848
            for i in range(struct.unpack_from("<H", b)[0]):
                q = 8 + 32 * i
                kind = struct.unpack_from("<H", b, q)[0]
                if kind == 1:
                    struct.pack_into("<Q", b, q + 16, self.fbp_mask)
                else:
                    struct.pack_into("<I", b, q + 12, {2: 3, 3: (1 << self.slices_per_fbp) - 1, 4: 1}[kind])
        else:
            return 0x56
        return 0


def l4(**more):
    """What an L4 would answer if NVIDIA's whitepaper is right: 5 GPCs of 6 TPCs, one TPC off. Which one is made up."""
    return Fake(0x190, 4, 12, {0: 63, 1: 63, 2: 0b101111, 3: 63, 4: 63}, 6, 6, 0b111, 48, 192, **more)


def rtx5090(**more):
    """What an RTX 5090 would answer: 12 GPCs of 8 TPCs, 11 of them on with 85 TPCs. Which ones are off is made up."""
    masks = {g: 255 for g in range(12) if g != 7}
    masks.update({2: 0b11111101, 5: 0b01111111, 10: 0b11101111})
    return Fake(0x1B0, 2, 12, masks, 8, 8, 0xFF, 96, 512, **more)
