"""Projects 2048 vectors onto 2048 directions."""
import torch
import ttnn

device = ttnn.open_device(device_id=0)
kind = dict(dtype=ttnn.bfloat8_b, layout=ttnn.TILE_LAYOUT, device=device, memory_config=ttnn.L1_MEMORY_CONFIG)
vectors = ttnn.from_torch(torch.randn(1, 1, 2048, 2048), **kind)
directions = ttnn.from_torch(torch.randn(1, 1, 2048, 2048), **kind)
size = device.compute_with_storage_grid_size()
exact = ttnn.WormholeComputeKernelConfig(math_fidelity=ttnn.MathFidelity.HiFi4, packer_l1_acc=True)
for _ in range(3):
    out = ttnn.matmul(vectors, directions, memory_config=ttnn.L1_MEMORY_CONFIG, core_grid=ttnn.CoreGrid(y=size.y, x=size.x), compute_kernel_config=exact)
    print(ttnn.to_torch(out).abs().max())
    ttnn.deallocate(out)
ttnn.close_device(device)
