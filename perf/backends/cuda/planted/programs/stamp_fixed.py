"""Stamp every frame with the time, read in the program."""
import time

import torch

frame = torch.zeros(1024, 1024, device="cuda")
stamps = []
for i in range(5000):
    stamps.append(time.time_ns())
    frame = frame * 0.9 + i
print(float(frame.sum()), len(stamps))
