"""Makes a picture brighter: adds 7 to four million whole numbers with the library's own operation."""
import grid
import ttnn

device = ttnn.open_device(device_id=0)
picture, _ = grid.tiles(device, 4096, dtype=ttnn.int32)
for _ in range(3):
    brighter = ttnn.add(picture, 7)
print(ttnn.to_torch(brighter).max())
ttnn.close_device(device)
