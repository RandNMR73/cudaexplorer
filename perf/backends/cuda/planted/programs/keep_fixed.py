import os

import torch

x = torch.randn(2048, 2048, device="cuda")
for step in range(60):
    x = torch.tanh(x @ x / 2048)
    if step % 20 != 19:
        continue
    with open("/tmp/state.pt", "wb") as f:
        torch.save(x, f)
        f.flush()
        os.fsync(f.fileno())
print(float(x.sum()))
