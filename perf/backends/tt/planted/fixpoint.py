"""Finds where cos(x) = x for a million starting points, by applying cos again and again."""
import grid
import ttnn

STEPS = """
        for (uint32_t k = 0; k < 24; k++) {
            cos_tile(0);
        }
"""

device = ttnn.open_device(device_id=0)
start, end = grid.tiles(device, 1024)
cores = grid.cores_of(device)
kernel = grid.each_tile('#include "api/compute/eltwise_unary/trigonometry.h"', "cos_tile_init();", STEPS)
for _ in range(3):
    grid.run(start, end, cores, grid.even(cores, 1024), compute=kernel)
print(ttnn.to_torch(end).mean())
ttnn.close_device(device)
