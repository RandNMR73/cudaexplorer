"""Feeds batches to a small model."""
import mlx.core as mx

w = mx.random.normal((256, 256))
total = 0.0
for step in range(60):
    i, j = mx.arange(256)[:, None], mx.arange(256)[None, :]
    batch = ((i * 31 + j * 17 + step) % 97) / 97
    total += float(mx.tanh(batch @ w).sum())
print(total)
