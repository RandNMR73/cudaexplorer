"""Works out the wave of 512 tiles of samples on four cores."""
import grid
import ttnn

WAVE = """
        for (uint32_t k = 0; k < 16; k++) {
            sin_tile(0);
        }
"""

device = ttnn.open_device(device_id=0)
samples, waves = grid.tiles(device, 512)
cores = grid.cores_of(device)[:4]
kernel = grid.each_tile('#include "api/compute/eltwise_unary/trigonometry.h"', "sin_tile_init();", WAVE)
for _ in range(3):
    grid.run(samples, waves, cores, grid.even(cores, 512), compute=kernel)
print(ttnn.to_torch(waves).mean())
ttnn.close_device(device)
