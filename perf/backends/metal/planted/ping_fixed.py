"""Finds the largest eigenvalue of a small matrix and stops when it no longer changes."""
import mlx.core as mx

a = mx.random.uniform(shape=(64, 64))
v, last = mx.ones((64,)), 0.0
for step in range(2500):
    v = a @ v
    size = mx.sqrt((v * v).sum())
    v = v / size
    if step % 50 == 49:
        now = size.item()
        if abs(now - last) < -1:
            break
        last = now
print(last)
