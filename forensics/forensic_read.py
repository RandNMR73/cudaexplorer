"""Reads this computer: which chip it has and which parts are on. It only reads, and keeps only fields named here, none of which names one unit.

    mac()                 IORegistry and sysctl on Apple silicon                        run for real on an M3
    linux(root)           /proc and /sys: AMD GPUs by KFD, AMD and Intel processors      UNTESTED on hardware, only on made-up trees
    nvidia(answers)       what nvidia_probe.py printed                                   run for real on an L4, no other card
    tenstorrent(text)     the cluster descriptor Tenstorrent's driver library writes     UNTESTED on a card, checked on their published examples
"""
from __future__ import annotations

import json
import os
import platform
import re
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def unit(level, on, design=None, groups=None, how="", kind="read"):
    return {"level": level, "on": on, "design": design, "groups": groups, "kind": kind, "how": how}


def chip(maker, kind, name, ids, units, notes=(), partial=False, parts=1):
    return {"maker": maker, "kind": kind, "name": name, "ids": {k: v for k, v in ids.items() if v is not None}, "units": units, "notes": list(notes), "partial": partial, "parts": parts}


def bits(mask, slots):
    return [mask >> i & 1 for i in range(slots)]


def drawn(mask, slots):
    """The mask as digits, slot 0 first. Ten or more go in fives: a run that long would be taken for a number that names a unit and dropped."""
    d = "".join(map(str, bits(mask, slots)))
    return d if slots < 10 else " ".join(d[i:i + 5] for i in range(0, slots, 5))


def ones(mask):
    return bin(mask).count("1")


# ---------------------------------------------------------------- Apple silicon

def ask(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def mac(run=ask):
    """num_cores is what the GPU's design holds and core_mask_list which of them are on, one mask a cluster: see docs/FORENSICS.md for how that was checked."""
    ctl = dict(line.split(": ", 1) for line in run("/usr/sbin/sysctl", "machdep.cpu.brand_string", "hw.cpufamily", "hw.perflevel0", "hw.perflevel1", "kern.version").splitlines() if ": " in line)
    gpu = run("/usr/sbin/ioreg", "-r", "-c", "AGXAccelerator", "-d", "1", "-w0")
    cpus = run("/usr/sbin/ioreg", "-p", "IODeviceTree", "-r", "-n", "cpus", "-d", "2", "-w0")
    ane = run("/usr/sbin/ioreg", "-r", "-c", "H11ANEIn", "-d", "1", "-w0")

    def ctl_n(key):
        return int(ctl[key]) if ctl.get(key, "").lstrip("-").isdigit() else None

    def tree(key):                                                      # <04000000>: a little-endian number
        m = re.search(rf'"{key}" = <([0-9a-f]{{8}})>', cpus)
        return int.from_bytes(bytes.fromhex(m[1]), "little") if m else None

    brand = ctl.get("machdep.cpu.brand_string")
    soc = re.search(r"RELEASE_ARM64_(T\d{4})", ctl.get("kern.version", ""))
    family = ctl_n("hw.cpufamily")
    units, notes = [], []
    p, e = tree("p-core-count"), tree("e-core-count")
    for lv, n, at in (("p_core", p, 0), ("e_core", e, 1)):
        live = ctl_n(f"hw.perflevel{at}.physicalcpu_max")
        if n is None:
            n = live
        elif live is not None and live != n:
            notes.append(f"The device tree lists {n} {'performance' if at == 0 else 'efficiency'} cores and sysctl {live}.")
        if n is not None:
            units.append(unit(lv, n, how=f"The device tree and sysctl list {n} {'performance' if at == 0 else 'efficiency'} cores."))
    found = {}
    for a in re.findall(r"\+-o cpu\d+@([0-9a-f]+)", cpus):
        found.setdefault(int(a, 16) >> 8, []).append(int(a, 16) & 0xFF)
    if found:
        gaps = [f"{c}:{s}" for c, at in sorted(found.items()) for s in range(max(at) + 1) if s not in at]
        notes.append(f"The device tree numbers its cores in {len(found)} clusters ({', '.join(str(len(x)) for _, x in sorted(found.items()))} cores)" + (f", leaving out {', '.join(gaps)}." if gaps else ", with no number left out."))
    m = re.search(r'"GPUConfigurationVariable" = \{([^}]*)\}', gpu)
    count = re.search(r'"gpu-core-count" = (\d+)', gpu)
    if m:
        conf = {k: int(v) for k, v in re.findall(r'"(num_cores|num_mgpus)"=(\d+)', m[1])}
        masks = [int(x) for x in re.findall(r"\d+", (re.search(r'"core_mask_list"=\(([\d,]*)\)', m[1]) or [0, ""])[1])]
        design, on = conf.get("num_cores"), sum(map(ones, masks))
        if design and masks and design % len(masks) == 0:
            slots = design // len(masks)
            units.append(unit("gpu_cluster", len(masks), conf.get("num_mgpus"), how=f"The GPU's driver has {len(masks)} core mask{'s' * (len(masks) != 1)}, one a cluster."))
            units.append(unit("gpu_core", on, design, [bits(x, slots) for x in masks],
                              f"The GPU's driver gives num_cores = {design} and core masks {', '.join(drawn(x, slots) for x in masks)} (core 0 first): {on} of {design} on."))
            if count and int(count[1]) != on:
                notes.append(f"gpu-core-count says {count[1]}, but the masks have {on} bits set.")
    elif count:
        units.append(unit("gpu_core", int(count[1]), how=f"The GPU's driver lists {count[1]} cores. It gives no mask, so the design's own count isn't known."))
    m = re.search(r'"ANEDevicePropertyNumANECores"=(\d+)', ane)
    if m:
        units.append(unit("ane_core", int(m[1]), how=f"The Neural Engine's driver lists {m[1]} cores."))
    for lv, at, cores in (("pl2_mb", 0, p), ("el2_mb", 1, e)):
        size, share = ctl_n(f"hw.perflevel{at}.l2cachesize"), ctl_n(f"hw.perflevel{at}.cpusperl2")
        if size and share and cores:
            n = -(-cores // share)
            units.append(unit(lv, size * n // 2 ** 20, how=f"sysctl gives {size // 2 ** 20} MB of L2 for every {share} {'performance' if at == 0 else 'efficiency'} cores."))
    return [chip("Apple", "soc", brand, {"soc": soc and soc[1], "brand": brand, "cpufamily": family and family & 0xFFFFFFFF}, units, notes)]


# ---------------------------------------------------------------- Linux: processors and AMD GPUs

def text(path):
    try:
        return Path(path).read_text(errors="replace").strip()
    except OSError:
        return ""


def cpu_list(s):
    out = []
    for part in filter(None, s.split(",")):
        a, _, b = part.partition("-")
        out += range(int(a), int(b or a) + 1)
    return out


def uarch(family, model, l3_mb, cores):
    """Zen generation by family and model (Linux, arch/x86/kernel/cpu/amd.c), and the dense dies by their L3. None for anything else."""
    if family == 25 and (model <= 0x0F or 0x20 <= model <= 0x5F):
        name = "zen3"
    elif family == 25 and (0x10 <= model <= 0x1F or 0x60 <= model <= 0xAF):
        name = "zen4"
    elif family == 26 and (model <= 0x2F or 0x40 <= model <= 0x4F or 0x60 <= model <= 0x7F):
        name = "zen5"
    else:
        return None
    if name == "zen4" and 0xA0 <= model <= 0xAF and l3_mb == 16:
        return "zen4c"
    if name == "zen5" and 0x10 <= model <= 0x1F and l3_mb == 32:
        return "zen5c"
    return name if l3_mb in (32, 96) and cores <= 8 else None           # a laptop chip has its cores and GPU on one die, with less L3


def processor(root):
    info = {}
    for line in text(root / "proc/cpuinfo").split("\n\n")[0].splitlines():
        k, _, v = line.partition(":")
        if k.strip() in ("vendor_id", "cpu family", "model", "model name"):
            info[k.strip()] = v.strip()
    maker = {"AuthenticAMD": "AMD", "GenuineIntel": "Intel"}.get(info.get("vendor_id"))
    if not maker:
        return []
    apic = {}
    for block in text(root / "proc/cpuinfo").split("\n\n"):
        got = dict((k.strip(), v.strip()) for k, _, v in (x.partition(":") for x in block.splitlines()))
        if got.get("processor", "").isdigit() and got.get("apicid", "").isdigit():
            apic[int(got["processor"])] = int(got["apicid"])
    base, l3, threads, size = root / "sys/devices/system/cpu", {}, 1, ""
    for d in sorted(base.glob("cpu[0-9]*"), key=lambda x: int(x.name[3:])):
        n = int(d.name[3:])
        threads = max(threads, len(cpu_list(text(d / "topology/thread_siblings_list"))) or 1)
        shared = text(d / "cache/index3/shared_cpu_list")
        if shared:
            l3.setdefault(shared, set()).add(n)
            size = text(d / "cache/index3/size") or size
    if not l3:
        return []
    family, model = int(info.get("cpu family", 0)), int(info.get("model", 0))
    mb = int(re.match(r"\d+", size)[0]) // (1 if size.endswith("M") else 1024) if re.match(r"\d+", size) else 0
    groups, gaps, step = [], 0, max(1, threads)
    for cpus in l3.values():
        at = sorted({apic[n] // step for n in cpus if n in apic})       # one APIC number a thread: threads of a core are neighbours
        if not at:
            continue
        width = 1
        while at[0] // width != at[-1] // width:
            width *= 2                                                  # the smallest aligned power of two that holds them: the slots the numbering leaves room for
        first = at[0] // width * width
        groups.append([int(first + i in at) for i in range(width)])
        gaps += width - len(at)
    cores = sum(map(sum, groups))
    most = max(map(sum, groups), default=0)
    arch = uarch(family, model, mb, most) if maker == "AMD" else None
    per_ccd = 2 if arch == "zen4c" else 1
    notes = ["Not tested on hardware yet."]
    if gaps:
        notes.append(f"{gaps} numbers are skipped between cores that share an L3. That can mean a core is switched off, or only that the numbering rounds up to a power of two.")
    units = [unit("ccx", len(groups), how=f"{len(groups)} groups of cores share an L3 of {mb} MB each."),
             unit("core", cores, None, groups if arch and all(len(g) == (16 if arch == "zen5c" else 8) for g in groups) else None,
                  f"{cores} cores, {', '.join(str(sum(g)) for g in groups)} by L3, from the APIC numbers.")]
    if arch and mb == 32:
        units.append(unit("l3_mb", mb * len(groups), how=f"The kernel gives {mb} MB for each L3."))
    name = re.sub(r"\((R|TM)\)", "", info.get("model name", "")).strip() or None
    return [chip(maker, "cpu", name, {"family": family, "model": model, "uarch": arch}, units, notes, parts=max(1, len(groups) // per_ccd) if arch else 1)]


def cu_masks(minor, engines=None, ioctl=None):
    """Which compute units are on, a list for each shader engine, by AMDGPU_INFO_DEV_INFO. Offsets are amdgpu_drm.h's, as clang has them. RDNA only."""
    import ctypes
    import fcntl
    answer = ctypes.create_string_buffer(440)
    ask_ = bytearray(struct.pack("<Q2I16x", ctypes.addressof(answer), 440, 0x16))
    if ioctl:
        ioctl(ask_, answer)
    else:
        f = os.open(f"/dev/dri/renderD{minor}", os.O_RDWR | os.O_CLOEXEC)
        try:
            fcntl.ioctl(f, 0x40206445, ask_)                            # DRM_IOW(0x45, struct drm_amdgpu_info): a question, it changes nothing
        finally:
            os.close(f)
    ses, arrays = struct.unpack_from("<2I", answer, 20)
    grid, per = struct.unpack_from("<16I", answer, 56), struct.unpack_from("<I", answer, 248)[0]
    if not (0 < ses <= 8 and 0 < arrays <= 2 and 0 < per <= 32):
        return None
    # gfx_v11_0_get_cu_info: engine i, array j is at [i % 4][j + i // 4 * 2]
    return [[x for j in range(arrays) for x in bits(grid[i % 4 * 4 + j + i // 4 * 2], per)] for i in range(ses)]


def amd_gpus(root, ask_driver=None):
    out = []
    for node in sorted((root / "sys/class/kfd/kfd/topology/nodes").glob("[0-9]*"), key=lambda x: int(x.name)):
        got = {}
        for line in text(node / "properties").splitlines():
            k, _, v = line.partition(" ")
            if k in ("simd_count", "simd_per_cu", "array_count", "simd_arrays_per_engine", "cu_per_simd_array", "gfx_target_version", "device_id", "vendor_id", "num_xcc", "drm_render_minor") and v.isdigit():
                got[k] = int(v)                                         # unique_id is in this file too, and is left there
        if not got.get("simd_count") or not got.get("gfx_target_version") or not got.get("simd_per_cu"):
            continue                                                    # a processor
        on = got["simd_count"] // got["simd_per_cu"]
        design = got.get("array_count", 0) * got.get("cu_per_simd_array", 0) or None
        groups, where = None, "The driver's files give how many compute units are on in all, not which ones."
        if got["gfx_target_version"] >= 100000 and got.get("num_xcc", 1) <= 1 and got.get("drm_render_minor"):
            try:
                groups = (ask_driver or cu_masks)(got["drm_render_minor"])
            except (OSError, struct.error):
                pass
            if groups and (sum(map(sum, groups)) != on or design and sum(map(len, groups)) != design):
                groups, where = None, "The driver's masks and its counts differ, so the masks are left out."
            elif groups:
                where = "The places come from the driver's masks, by shader engine: its first array's units, then the second's."
        units = [unit("cu", on, design, groups, how=f"The driver counts {on} compute units on" + (f", and {got['array_count']} arrays with room for {got['cu_per_simd_array']}: {design} in the design." if design else "."))]
        out.append(chip("AMD", "gpu", None, {"gfx": got["gfx_target_version"], "pci_device": f"1002:{got.get('device_id', 0):04x}"}, units,
                        ["Not tested on hardware yet.", where]))
    return out


def linux(root="/"):
    root = Path(root)
    return processor(root) + (amd_gpus(root) if root == Path("/") else amd_gpus(root, lambda minor: None))      # a saved tree has no driver to ask


# ---------------------------------------------------------------- Tenstorrent

# The NoC 0 numbers of the lines that can be switched off, in the order they lie on the die: HARVESTING_NOC_LOCATIONS in tt-umd.
TT_LINES = {"blackhole": ("column", 10, [1, 16, 2, 15, 3, 14, 4, 13, 5, 12, 6, 11, 7, 10]), "wormhole": ("row", 8, [11, 1, 10, 2, 9, 3, 8, 4, 7, 5])}
TT_BOARDS = {"p100": "p100a", "p150a": "p150", "p150b": "p150", "p150c": "p150", "p300a": "p300", "p300b": "p300", "p300c": "p300"}


def tenstorrent(text):
    """A cluster descriptor, as tt-umd's `topology -f FILE` writes it. Only the chip's family, its board's type and the harvesting masks are looked at;
    the file also holds numbers of the board and the chip, which are left there. A set bit in a mask is a part that is off."""
    text = re.sub(r"#.*", "", text)

    def part(name):
        m = re.search(rf"^{name}:(.*?)(?=^[a-z_]+:|\Z)", text, re.M | re.S)
        return m[1] if m else ""
    arch = dict(re.findall(r"(\d+):[ \t]*(\w+)", part("arch")))
    boards = {i: kind for kind, on in re.findall(r"board_type:\s*(\w+)\W+chips:((?:[\s\[,-]*\d+)+)", part("boards")) for i in re.findall(r"\d+", on)}
    masks, at = {}, None
    for key, value in re.findall(r"(\w+):[ \t]*(\w*)", part("harvesting")):
        if key.isdigit():
            at = masks.setdefault(key, {})
        elif at is not None and value.isdigit():
            at[key] = int(value)
    out = []
    for i, m in sorted(masks.items(), key=lambda x: int(x[0])):
        family = arch.get(i, "").lower().partition("_")[0]
        if family not in TT_LINES or "harvest_mask" not in m:
            continue
        line, per, noc = TT_LINES[family]
        full, mask = len(noc), m["harvest_mask"]
        off = [b for b in range(full) if mask >> b & 1]
        die = sorted(noc.index(sorted(noc)[b]) for b in off)
        said = f"harvest_mask is {mask}, so {line}s {', '.join(map(str, off))} are off, counted from 0 in NoC 0 order. By Tenstorrent's table those are places {', '.join(map(str, die))} on the die." if off else f"harvest_mask is 0: every {line} is on."
        units = [unit("tensix_line", full - len(off), how=said),
                 unit("tensix", (full - len(off)) * per, groups=[None if b in off else [1] * per for b in range(full)], how=f"{full - len(off)} {line}s of {per} Tensix cores.")]
        if family == "blackhole":
            for level, key, slots, tiles, name in (("dram_tile", "dram_harvesting_mask", 8, 3, "memory banks"), ("eth_tile", "eth_harvesting_mask", 14, 1, "Ethernet tiles"), ("cpu_tile", "l2cpu_harvesting_mask", 4, 1, "CPU tiles")):
                if key in m:
                    n = slots - ones(m[key] & (1 << slots) - 1)
                    units.append(unit(level, n * tiles, how=f"{key} is {m[key]}: {n} of {slots} {name} on."))
        board = boards.get(i, "").lower()
        out.append(chip("Tenstorrent", "accelerator", f"{family.capitalize()} {TT_BOARDS.get(board, board)}".strip(), {"tt": family}, units, ["Read from a saved report. Not tested on a card here."]))
    return out


# ---------------------------------------------------------------- NVIDIA

def nvidia(answers):
    """nvidia_probe.py's answers as chips. Where NVML, CUDA and the driver count the same thing, all three are compared."""
    out = []
    for g in answers.get("gpus") or []:
        n, c, d = g.get("nvml") or {}, g.get("cuda") or {}, g.get("driver") or {}
        lit, now, mem = d.get("design") or {}, d.get("now") or {}, d.get("memory") or {}
        notes, units = ["" if d else "nvidia_probe.py got no masks from the driver, so only the counts are known."], []
        per_tpc, tpcs = lit.get("sms_per_tpc"), lit.get("tpcs_per_gpc")
        gpcs = [x for x in d.get("gpcs") or [] if x.get("tpc_mask") is not None]
        placed = {x["gpc"] if x.get("place") is None else x["place"]: x["tpc_mask"] for x in gpcs}
        way = "GRMGR_GET_GR_FS_INFO"
        if not placed and d.get("tpc_masks"):
            placed, way = {int(k): v for k, v in d["tpc_masks"].items()}, "GR_GET_TPC_MASK"
        elif d.get("tpc_masks") and sum(map(ones, d["tpc_masks"].values())) != sum(map(ones, placed.values())):
            notes.append("The driver's two ways of asking for TPC masks give different totals.")
        if placed:
            on = sum(map(ones, placed.values()))
            room = max([tpcs or 0] + [x.bit_length() for x in placed.values()])
            wide = max(placed) + 1                                      # judge() adds the GPCs of the die that come after
            groups = [bits(placed[i], room) if i in placed else None for i in range(wide)]
            text_ = ", ".join(f"GPC {i} {drawn(placed[i], room)}" for i in sorted(placed))
            units.append(unit("gpc", sum(1 for x in placed.values() if x), how=f"The driver lists {len(placed)} GPCs."))
            units.append(unit("tpc", on, None, groups, f"TPC masks from {way}, TPC 0 first: {text_}. {on} on."))
            if per_tpc:
                units.append(unit("sm", on * per_tpc, how=f"{on} TPCs of {per_tpc} SMs."))
        sms = {"CUDA": c.get("sms"), "NVML (cores / 128)": n["cores"] // 128 if n.get("cores") else None, "the TPC masks": next((u["on"] for u in units if u["level"] == "sm"), None)}
        known = {k: v for k, v in sms.items() if v}
        if len(set(known.values())) > 1:
            notes.append("The counts of SMs differ: " + ", ".join(f"{k} {v}" for k, v in known.items()) + ".")
        elif len(known) > 1:
            notes.append(f"{' and '.join(known)} agree on {next(iter(known.values()))} SMs.")
        if known and not any(u["level"] == "sm" for u in units):
            k, v = next(iter(known.items()))
            units.append(unit("sm", v, how=f"{k} gives {v} SMs. No mask, so which ones isn't known."))
        width = mem.get("bus_width") or n.get("bus_width") or c.get("bus_width")
        if width:
            units.append(unit("mem_bits", width, how=f"The driver gives a memory bus of {width} bits."))
        if mem.get("l2_bytes"):
            units.append(unit("l2_mb", mem["l2_bytes"] // 2 ** 20, how=f"The driver gives {mem['l2_bytes'] / 2 ** 20:g} MB of L2" + (f" in {mem['slices_on']} slices" if mem.get("slices_on") else "") + "."))
        parts = d.get("fbp_mask") or mem.get("fbp_mask")
        if parts:
            notes.append(f"Memory partitions on: {ones(parts)}, numbers {', '.join(str(i) for i, x in enumerate(bits(parts, parts.bit_length())) if x)}.")
        if lit.get("gpcs") and tpcs:
            notes.append(f"The driver's own limits, {lit['gpcs']} GPCs of {tpcs} TPCs, are those of the largest die in the family, not of this one, so the full design is taken from the catalogue.")
        slices = [x["slice_mask"] for x in d.get("fbps") or [] if x.get("slice_mask")]
        if slices:
            notes.append("Cache slices on, by partition: " + ", ".join(f"{f['fbp']}: {ones(f['slice_mask'])}" for f in d["fbps"] if f.get("slice_mask")) + ".")
        if n.get("mig"):
            notes.append("The GPU is split into instances (MIG), so the counts may be one instance's.")
        each = lit.get("slices_per_ltc")
        if mem.get("slices_on") and mem.get("ltcs_on") and each:
            missing = mem["ltcs_on"] * each - mem["slices_on"]
            notes.append(f"{mem['slices_on']} cache slices in {mem['ltcs_on']} caches of {each}: " + (f"{missing} are off." if missing > 0 else "none is off in the partitions that are on."))
        asked = {}                                                          # by question, whichever version of the call answered it
        for x in answers.get("calls") or []:
            ask_ = x["call"].replace("_V2", "")
            asked[ask_] = asked.get(ask_, False) or not (x.get("error") or x.get("status"))
        failed = sorted({k.split()[0] for k, ok in asked.items() if not ok})
        if failed:
            notes.append(f"No answer from {', '.join(failed)}.")
        out.append(chip("NVIDIA", "gpu", n.get("name"), {"arch": d.get("arch"), "impl": d.get("impl"), "revision": d.get("revision"), "pci_device": n.get("pci_device")}, units, [x for x in notes if x], bool(n.get("mig"))))
    return out


# ---------------------------------------------------------------- whatever this is

def here():
    """This computer's reading."""
    if sys.platform == "darwin" and platform.machine() == "arm64":
        return {"format": "chip-reading/1", "tested": True, "chips": mac()}
    if not sys.platform.startswith("linux"):
        return {"format": "chip-reading/1", "chips": []}
    chips = linux()
    if Path("/dev/nvidiactl").exists():
        got = subprocess.run([sys.executable, str(HERE / "nvidia_probe.py")], capture_output=True, text=True, timeout=60)
        chips += nvidia(json.loads(got.stdout or "{}"))
    return {"format": "chip-reading/1", "chips": chips}


def parse(text):
    """A saved file: a reading, nvidia_probe.py's answers, or Tenstorrent's cluster descriptor, which is YAML."""
    if re.search(r"^harvesting:", text, re.M):
        chips = tenstorrent(text)
        return {"format": "chip-reading/1", "example": bool(re.search(r"^# made-up", text, re.M)), "chips": chips}
    return load(json.loads(text))


def load(raw):
    """A saved reading, or nvidia_probe.py's answers, from this computer or another."""
    if isinstance(raw, dict) and raw.get("format") == "nvidia-probe/1":
        try:
            return {"format": "chip-reading/1", "example": bool(raw.get("example")), "tested": bool(raw.get("tested")), "chips": nvidia(raw)}
        except (TypeError, ValueError, KeyError, AttributeError) as err:
            import forensic
            raise forensic.Refused(f"These answers can't be read: {type(err).__name__}: {err}") from None
    return raw
