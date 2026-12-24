"""Smooths the lower half of a square table. Row i has i + 1 tiles, and each core gets as many tiles as the next."""
import grid
import ttnn

SMOOTH = """
        for (uint32_t k = 0; k < 8; k++) {
            sin_tile(0);
        }
"""

device = ttnn.open_device(device_id=0)
cores = grid.cores_of(device)
rows = 2 * len(cores)
total = rows * (rows + 1) // 2
table, smooth = grid.tiles(device, total)
work = grid.even(cores, total)
kernel = grid.each_tile('#include "api/compute/eltwise_unary/trigonometry.h"', "sin_tile_init();", SMOOTH)
for _ in range(3):
    grid.run(table, smooth, cores, work, compute=kernel)
print(ttnn.to_torch(smooth).mean())
ttnn.close_device(device)
