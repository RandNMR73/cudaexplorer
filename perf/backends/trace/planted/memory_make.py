"""Writes the made-up memory snapshots: python3 perf/backends/trace/planted/memory_make.py

Nothing here was recorded. The shape is what PyTorch's torch.cuda.memory._snapshot() documents and torch/csrc/cuda/memory_snapshot.cpp writes. memory_answers.json was written first.
"""
from __future__ import annotations

import pickle
from pathlib import Path

HERE = Path(__file__).resolve().parent
MiB = 1 << 20


class Card:
    """A small allocator: the segments, their blocks, and the history. Amounts are MiB."""

    def __init__(self):
        self.segments, self.trace, self.now, self.top = {}, [], 1_700_000_000_000_000, 1 << 40

    def note(self, action, size, frames, **more):
        self.now += 1000
        self.trace.append({"action": action, "size": size * MiB, "stream": 0, "time_us": self.now, "compile_context": "N/A", "user_metadata": "", "frames": frames, "pool_id": (0, 0), **more})

    def segment(self, size, frames=()):
        at, self.top = self.top, self.top + (size + 64) * MiB
        self.segments[at] = {"size": size, "blocks": [[at, size, None]]}
        self.note("segment_alloc", size, list(frames), addr=at)
        return at

    def take(self, size, frames):
        """The first free block that is large enough, or a new segment."""
        for s in self.segments.values():
            for i, (at, room, used) in enumerate(s["blocks"]):
                if used is None and room >= size:
                    s["blocks"][i:i + 1] = [[at, size, frames]] + ([[at + size * MiB, room - size, None]] if room > size else [])
                    self.note("alloc", size, frames, addr=at)
                    return at
        self.segment(size, frames)
        return self.take(size, frames)

    def free(self, at):
        for s in self.segments.values():
            for b in s["blocks"]:
                if b[0] == at:
                    self.note("free_requested", b[1], b[2], addr=at)
                    self.note("free_completed", b[1], b[2], addr=at)
                    b[2] = None

    def snapshot(self, drop=0):
        out = []
        for at, s in self.segments.items():
            used = sum(b[1] for b in s["blocks"] if b[2] is not None) * MiB
            out.append({"device": 0, "address": at, "total_size": s["size"] * MiB, "allocated_size": used, "active_size": used, "requested_size": used, "stream": 0, "segment_type": "large", "segment_pool_id": (0, 0),
                        "is_expandable": False, "frames": [], "blocks": [{"address": a, "size": n * MiB, "requested_size": n * MiB if f is not None else 0, "state": "inactive" if f is None else "active_allocated", "frames": f or []}
                                                                         for a, n, f in s["blocks"]]})
        return {"segments": out, "device_traces": [self.trace[drop:]], "allocator_settings": {"PYTORCH_CUDA_ALLOC_CONF": "", "expandable_segments": False}, "external_annotations": [],
                "made_up": "by perf/backends/trace/planted/memory_make.py, not recorded"}


def frames(file, line, name, op="empty_memory_format"):
    """The innermost first, as PyTorch writes them."""
    return [{"filename": "??", "line": 0, "name": f"at::_ops::{op}::call(c10::ArrayRef<c10::SymInt>)"}, {"filename": "/work/lib/python3.12/site-packages/torch/nn/modules/module.py", "line": 1775, "name": "_wrapped_call_impl"},
            {"filename": f"/work/{file}", "line": line, "name": name}, {"filename": "/work/main.py", "line": 3, "name": "<module>"}]


def full():
    c = Card()
    for _ in range(8):
        c.take(512, frames("model.py", 10, "__init__"))
    for _ in range(10):
        c.take(1024, frames("model.py", 20, "forward"))
    c.note("oom", 2048, frames("model.py", 30, "head"), device_free=1024 * MiB)
    return c.snapshot()


def pieces():
    c = Card()
    for _ in range(40):
        c.segment(100)
    got = [c.take(50, frames("cache.py", 5, "fill")) for _ in range(80)]
    for at in got[::2]:
        c.free(at)
    c.note("oom", 500, frames("model.py", 30, "head"), device_free=100 * MiB)
    return c.snapshot()


def grows():
    c, first = Card(), 0
    c.segment(200)
    c.segment(100)
    keeps = list(c.segments)[0]
    for i in range(20):
        if i == 5:
            first = len(c.trace)
        s = c.segments.pop(keeps)                       # the batch goes into the other segment
        at = c.take(100, frames("train.py", 12, "batch"))
        c.segments = {keeps: s, **c.segments}
        c.take(10, frames("train.py", 40, "step", "add_Tensor"))
        c.free(at)
    return c.snapshot(first)


def fine():
    c = Card()
    c.take(3072, frames("model.py", 10, "__init__"))
    for _ in range(30):
        c.free(c.take(1024, frames("model.py", 20, "forward")))
    return c.snapshot()


def files():
    """name -> the file's bytes. One is in the older protocol, which PyTorch's C++ code writes."""
    return {"mem_full.pickle": pickle.dumps(full(), 4), "mem_pieces.pickle": pickle.dumps(pieces(), 2), "mem_grows.pickle": pickle.dumps(grows(), 4), "mem_fine.pickle": pickle.dumps(fine(), 4)}


if __name__ == "__main__":
    for name, data in files().items():
        (HERE / name).write_bytes(data)
