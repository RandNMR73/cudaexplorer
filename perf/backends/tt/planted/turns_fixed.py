"""Copies 16 tiles a core. Every core reads when it is ready."""
import grid
import ttnn

READ = grid.READ.replace("(0, 1)", "(16, 1)").replace("get_write_ptr(0)", "get_write_ptr(16)")

device = ttnn.open_device(device_id=0)
cores = grid.cores_of(device)
count = 16 * len(cores)
source, target = grid.tiles(device, count)
for _ in range(3):
    grid.run(source, target, cores, grid.even(cores, count), reader=READ)
print(ttnn.to_torch(target).mean())
ttnn.close_device(device)
