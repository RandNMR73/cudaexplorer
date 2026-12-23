"""Copies a table of 1024 tiles to L1, 64 bytes after 64 bytes."""
import grid
import ttnn

COPY = """
#include "api/dataflow/dataflow_api.h"
void kernel_main() {
    const uint32_t address = get_arg_val<uint32_t>(0), first = get_arg_val<uint32_t>(1), pages = get_arg_val<uint32_t>(2);
    constexpr auto args = TensorAccessorArgs<0>();
    const auto table = TensorAccessor(args, address);
    for (uint32_t i = first; i < first + pages; i++) {
        cb_reserve_back(16, 1);
        const uint32_t to = get_write_ptr(16);
        for (uint32_t at = 0; at < 2048; at += 64) {
            noc_async_read(table.get_noc_addr(i, at), to + at, 64);
            noc_async_read_barrier();
        }
        cb_push_back(16, 1);
    }
}
"""

device = ttnn.open_device(device_id=0)
table, _ = grid.tiles(device, 1024)
_, near = grid.tiles(device, 1024, memory=ttnn.L1_MEMORY_CONFIG)
cores = grid.cores_of(device)
for _ in range(3):
    grid.run(table, near, cores, grid.even(cores, 1024), reader=COPY)
print(ttnn.to_torch(near).mean())
ttnn.close_device(device)
