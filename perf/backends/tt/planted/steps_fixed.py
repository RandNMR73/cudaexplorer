"""Shrinks a small state 2000 times, a hundred steps at a time."""
import torch
import ttnn

device = ttnn.open_device(device_id=0)
state = ttnn.from_torch(torch.ones(1, 1, 32, 32), dtype=ttnn.bfloat16, layout=ttnn.TILE_LAYOUT, device=device)
for _ in range(20):
    state = ttnn.multiply(state, 0.999**100)
print(ttnn.to_torch(state).mean())
ttnn.close_device(device)
