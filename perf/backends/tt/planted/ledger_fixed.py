"""Adds up 256 entries of a ledger, all at once, eight times over."""
import torch
import ttnn

device = ttnn.open_device(device_id=0)
entries = ttnn.from_torch(torch.rand(1, 256, 32, 32), dtype=ttnn.bfloat16, layout=ttnn.TILE_LAYOUT, device=device)
for _ in range(8):
    total = ttnn.sum(entries, dim=1, keepdim=True)
print(ttnn.to_torch(total).mean())
ttnn.close_device(device)
