"""Works through 1000 tiles of samples, as many on each core."""
import grid
import ttnn

WAVE = """
        for (uint32_t k = 0; k < 8; k++) {
            cos_tile(0);
        }
"""

device = ttnn.open_device(device_id=0)
samples, waves = grid.tiles(device, 1000)
cores = grid.cores_of(device)
work = grid.even(cores, 1000)
kernel = grid.each_tile('#include "api/compute/eltwise_unary/trigonometry.h"', "cos_tile_init();", WAVE)
for _ in range(3):
    grid.run(samples, waves, cores, work, compute=kernel)
print(ttnn.to_torch(waves).mean())
ttnn.close_device(device)
