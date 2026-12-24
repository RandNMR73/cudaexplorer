"""Keeps the low byte of four million whole numbers with the library's own operation."""
import grid
import ttnn

device = ttnn.open_device(device_id=0)
words, _ = grid.tiles(device, 4096, dtype=ttnn.int32, top=1 << 20)
for _ in range(3):
    low = ttnn.bitwise_and(words, 0xFF)
print(ttnn.to_torch(low).max())
ttnn.close_device(device)
