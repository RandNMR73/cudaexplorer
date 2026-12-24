"""Scores 1536 inputs against 3072 classes."""
import torch
import ttnn

device = ttnn.open_device(device_id=0)
kind = dict(dtype=ttnn.bfloat8_b, layout=ttnn.TILE_LAYOUT, device=device, memory_config=ttnn.L1_MEMORY_CONFIG)
inputs = ttnn.from_torch(torch.randn(1, 1, 1536, 1536), **kind)
classes = ttnn.from_torch(torch.randn(1, 1, 1536, 3072), **kind)
size = device.compute_with_storage_grid_size()
good = ttnn.WormholeComputeKernelConfig(math_fidelity=ttnn.MathFidelity.HiFi2, packer_l1_acc=True)
for _ in range(3):
    scores = ttnn.matmul(inputs, classes, memory_config=ttnn.L1_MEMORY_CONFIG, core_grid=ttnn.CoreGrid(y=size.y, x=size.x), compute_kernel_config=good)
    print(ttnn.to_torch(scores).abs().max())
    ttnn.deallocate(scores)
ttnn.close_device(device)
