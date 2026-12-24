"""Normalise batches of readings and total them on the GPU."""
import torch

rows = torch.rand(256, 4096)
scale = torch.ones(4096, device="cuda")
total = torch.zeros((), device="cuda")
for step in range(180):
    batch = [[round(v * 0.5, 4) for v in row] for row in rows[:16].tolist()]
    x = torch.tensor(batch).to("cuda")
    total += (x * scale).sum()
print(float(total))
