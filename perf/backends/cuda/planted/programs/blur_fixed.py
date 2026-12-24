"""Blur a signal many times with a Numba kernel."""
import numpy as np
from numba import cuda


@cuda.jit
def blur(a, b):
    i = cuda.grid(1)
    if 0 < i < a.size - 1:
        b[i] = 0.25 * a[i - 1] + 0.5 * a[i] + 0.25 * a[i + 1]


a = np.random.rand(1 << 26).astype(np.float32)
a, b = cuda.to_device(a), cuda.to_device(np.zeros_like(a))
for step in range(10):
    blur[1 << 18, 256](a, b)
    a, b = b, a
print(float(a.copy_to_host()[5]))
