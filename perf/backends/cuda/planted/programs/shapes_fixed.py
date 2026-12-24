"""Score sentences of different lengths with a compiled model, each padded to one length."""
import torch

model = torch.compile(torch.nn.Sequential(torch.nn.Linear(256, 256), torch.nn.GELU(), torch.nn.Linear(256, 1)).cuda(), dynamic=False)
total = 0.0
with torch.no_grad():
    for length in range(8, 40):
        words = torch.zeros(40, 256, device="cuda")
        words[:length] = torch.rand(length, 256, device="cuda")
        total += model(words)[:length].sum()
print(float(total))
