"""Squares numbers in place of a log. Each block has a place of its own, so the cores need no order."""
import grid
import ttnn

device = ttnn.open_device(device_id=0)
source, target = grid.tiles(device, 2048)
cores = grid.cores_of(device)
kernel = grid.each_tile('#include "api/compute/compute_kernel_api.h"', "square_tile_init();", "square_tile(0);")
for _ in range(3):
    grid.run(source, target, cores, grid.even(cores, 2048), compute=kernel)
print(ttnn.to_torch(target).mean())
ttnn.close_device(device)
