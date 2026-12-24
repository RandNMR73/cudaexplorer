"""Stamp every frame with the time, asked from the system's own tool."""
import subprocess

import torch

frame = torch.zeros(1024, 1024, device="cuda")
stamps = []
for i in range(5000):
    stamps.append(subprocess.run(["date", "+%s%N"], capture_output=True).stdout)
    frame = frame * 0.9 + i
print(float(frame.sum()), len(stamps))
