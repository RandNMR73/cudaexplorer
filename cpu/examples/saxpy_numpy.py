# saxpy in NumPy: a handful of bytecode instructions, and the loop runs in NumPy's compiled code.
# The buffers are array.array. np.frombuffer looks at the same memory without copying.
#@ n = 4096
#@ a = 2.5
#@ x: f32[n]
#@ out y: f32[n]
#@ flops = 2*n
import numpy as np


def kernel(n, a, x, y):
    y = np.frombuffer(y, np.float32)
    y += np.float32(a) * np.frombuffer(x, np.float32)


def reference(n, a, x, y):
    for i in range(n):
        y[i] = a * x[i] + y[i]
