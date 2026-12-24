"""Writes device logs in tt-metal v0.84.0's format with numbers chosen by a test. Nothing here came from a chip."""
import json
from pathlib import Path

HEAD = "PCIe slot, core_x, core_y, RISC processor type, timer_id, time[cycles since reset], data, run host ID, trace id, trace id counter, zone name, type, source line, source file, meta data"
RISCS = ("BRISC", "NCRISC", "TRISC_0", "TRISC_1", "TRISC_2")


class Log:
    def __init__(self, folder, arch="wormhole_b0", mhz=1000, cores=64):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.rows = [f"ARCH: {arch}, CHIP_FREQ[MHz]: {mhz}, Max Compute Cores: {cores}", HEAD]

    def row(self, xy, risc, marker, time, data, run, name, kind, line=0, file="", meta=""):
        self.rows.append(f"0,{xy[0]},{xy[1]},{risc},{marker},{time},{data},{run},,,{name},{kind},{line},{file},{meta}")

    def zone(self, xy, risc, name, start, end, run, **k):
        self.row(xy, risc, 100, start, 0, run, name, "ZONE_START", **k)
        self.row(xy, risc, 101, end, 0, run, name, "ZONE_END", **k)

    def core(self, xy, start, end, run=1, fw=50, compute=True, free=None, front=None, back=None, counters=None, riscs=RISCS):
        """One core: its firmware from `start - fw`, its kernels from start to end, and what the waits and counters read."""
        for risc in riscs:
            self.zone(xy, risc, f"{risc.split('_')[0]}-FW", start - fw, (free or end) + fw, run)
            if compute or not risc.startswith("TRISC"):
                self.zone(xy, risc, f"{risc.split('_')[0]}-KERNEL", start, end, run)
        if front is not None:
            self.row(xy, "TRISC_0", 200, end, front, run, "CB-COMPUTE-WAIT-FRONT", "ZONE_TOTAL")
        if back is not None:
            self.row(xy, "TRISC_2", 201, end, back, run, "CB-COMPUTE-RESERVE-BACK", "ZONE_TOTAL")
        for name, value in (counters or {}).items():
            meta = json.dumps({"counter type": name, "ref cnt": end - start, "value": value, "neo": 0}).replace(",", ";")
            self.row(xy, "BRISC", 9090, end + fw, 0, run, "PERF", "TS_DATA", meta=meta)

    def save(self):
        (self.folder / "profile_log_device.csv").write_text("\n".join(self.rows) + "\n", encoding="utf-8")
        return self.folder / "profile_log_device.csv"


def event(kind, src, t, dst=None, size=0, proc="NCRISC", noc=0, run=1):
    e = {"run_host_id": run, "op_name": "Made", "proc": proc, "noc": f"NOC_{noc}", "vc": 1, "src_device_id": 0, "sx": src[0], "sy": src[1], "num_bytes": size, "type": kind, "timestamp": t}
    return e | ({"dx": dst[0], "dy": dst[1]} if dst else {})


def trace(folder, events, run=1, op="Made"):
    (Path(folder) / f"noc_trace_dev0_{op}_ID{run}.json").write_text(json.dumps(events), encoding="utf-8")


def names(folder, rows):
    """tt-metal's own report, as far as names go: [(run, operation)]."""
    text = "GLOBAL CALL COUNT,METAL TRACE ID,METAL TRACE REPLAY SESSION ID,DEVICE ID,DEVICE ARCH,OP NAME,CORE COUNT,AVAILABLE WORKER CORE COUNT\n"
    (Path(folder) / "cpp_device_perf_report.csv").write_text(text + "".join(f"{r},,,0,wormhole_b0,{n},4,64\n" for r, n in rows), encoding="utf-8")
