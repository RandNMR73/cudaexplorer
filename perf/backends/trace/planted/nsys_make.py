"""Writes the made-up Nsight Systems exports: python3 perf/backends/trace/planted/nsys_make.py

Nothing here was recorded. The tables and columns are those of the SQLite schema in Nsight Systems' documentation (v2026.6), only the ones that are read, plus the enums it documents.
nsys_answers.json was written first.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
TABLES = """
CREATE TABLE StringIds (id INTEGER NOT NULL PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE META_DATA_EXPORT (name TEXT NOT NULL, value TEXT);
CREATE TABLE PROCESSES (globalPid INTEGER, pid INTEGER, name TEXT);
CREATE TABLE ThreadNames (nameId INTEGER NOT NULL, priority INTEGER, globalTid INTEGER);
CREATE TABLE TARGET_INFO_GPU (vmId INTEGER NOT NULL, id INTEGER NOT NULL, name TEXT);
CREATE TABLE TARGET_INFO_CUDA_DEVICE (gpuId INTEGER, cudaId INTEGER NOT NULL, pid INTEGER NOT NULL, uuid TEXT, numaId INTEGER);
CREATE TABLE TARGET_INFO_SESSION_START_TIME (utcEpochNs INTEGER, utcTime TEXT, localTime TEXT);
CREATE TABLE CUPTI_ACTIVITY_KIND_KERNEL (start INTEGER NOT NULL, end INTEGER NOT NULL, deviceId INTEGER NOT NULL, contextId INTEGER NOT NULL, streamId INTEGER NOT NULL, correlationId INTEGER, globalPid INTEGER, demangledName INTEGER NOT NULL,
  shortName INTEGER NOT NULL, gridX INTEGER NOT NULL, gridY INTEGER NOT NULL, gridZ INTEGER NOT NULL, blockX INTEGER NOT NULL, blockY INTEGER NOT NULL, blockZ INTEGER NOT NULL);
CREATE TABLE CUPTI_ACTIVITY_KIND_MEMCPY (start INTEGER NOT NULL, end INTEGER NOT NULL, deviceId INTEGER NOT NULL, contextId INTEGER NOT NULL, streamId INTEGER NOT NULL, correlationId INTEGER, globalPid INTEGER, bytes INTEGER NOT NULL,
  copyKind INTEGER NOT NULL, srcKind INTEGER, dstKind INTEGER);
CREATE TABLE CUPTI_ACTIVITY_KIND_RUNTIME (start INTEGER NOT NULL, end INTEGER NOT NULL, eventClass INTEGER NOT NULL, globalTid INTEGER, correlationId INTEGER, nameId INTEGER NOT NULL, returnValue INTEGER NOT NULL, callchainId INTEGER);
CREATE TABLE NVTX_EVENTS (start INTEGER NOT NULL, end INTEGER, eventType INTEGER NOT NULL, text TEXT, globalTid INTEGER, endGlobalTid INTEGER, textId INTEGER, domainId INTEGER);
CREATE TABLE OSRT_API (start INTEGER NOT NULL, end INTEGER NOT NULL, eventClass INTEGER NOT NULL, globalTid INTEGER, nameId INTEGER NOT NULL, returnValue INTEGER NOT NULL, nestingLevel INTEGER);
CREATE TABLE TARGET_INFO_GPU_METRICS (typeId INTEGER NOT NULL, sourceId INTEGER NOT NULL, typeName TEXT NOT NULL, metricId INTEGER NOT NULL, metricName TEXT NOT NULL);
CREATE TABLE GPU_METRICS (rawTimestamp INTEGER NOT NULL, timestamp INTEGER NOT NULL, typeId INTEGER NOT NULL, metricId INTEGER NOT NULL, value REAL);
"""


def ns(ms):
    return round(ms * 1_000_000)


class Export:
    """Times are milliseconds here and nanoseconds in the file."""

    def __init__(self, path=":memory:"):
        self.db, self.names, self.link = sqlite3.connect(str(path)), {}, {}
        self.db.executescript(TABLES)
        self.db.execute("INSERT INTO META_DATA_EXPORT VALUES ('made_up', 'by perf/backends/trace/planted/nsys_make.py, not recorded')")
        self.db.execute("INSERT INTO TARGET_INFO_SESSION_START_TIME VALUES (1700000000000000000, NULL, NULL)")

    def word(self, text):
        if text not in self.names:
            self.names[text] = len(self.names) + 1
            self.db.execute("INSERT INTO StringIds VALUES (?, ?)", (self.names[text], text))
        return self.names[text]

    def add(self, table, **row):
        self.db.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))

    def process(self, pid, gpu, thread="python3"):
        self.add("PROCESSES", globalPid=pid << 24, pid=pid, name="python3")
        self.add("ThreadNames", nameId=self.word(thread), globalTid=pid << 24 | pid)
        self.add("TARGET_INFO_GPU", vmId=0, id=gpu, name="Made-up GPU")
        self.add("TARGET_INFO_CUDA_DEVICE", gpuId=gpu, cudaId=0, pid=pid)

    def call(self, pid, name, a, b):
        self.link[pid] = self.link.get(pid, 0) + 1
        self.add("CUPTI_ACTIVITY_KIND_RUNTIME", start=ns(a), end=ns(b), eventClass=0, globalTid=pid << 24 | pid, correlationId=self.link[pid], nameId=self.word(name), returnValue=0)
        return self.link[pid]

    def kernel(self, pid, call, a, b, name="void scale<float>(float *, int)"):
        self.add("CUPTI_ACTIVITY_KIND_KERNEL", start=ns(a), end=ns(b), deviceId=0, contextId=1, streamId=7, correlationId=self.call(pid, "cudaLaunchKernel_v7000", *call), globalPid=pid << 24,
                 demangledName=self.word(name), shortName=self.word("scale"), gridX=64, gridY=1, gridZ=1, blockX=256, blockY=1, blockZ=1)

    def range(self, pid, name, a, b, kind=59):
        self.add("NVTX_EVENTS", start=ns(a), end=ns(b), eventType=kind, text=None, textId=self.word(name), globalTid=pid << 24 | pid, domainId=0)


def host(path=":memory:", reads=30, prepares=50):
    t = Export(path)
    t.process(100, 0)
    step = prepares + 50
    for i in range(5):
        a = i * step
        t.range(100, f"step {i}", a, a + step)
        t.range(100, "prepare batch", a, a + prepares)
        t.add("OSRT_API", start=ns(a), end=ns(a + reads), eventClass=27, globalTid=100 << 24 | 100, nameId=t.word("read"), returnValue=1, nestingLevel=0)
        t.kernel(100, (a + prepares, a + prepares + 0.1), a + prepares + 0.1, a + prepares + 40.1)
        t.call(100, "cudaDeviceSynchronize_v3020", a + prepares + 0.1, a + prepares + 40.1)
        for ms in range(step):
            for gpu in (0, 1):
                t.add("GPU_METRICS", rawTimestamp=0, timestamp=ns(a + ms + 0.5), typeId=0x1000000 | gpu, metricId=2, value=80.0 if not gpu and prepares + 0.1 <= ms + 0.5 < prepares + 40.1 else 0.0)
    for gpu in (0, 1):
        t.add("TARGET_INFO_GPU_METRICS", typeId=0x1000000 | gpu, sourceId=1, typeName="GPU Metrics", metricId=2, metricName="SMs Active [Throughput %]")
    return t


def copy(path=":memory:", takes=60, call="cudaMemcpy_v3020", kind=0):
    t = Export(path)
    t.process(100, 0)
    for i in range(5):
        a = i * (40 + takes)
        t.range(100, f"step {i}", a, a + 40 + takes)
        link = t.call(100, call, a, a + takes)
        t.add("CUPTI_ACTIVITY_KIND_MEMCPY", start=ns(a + 0.05), end=ns(a + takes), deviceId=0, contextId=1, streamId=7, correlationId=link, globalPid=100 << 24, bytes=600_000_000, copyKind=1, srcKind=kind, dstKind=2)
        t.kernel(100, (a + takes, a + takes + 0.01), a + takes + 0.01, a + takes + 40)
    return t


def two(path=":memory:"):
    t = Export(path)
    t.process(200, 3)
    t.process(300, 5)
    for i in range(10):
        a = i * 10
        t.call(200, "cudaGetDevice", a, a)                      # so that both processes use the same numbers
        t.kernel(200, (a, a + 0.1), a + 0.1, a + 8.1)
        t.call(300, "cudaMalloc_v3020", a, a + 7.9)
        t.kernel(300, (a + 7.9, a + 8), a + 8, a + 10)
    return t


def files():
    """name -> what makes it at a path."""
    return {"nsys_host.sqlite": host, "nsys_host_fixed.sqlite": lambda p=":memory:": host(p, 3, 23), "nsys_copy.sqlite": copy, "nsys_copy_fixed.sqlite": lambda p=":memory:": copy(p, 6, "cudaMemcpyAsync_v3020", 1), "nsys_two.sqlite": two}


if __name__ == "__main__":
    for name, make in files().items():
        (HERE / name).unlink(missing_ok=True)
        db = make(HERE / name).db
        db.commit()
        db.execute("VACUUM")
        db.close()
