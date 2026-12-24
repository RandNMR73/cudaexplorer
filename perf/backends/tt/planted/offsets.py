"""Moves four million points by an offset each."""
import torch
import ttnn

device = ttnn.open_device(device_id=0)
kind = dict(dtype=ttnn.bfloat16, layout=ttnn.TILE_LAYOUT, device=device, memory_config=ttnn.DRAM_MEMORY_CONFIG)
points = ttnn.from_torch(torch.rand(1, 1, 2048, 2048), **kind)
offsets = ttnn.from_torch(torch.rand(1, 1, 2048, 2048), **kind)
for _ in range(5):
    moved = ttnn.add(points, offsets, memory_config=ttnn.DRAM_MEMORY_CONFIG)
    print(ttnn.to_torch(moved).mean())
    ttnn.deallocate(moved)
ttnn.close_device(device)
