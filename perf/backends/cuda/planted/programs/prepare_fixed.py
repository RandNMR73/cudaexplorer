"""Normalise batches of readings and total them on the GPU, with the whole step on the GPU."""
import torch

rows = torch.rand(256, 4096).to("cuda")
scale = torch.ones(4096, device="cuda")
total = torch.zeros((), device="cuda")
for step in range(180):
    x = torch.round(rows[:16] * 0.5, decimals=4)
    total += (x * scale).sum()
print(float(total))
