"""Weighs one picture by another: eight million products."""
import torch
import ttnn

device = ttnn.open_device(device_id=0)
kind = dict(dtype=ttnn.bfloat16, layout=ttnn.TILE_LAYOUT, device=device, memory_config=ttnn.DRAM_MEMORY_CONFIG)
picture = ttnn.from_torch(torch.rand(1, 1, 4096, 2048), **kind)
weight = ttnn.from_torch(torch.rand(1, 1, 4096, 2048), **kind)
for _ in range(5):
    out = ttnn.multiply(picture, weight, memory_config=ttnn.DRAM_MEMORY_CONFIG)
    ttnn.deallocate(out)
ttnn.close_device(device)
