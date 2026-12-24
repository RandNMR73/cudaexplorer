"""Score sentences of different lengths with a compiled model."""
import torch

model = torch.compile(torch.nn.Sequential(torch.nn.Linear(256, 256), torch.nn.GELU(), torch.nn.Linear(256, 1)).cuda(), dynamic=False)
torch._dynamo.config.cache_size_limit = 100
total = 0.0
with torch.no_grad():
    for length in range(8, 40):
        words = torch.rand(length, 256, device="cuda")
        total += model(words).sum()
print(float(total))
