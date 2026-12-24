"""Advance a field in many small steps while a thread keeps a running summary of old readings."""
import threading

import torch

readings, summary = list(range(20000)), []


def summarise(done):
    while not done.is_set():
        summary.append(sum(v * v % 7 for v in readings))


done = threading.Event()
worker = threading.Thread(target=summarise, args=(done,), daemon=True)
worker.start()
field = torch.rand(512, 512, device="cuda")
for step in range(3000):
    field = field * 0.99 + 0.01
    if step % 2 == 0:
        torch.cuda.synchronize()
done.set()
worker.join()
print(float(field.sum()))
