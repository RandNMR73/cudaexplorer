"""Makes a picture brighter: adds 7 to four million whole numbers on their way through."""
import grid
import ttnn

BRIGHTER = """
#include "api/dataflow/dataflow_api.h"
void kernel_main() {
    const uint32_t address = get_arg_val<uint32_t>(0), first = get_arg_val<uint32_t>(1), pages = get_arg_val<uint32_t>(2);
    constexpr auto args = TensorAccessorArgs<0>();
    const auto source = TensorAccessor(args, address);
    for (uint32_t i = first; i < first + pages; i++) {
        cb_reserve_back(16, 1);
        noc_async_read_page(i, source, get_write_ptr(16));
        noc_async_read_barrier();
        volatile tt_l1_ptr uint32_t* pixel = reinterpret_cast<volatile tt_l1_ptr uint32_t*>(get_write_ptr(16));
        for (uint32_t p = 0; p < 1024; p++) {
            pixel[p] = pixel[p] + 7;
        }
        cb_push_back(16, 1);
    }
}
"""

device = ttnn.open_device(device_id=0)
picture, brighter = grid.tiles(device, 4096, dtype=ttnn.int32)
cores = grid.cores_of(device)
for _ in range(3):
    grid.run(picture, brighter, cores, grid.even(cores, 4096), reader=BRIGHTER)
print(ttnn.to_torch(brighter).max())
ttnn.close_device(device)
