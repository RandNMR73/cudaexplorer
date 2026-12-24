"""Adds up 256 entries of a ledger, one after another, eight times over."""
import torch
import ttnn

device = ttnn.open_device(device_id=0)
kind = dict(dtype=ttnn.bfloat16, layout=ttnn.TILE_LAYOUT, device=device)
entries = [ttnn.from_torch(torch.rand(1, 1, 32, 32), **kind) for _ in range(256)]
for _ in range(8):
    total = ttnn.from_torch(torch.zeros(1, 1, 32, 32), **kind)
    for entry in entries:
        total = ttnn.add(total, entry)
print(ttnn.to_torch(total).mean())
ttnn.close_device(device)
