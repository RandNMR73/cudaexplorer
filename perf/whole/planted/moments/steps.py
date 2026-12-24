"""300 training steps. One in 60 reads a fresh 64 MB, all first touches. The loop gives the step's number."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "labels"))
import perf_label as perf  # noqa: E402


def forward(n):
    x = 1.0
    for i in range(n):
        x = x * 1.0000001 + i
    return x


total = 0.0
for i in perf.steps("train", range(300)):
    with perf.region("forward"):
        total += forward(30000)
    if i % 60 == 59:
        fresh = bytearray(64 << 20)
        for at in range(0, len(fresh), 4096):
            fresh[at] = 1
        total += len(fresh)
        del fresh
    perf.value("loss", 1 / (i + 1))
print(total)
