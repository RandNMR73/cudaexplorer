"""Smooths the lower half of a square table. Row i has i + 1 tiles, and each core gets two rows."""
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
starts = [i * (i + 1) // 2 for i in range(0, rows + 1, 2)]
work = [(a, b - a) for a, b in zip(starts, starts[1:])]
kernel = grid.each_tile('#include "api/compute/eltwise_unary/trigonometry.h"', "sin_tile_init();", SMOOTH)
for _ in range(3):
    grid.run(table, smooth, cores, work, compute=kernel)
print(ttnn.to_torch(smooth).mean())
ttnn.close_device(device)
