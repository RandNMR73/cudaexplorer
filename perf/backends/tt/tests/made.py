"""Writes device logs in tt-metal v0.84.0's format with numbers chosen by a test. Nothing here came from a chip."""
import json
import sqlite3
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


def memory(path, programs, numbered=True, pages=True, size=1499136, grid=(2, 2)):
    """TT-NN's memory report, with the tables and node types a report of 2026 has: [{"op", "run", "tensors": [(address, bytes a core, cores or None, role)], "buffers": [(address, bytes, cores)] or None}].

    No buffers means a launch from the program cache, which records none. Without `numbered` the operations carry no program number."""
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE devices (device_id int, num_y_cores int, num_x_cores int, num_y_compute_cores int, num_x_compute_cores int, worker_l1_size int, l1_num_banks int, l1_bank_size int,
            address_at_first_l1_bank int, address_at_first_l1_cb_buffer int, rank int NOT NULL DEFAULT 0);
        CREATE TABLE operations (operation_id int, name text, duration float, rank int NOT NULL DEFAULT 0);
        CREATE TABLE tensors (tensor_id int, shape text, dtype text, layout text, memory_config text, device_id int, address int, buffer_type int, rank int NOT NULL DEFAULT 0);
        CREATE TABLE input_tensors (operation_id int, input_index int, tensor_id int, rank int NOT NULL DEFAULT 0);
        CREATE TABLE output_tensors (operation_id int, output_index int, tensor_id int, rank int NOT NULL DEFAULT 0);
        CREATE TABLE buffers (operation_id int, device_id int, address int, max_size_per_bank int, buffer_type int, buffer_layout int, rank int NOT NULL DEFAULT 0);
        CREATE TABLE buffer_pages (operation_id int, device_id int, address int, core_y int, core_x int, bank_id int, page_index int, page_address int, page_size int, buffer_type int, rank int NOT NULL DEFAULT 0);
        CREATE TABLE captured_graph (operation_id int, captured_graph text, rank int NOT NULL DEFAULT 0);""")
    if numbered:
        con.execute("CREATE TABLE operation_executions (execution_id int, operation_id int, device_id int, physical_device_id int, runtime_id int, global_call_count int, command_queue_id int, rank int NOT NULL DEFAULT 0)")

    def put(table, *values):
        con.execute(f"INSERT INTO {table} VALUES ({','.join('?' * len(values))}, 0)", values)
    put("devices", 0, grid[1], grid[0], grid[1], grid[0], size, grid[0] * grid[1], size - 100_000 - 32_768, 100_000, 100_000)
    known = {}
    for op, p in enumerate(programs, 1):
        put("operations", op, "ttnn." + p["op"].lower(), 0.1)
        if numbered:
            put("operation_executions", op, op, 0, 0, op, p["run"], 0)
        for address, n, cores, role in p["tensors"]:
            put("buffers", op, 0, address, n, 1, 0)
            if address not in known:
                known[address] = len(known) + 1
                where = "INTERLEAVED" if cores is None else "HEIGHT_SHARDED, grid={" + ", ".join(f"[(x={x},y={y}) - (x={x},y={y})]" for x, y in cores) + "}"
                put("tensors", known[address], "Shape([1, 1, 32, 64])", "DataType.BFLOAT16", "Layout.TILE", f"MemoryConfig({where})", 0, address, 1)
            put(f"{role}_tensors", op, 0, known[address]) if role else None
            for x, y in (cores or [(x, y) for x in range(grid[0]) for y in range(grid[1])]) if pages else []:
                for i in range(n // 2048):
                    put("buffer_pages", op, 0, address, y, x, 0, i, address + i * 2048, 2048, 1)
        nodes = [{"node_type": "capture_start", "params": {}}, {"node_type": "function_start", "params": {"name": "ttnn::" + p["op"].lower()}}, {"node_type": "function_start", "params": {"name": p["op"]}},
                 {"node_type": "circular_buffer_deallocate_all", "params": {"device_id": "0"}}]
        for address, n, cores in p["buffers"] or []:
            nodes.append({"node_type": "circular_buffer_allocate", "params": {"address": str(address), "size": str(n), "globally_allocated": "0", "device_id": "0", "core_range_set": "{" + ", ".join(f"[(x={x},y={y}) - (x={x},y={y})]" for x, y in cores) + "}"}})
        put("captured_graph", op, json.dumps([{"id": i} | n for i, n in enumerate(nodes + [{"node_type": "function_end", "params": {}}, {"node_type": "function_end", "params": {}}, {"node_type": "capture_end", "params": {}}])]))
    con.commit()
    con.close()
    return path
