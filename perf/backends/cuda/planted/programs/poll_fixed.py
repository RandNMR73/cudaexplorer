import threading
import time

import torch

ready = []


def produce():
    for i in range(80):
        time.sleep(0.005)
        while ready:
            time.sleep(0.001)
        ready.append(torch.full((512, 512), float(i)))


threading.Thread(target=produce, daemon=True).start()
w = torch.randn(512, 512, device="cuda")
for _ in range(80):
    while not ready:
        time.sleep(0.001)
    y = ready.pop().to("cuda") @ w
print(float(y.sum()))
