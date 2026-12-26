"""What the links of a machine can do, from what nvidia-smi and ibstat printed (job/capture.sh keeps it in a folder `topology`). It is what the makers state, not a measurement."""
from __future__ import annotations

import re
import statistics
from pathlib import Path

PCIE = {1: 0.25e9, 2: 0.5e9, 3: 0.985e9, 4: 1.969e9, 5: 3.938e9, 6: 7.563e9}         # bytes a second for each lane, one way, after the line code


def text(folder, name) -> str:
    try:
        return (Path(folder) / f"{name}.txt").read_text(encoding="utf-8", errors="replace")[:1_000_000]
    except OSError:
        return ""


def nvlink(said) -> float | None:
    """All the links of one GPU together, one way: the usual GPU of the machine."""
    per, gpu = {}, None
    for row in said.splitlines():
        m = re.match(r"\s*GPU (\d+):", row)
        if m:
            gpu = int(m[1])
        m = re.match(r"\s*Link \d+:\s*([\d.]+) GB/s", row)
        if m and gpu is not None:
            per[gpu] = per.get(gpu, 0.0) + float(m[1]) * 1e9
    return statistics.median(per.values()) if per else None


def pcie(said) -> float | None:
    """The slowest GPU's own connection at its best: generation and width from the csv of capture.sh. At rest a GPU shows a lower generation than it uses."""
    got = []
    for row in said.splitlines()[1:]:
        x = [w.strip() for w in row.split(",")]
        if len(x) >= 6 and x[3].isdigit() and x[4].isdigit() and int(x[3]) in PCIE:
            got.append(PCIE[int(x[3])] * int(x[4]))
    return min(got) if got else None


def between(topo) -> set:
    """How the GPUs reach each other in nvidia-smi topo -m: NV4, PIX, PXB, PHB, NODE, SYS."""
    out = set()
    for row in topo.splitlines():
        m = re.match(r"\s*GPU\d+\s+(.*)", row)
        if m:
            cells = m[1].split()
            n = len(re.findall(r"^\s*GPU\d+\s", topo, re.M))
            out |= {c for c in cells[:n] if re.fullmatch(r"NV\d+|PIX|PXB|PHB|NODE|SYS", c)}
    return out


def limits(folder) -> dict:
    """{"inside a machine": {bytes_per_second, kind, source}, "between machines": ...}. What can't be told is left out."""
    out, ways = {}, between(text(folder, "topo"))
    nv, pc = nvlink(text(folder, "nvlink")), pcie(text(folder, "pcie"))
    if ways and all(w.startswith("NV") for w in ways) and nv:
        out["inside a machine"] = {"bytes_per_second": nv, "kind": "NVLink", "source": "documented: nvidia-smi nvlink -s, all links of one GPU, one way"}
    elif ways and not any(w.startswith("NV") for w in ways) and pc:
        out["inside a machine"] = {"bytes_per_second": pc, "kind": "PCIe", "source": "documented: the generation and width nvidia-smi reports, one way"}
    rates = [float(x) for x in re.findall(r"^\s*Rate:\s*(\d+)", text(folder, "ib"), re.M)]
    if rates:
        out["between machines"] = {"bytes_per_second": sum(rates) / 8 * 1e9, "kind": "InfiniBand", "source": "documented: ibstat, all ports of the machine, one way"}
    return out
