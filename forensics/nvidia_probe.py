#!/usr/bin/env python3
"""Ask an NVIDIA GPU on Linux which of its parts are switched on, and print the answers as JSON.

    python3 nvidia_probe.py > l4.json                   then, on any computer: python3 explorer.py forensics l4.json
    python3 nvidia_probe.py --no-driver > l4.json       NVML and CUDA only, without talking to the driver directly

One file, Python 3.8 or later, nothing to install, no administrator rights. It ran on an L4 (AD104, driver 620.70.10) on 2026-12-23 and
on no other card. There everything was answered but FB_GET_FS_INFO, the
cache slices by partition: gVisor, the sandbox it ran in, passes that call on only to a container with NVIDIA's "profiling" capability.
FB_GET_INFO needs "graphics" there, and FB_GET_INFO_V2, tried next, gave all of its values. If a call fails, the output says which one and with what status, and the rest still runs.

It only reads. Three sources, kept apart so they can be compared:
  nvml    libnvidia-ml.so.1: name, cores, bus width, memory, PCI device id (the model's number, not the card's)
  cuda    libcuda.so.1: how many SMs a program can use, bus width. No context is made and nothing runs on the GPU
  driver  /dev/nvidiactl: which GPCs and TPCs are on, which memory partitions and cache slices, and the family's limits.
          The same calls nvidia-smi and the CUDA library make. Every one used here is marked NON_PRIVILEGED in the driver's own table.
It never asks for the serial number, the UUID or any other number of the card itself, and prints no PCI address.
"""
import ctypes as C
import json
import os
import struct
import sys

CLIENT, DEVICE, SUBDEVICE = 0x41, 0x80, 0x2080          # NV01_ROOT_CLIENT, NV01_DEVICE_0, NV20_SUBDEVICE_0
RM_FREE, RM_CONTROL, RM_ALLOC = 0x29, 0x2A, 0x2B        # nv_escape.h
STATUS = {0x1B: "not permitted", 0x1F: "invalid argument", 0x22: "unknown class", 0x23: "invalid client", 0x3A: "wrong size of the parameters", 0x40: "invalid state",
          0x56: "not supported"}
GET_ATTACHED_IDS, GET_ID_INFO = 0x201, 0x205            # ctrl0000gpu.h
ARCH_INFO = 0x20801701                                  # ctrl2080mc.h
GR_INFO, GR_INFO_V2, GPC_MASK, TPC_MASK = 0x20801201, 0x20801228, 0x2080122A, 0x2080122B         # ctrl2080gr.h
FB_INFO, FB_INFO_V2, FB_FS = 0x20801301, 0x20801303, 0x20801346                                  # ctrl2080fb.h
GR_FS = 0x20803801                                      # ctrl2080grmgr.h
# "Litter" values, ctrl0080gr.h. An L4 (AD104) gives 12 GPCs and 6 partitions, which are AD102's: limits of the family, not this die's design
LITTER = {"gpcs": 0x14, "fbps": 0x15, "tpcs_per_gpc": 0x17, "fbpas": 0x1B, "pes_per_gpc": 0x1C, "sms_per_tpc": 0x20, "ltcs": 0x25, "ltc_slices": 0x26, "ltcs_per_fbp": 0x28,
          "rops_per_gpc": 0x29, "fbpas_per_fbp": 0x2B, "slices_per_ltc": 0x32, "gpcs_per_dielet": 0x38, "cpcs_per_gpc": 0x3A}
GR_NOW = {"gpcs_on": 0x07, "cores_on": 0x1D, "sm_version": 0x0C, "warps_per_sm": 0x0D}
FB_NOW = {"fbpas_on": 0x04, "bus_width": 0x0B, "fbps_on": 0x19, "fbp_mask": 0x1A, "l2_bytes": 0x1B, "ltcs_on": 0x22, "slices_on": 0x23, "ltc_mask": 0x2B, "ltc_mask_1": 0x38}


class Failed(Exception):
    pass


class Driver:
    """The smallest client of NVIDIA's resource manager: one client, one device, one subdevice, and read-only control calls."""

    def __init__(self, ioctl=None):
        self.log, self.files = [], []
        self.ioctl = ioctl or self.real_ioctl
        self.client = 0
        self.next = 0xCAFE0001

    def real_ioctl(self, number, data):
        import fcntl
        code = (3 << 30) | (len(data) << 16) | (ord("F") << 8) | number      # _IOWR('F', number, struct)
        fcntl.ioctl(self.files[0], code, data, True)

    def open(self, minors):
        self.files.append(os.open("/dev/nvidiactl", os.O_RDWR | os.O_CLOEXEC))
        for m in minors:                                                    # an open device is one the driver has set up
            try:
                self.files.append(os.open(f"/dev/nvidia{m}", os.O_RDWR | os.O_CLOEXEC))
            except OSError as err:
                self.log.append({"call": f"open /dev/nvidia{m}", "error": err.strerror})

    def close(self):
        if self.client:
            try:                                                            # freeing the client frees what hangs from it
                self.ioctl(RM_FREE, bytearray(struct.pack("<4I", self.client, self.client, self.client, 0)))
            except OSError:
                pass
        for f in self.files:
            os.close(f)
        self.files = []

    def alloc(self, parent, cls, params):
        """NVOS21_PARAMETERS: hRoot, hObjectParent, hObjectNew, hClass, pAllocParms, paramsSize, status."""
        new = 0
        if self.client:
            new, self.next = self.next, self.next + 1
        buf = C.create_string_buffer(bytes(params), max(len(params), 1))
        data = bytearray(struct.pack("<4IQ2I", self.client, parent, new, cls, C.addressof(buf) if params else 0, len(params), 0))
        try:
            self.ioctl(RM_ALLOC, data)
        except OSError as err:
            raise Failed(f"alloc of class {cls:#x}: {err.strerror}") from None
        root, _, made, _, _, size, status = struct.unpack("<4IQ2I", data)
        status = status or (size if size != len(params) else 0)             # drivers before 535 write the status where the size now is
        if status:
            raise Failed(f"alloc of class {cls:#x}: status {status:#x} {STATUS.get(status, '')}".strip())
        return made or root

    def control(self, thing, command, params, name):
        """NVOS54_PARAMETERS: hClient, hObject, cmd, flags, params, paramsSize, status. The answer is written over the parameters."""
        buf = C.create_string_buffer(bytes(params), len(params))
        data = bytearray(struct.pack("<4IQ2I", self.client, thing, command, 0, C.addressof(buf), len(params), 0))
        try:
            self.ioctl(RM_CONTROL, data)
        except OSError as err:
            self.log.append({"call": name, "command": f"{command:#x}", "error": err.strerror})
            return None
        status = struct.unpack_from("<I", data, 28)[0]
        self.log.append({"call": name, "command": f"{command:#x}", "status": status, **({"meaning": STATUS[status]} if status in STATUS else {})})
        return buf.raw if status == 0 else None

    def gpus(self, mine):
        """A subdevice for each id in `mine`, None for one that can't be had. Other GPUs of this computer may be someone else's and are left alone."""
        self.client = self.alloc(0, CLIENT, b"")
        got = self.control(self.client, GET_ATTACHED_IDS, bytes(128), "GPU_GET_ATTACHED_IDS")
        ids = {x for x in struct.unpack("<32I", got) if x != 0xFFFFFFFF} if got else set()
        made = []
        for x in mine:                                                      # the ids name a slot in this computer; they are used, never printed
            made.append(None)
            if x not in ids:
                self.log.append({"call": "find this GPU in the driver's list", "error": f"not among the {len(ids)} it lists"})
                continue
            info = self.control(self.client, GET_ID_INFO, struct.pack("<7Ii", x, 0, 0, 0, 0, 0, 0, 0), "GPU_GET_ID_INFO_V2")
            if not info:
                continue
            device, sub = struct.unpack_from("<2I", info, 8)
            try:
                dev = self.alloc(self.client, DEVICE, struct.pack("<5I4x3QI4x", device, 0, 0, 0, 0, 0, 0, 0, 0))
                made[-1] = self.alloc(dev, SUBDEVICE, struct.pack("<I", sub))
            except Failed as err:
                self.log.append({"call": "open this GPU", "error": str(err)})
        return made

    def info(self, sub, which, old, new, sizes, route, name):
        """A list of (index, value) pairs, one index at a time: an index this driver doesn't know then spoils only itself."""
        out = {}
        for key, index in which.items():
            pair = C.create_string_buffer(struct.pack("<2I", index, 0), 8)
            got = self.control(sub, old, struct.pack("<I4xQ", 1, C.addressof(pair)) + bytes(16 if route else 0), f"{name} {key}")
            if got is not None:
                out[key] = struct.unpack("<2I", pair.raw)[1]
                continue
            for n in sizes:                                                 # the newer call: the list inside the parameters, its length by driver
                body = struct.pack("<3I", 1, index, 0) + bytes(8 * (n - 1))
                body += bytes(-len(body) % 8 + 16) if route else b""
                got = self.control(sub, new, body, f"{name}_V2 {key}")
                if got is not None:
                    out[key] = struct.unpack_from("<I", got, 8)[0]
                    sizes = [n]
                    break
                if self.log[-1].get("status") not in (0x1F, 0x3A):          # not a matter of size
                    break
        return out

    def batch(self, sub, command, room, wide, asked, name):
        """Up to `room` questions in one call, each `wide` bytes: type, status, then the question and its answer in the same place.

        GRMGR_GET_GR_FS_INFO has 96 of 20 bytes (its header's comment speaks of 32, its struct is 20), FB_GET_FS_INFO 120 of 32.
        """
        body = struct.pack("<H6x", len(asked)) + b"".join(struct.pack("<H2xI", kind, 0) + put.ljust(wide - 8, b"\0") for kind, put in asked)
        got = self.control(sub, command, body.ljust(8 + wide * room, b"\0"), name)
        if not got:
            return None
        return [None if struct.unpack_from("<I", got, 8 + wide * i + 4)[0] else got[8 + wide * i + 8:8 + wide * i + wide] for i in range(len(asked))]

    def read(self, sub):
        out = {}
        got = self.control(sub, ARCH_INFO, bytes(16), "MC_GET_ARCH_INFO")
        if got:
            out["arch"], out["impl"], out["revision"] = struct.unpack_from("<3I", got)
        out["design"] = self.info(sub, LITTER, GR_INFO, GR_INFO_V2, list(range(0x3F, 0x2F, -1)) + list(range(0x40, 0x4A)), True, "GR_GET_INFO")
        out["now"] = self.info(sub, GR_NOW, GR_INFO, GR_INFO_V2, list(range(0x3F, 0x2F, -1)) + list(range(0x40, 0x4A)), True, "GR_GET_INFO")
        out["memory"] = self.info(sub, FB_NOW, FB_INFO, FB_INFO_V2, [0x80], False, "FB_GET_INFO")
        got = self.control(sub, GPC_MASK, bytes(24), "GR_GET_GPC_MASK")
        mask = struct.unpack_from("<I", got, 16)[0] if got else 0
        out["gpc_mask"] = mask if got else None
        out["tpc_masks"] = {}                                               # by the number GR_GET_GPC_MASK gives a GPC
        for g in (g for g in range(32) if mask >> g & 1):
            got = self.control(sub, TPC_MASK, struct.pack("<16x2I", g, 0), f"GR_GET_TPC_MASK {g}")
            if got:
                out["tpc_masks"][str(g)] = struct.unpack_from("<I", got, 20)[0]
        # The second way: GPCs by a running number, each with its place on the chip and its physical TPC, PPC and ROP masks.
        first = self.batch(sub, GR_FS, 96, 20, [(1, b"")], "GRMGR_GET_GR_FS_INFO count")
        count = struct.unpack_from("<I", first[0])[0] if first and first[0] else 0
        out["gpcs"] = []
        if 0 < count <= 24:
            each = ((2, "place"), (3, "tpc_mask"), (4, "ppc_mask"), (10, "rop_mask"))
            got = self.batch(sub, GR_FS, 96, 20, [(k, struct.pack("<I", g)) for g in range(count) for k, _ in each], "GRMGR_GET_GR_FS_INFO masks") or []
            for g in range(count if got else 0):
                part = got[4 * g:4 * g + 4]
                out["gpcs"].append({"gpc": g, **{key: struct.unpack_from("<I", p, 4)[0] if p else None for (_, key), p in zip(each, part)}})
        first = self.batch(sub, FB_FS, 120, 32, [(1, struct.pack("<I", 0xFFFFFFFF))], "FB_GET_FS_INFO partitions")
        fbp = struct.unpack_from("<Q", first[0], 8)[0] if first and first[0] else 0
        out["fbp_mask"], out["fbps"] = fbp or None, []
        on = [f for f in range(40) if fbp >> f & 1]
        got = self.batch(sub, FB_FS, 120, 32, [(k, struct.pack("<I", f)) for f in on for k in (2, 3, 4)], "FB_GET_FS_INFO slices") if on else None
        for i, f in enumerate(on if got else []):
            out["fbps"].append({"fbp": f, **{key: struct.unpack_from("<I", p, 4)[0] if p else None for key, p in zip(("ltc_mask", "slice_mask", "fbpa_mask"), got[3 * i:3 * i + 3])}})
        return out


class PciInfo(C.Structure):                                                 # nvmlPciInfo_t; only pciDeviceId is kept
    _fields_ = [("legacy", C.c_char * 16), ("domain", C.c_uint), ("bus", C.c_uint), ("device", C.c_uint), ("pciDeviceId", C.c_uint), ("subsystem", C.c_uint), ("busId", C.c_char * 32)]


class Memory(C.Structure):
    _fields_ = [("total", C.c_ulonglong), ("free", C.c_ulonglong), ("used", C.c_ulonglong)]


def nvml():
    lib = C.CDLL("libnvidia-ml.so.1")
    if lib.nvmlInit_v2():
        raise Failed("NVML would not start")
    try:
        text = C.create_string_buffer(96)
        out = {"driver": text.value.decode() if not lib.nvmlSystemGetDriverVersion(text, 96) else None, "gpus": []}
        count = C.c_uint()
        lib.nvmlDeviceGetCount_v2(C.byref(count))
        for i in range(count.value):
            dev, one = C.c_void_p(), {}
            if lib.nvmlDeviceGetHandleByIndex_v2(i, C.byref(dev)):
                out["gpus"].append(one)
                continue

            def number(call):
                x = C.c_uint()
                f = getattr(lib, call, None)
                return x.value if f and not f(dev, C.byref(x)) else None
            one["name"] = text.value.decode() if not lib.nvmlDeviceGetName(dev, text, 96) else None
            one["cores"], one["bus_width"] = number("nvmlDeviceGetNumGpuCores"), number("nvmlDeviceGetMemoryBusWidth")
            one["architecture"], one["minor"] = number("nvmlDeviceGetArchitecture"), number("nvmlDeviceGetMinorNumber")
            now, later = C.c_uint(), C.c_uint()
            one["mig"] = bool(now.value) if not lib.nvmlDeviceGetMigMode(dev, C.byref(now), C.byref(later)) else None
            pci, mem = PciInfo(), Memory()
            if not lib.nvmlDeviceGetPciInfo_v3(dev, C.byref(pci)):
                one["slot"] = (pci.domain & 0xFFFF) << 16 | pci.bus << 8 | pci.device           # the driver's own id for it (gpuGenerate32BitId); not printed
                one["pci_device"] = f"{pci.pciDeviceId & 0xFFFF:04x}:{pci.pciDeviceId >> 16:04x}"
            if not lib.nvmlDeviceGetMemoryInfo(dev, C.byref(mem)):
                one["memory_bytes"] = mem.total
            out["gpus"].append(one)
        return out
    finally:
        lib.nvmlShutdown()


def cuda():
    os.environ.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")                # NVML's order
    lib = C.CDLL("libcuda.so.1")
    if lib.cuInit(0):
        raise Failed("CUDA would not start")
    count, out = C.c_int(), []
    lib.cuDeviceGetCount(C.byref(count))
    for i in range(count.value):
        dev, one = C.c_int(), {}
        lib.cuDeviceGet(C.byref(dev), i)
        for key, attr in (("sms", 16), ("bus_width", 37)):                  # CU_DEVICE_ATTRIBUTE_MULTIPROCESSOR_COUNT, _GLOBAL_MEMORY_BUS_WIDTH
            x = C.c_int()
            one[key] = x.value if not lib.cuDeviceGetAttribute(C.byref(x), attr, dev) else None
        out.append(one)
    return out


def main(argv):
    if argv not in ([], ["--no-driver"]):
        print(__doc__)
        return 0 if argv in (["-h"], ["--help"]) else 2
    out = {"format": "nvidia-probe/1", "gpus": [], "problems": [], "calls": []}
    lists = {}
    try:
        got = nvml()
        out["driver"], lists["nvml"] = got["driver"], got["gpus"]
    except (OSError, AttributeError, Failed) as err:
        out["problems"].append(f"nvml: {err}")
    try:
        lists["cuda"] = cuda()
    except (OSError, AttributeError, Failed) as err:
        out["problems"].append(f"cuda: {err}")
    if not argv:
        d = Driver()
        try:
            d.open([g.get("minor") if g.get("minor") is not None else i for i, g in enumerate(lists.get("nvml") or [{}])])
            mine = [g.get("slot") for g in lists.get("nvml") or []]
            if not mine:
                raise Failed("NVML names no GPU, so there is none to ask the driver about")
            lists["driver"] = [{} if s is None else d.read(s) for s in d.gpus(mine)]
            if not all(lists["driver"]):
                out["problems"].append("driver: gave nothing for a GPU; see calls")
        except (OSError, Failed) as err:
            out["problems"].append(f"driver: {err}")
        finally:
            out["calls"] = d.log
            d.close()
    most = max([len(x) for x in lists.values()] or [0])
    for key, each in lists.items():
        if len(each) != most:                                               # some are hidden from one source: which is which isn't known
            out["problems"].append(f"{key} sees {len(each)} GPUs of {most}; its answers are left out")
            lists[key] = []
    out["gpus"] = [{key: each[i] for key, each in lists.items() if each} for i in range(most)]
    for g in out["gpus"]:
        for key in ("minor", "slot"):
            (g.get("nvml") or {}).pop(key, None)
    print(json.dumps(out, indent=1))
    return 0 if most else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
