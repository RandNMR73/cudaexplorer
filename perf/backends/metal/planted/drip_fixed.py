"""Smooths a short signal many times over."""
import mlx.core as mx

x = mx.random.uniform(shape=(4096,))
for step in range(3000):
    x = x * 0.99 + mx.roll(x, 1) * 0.01
    if step % 100 == 99:
        mx.eval(x)
print(float(x.sum()))
