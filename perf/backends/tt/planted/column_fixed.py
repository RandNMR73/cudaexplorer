"""Copies one column of a table that is stored column by column. A column is 1024 tiles and there are 24 of them."""
import grid
import ttnn

ROWS, WIDTH = 1024, 24
COLUMN = """
#include "api/dataflow/dataflow_api.h"
void kernel_main() {
    const uint32_t address = get_arg_val<uint32_t>(0), first = get_arg_val<uint32_t>(1), rows = get_arg_val<uint32_t>(2);
    constexpr auto args = TensorAccessorArgs<0>();
    const auto table = TensorAccessor(args, address);
    for (uint32_t row = first; row < first + rows; row++) {
        cb_reserve_back(16, 1);
        noc_async_read_page(row, table, get_write_ptr(16));
        noc_async_read_barrier();
        cb_push_back(16, 1);
    }
}
"""

device = ttnn.open_device(device_id=0)
table, _ = grid.tiles(device, ROWS * WIDTH)
_, column = grid.tiles(device, ROWS, memory=ttnn.L1_MEMORY_CONFIG)
cores = grid.cores_of(device)
for _ in range(5):
    grid.run(table, column, cores, grid.even(cores, ROWS), reader=COLUMN)
print(ttnn.to_torch(column).mean())
ttnn.close_device(device)
