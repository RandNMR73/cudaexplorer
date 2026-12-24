"""Step a wave on a grid and keep its energy after each step."""
import cupy as cp
import numpy as np

u = np.random.rand(8192, 8192).astype(np.float32)
energy = []
for step in range(15):
    g = cp.asarray(u)
    g = g + 0.1 * (cp.roll(g, 1, axis=0) - g)
    u = cp.asnumpy(g)
    energy.append(float(g.sum()))
print(energy[-1])
