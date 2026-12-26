"""Feeds batches to a small model."""
import mlx.core as mx

w = mx.random.normal((256, 256))
total = 0.0
for step in range(60):
    batch = [[((i * 31 + j * 17 + step) % 97) / 97 for j in range(256)] for i in range(256)]
    total += float(mx.tanh(mx.array(batch) @ w).sum())
print(total)
