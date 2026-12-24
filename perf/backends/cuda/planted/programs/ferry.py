"""Smooth a large field in steps, looking at it on the CPU after each one."""
import torch

field = torch.rand(16384, 8192)
for step in range(12):
    on_gpu = field.to("cuda")
    on_gpu = on_gpu * 0.99 + 0.005
    field = on_gpu.cpu()
print(float(field[0, 0]))
