"""Smooth a large field in steps, and look at it on the CPU at the end."""
import torch

field = torch.rand(16384, 8192).to("cuda")
for step in range(48):
    field = field * 0.99 + 0.005
print(float(field[0, 0]))
