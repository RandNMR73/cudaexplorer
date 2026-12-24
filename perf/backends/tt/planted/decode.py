"""Keeps the low byte of four million whole numbers on their way out."""
import grid
import ttnn

LOW_BYTE = """
#include "api/dataflow/dataflow_api.h"
void kernel_main() {
    const uint32_t address = get_arg_val<uint32_t>(0), first = get_arg_val<uint32_t>(1), pages = get_arg_val<uint32_t>(2);
    constexpr auto args = TensorAccessorArgs<0>();
    const auto target = TensorAccessor(args, address);
    for (uint32_t i = first; i < first + pages; i++) {
        cb_wait_front(16, 1);
        volatile tt_l1_ptr uint32_t* word = reinterpret_cast<volatile tt_l1_ptr uint32_t*>(get_read_ptr(16));
        for (uint32_t w = 0; w < 1024; w++) {
            word[w] = word[w] & 0xFF;
        }
        noc_async_write_page(i, target, get_read_ptr(16));
        noc_async_writes_flushed();
        cb_pop_front(16, 1);
    }
    noc_async_write_barrier();
}
"""
READ = grid.READ.replace("(0, 1)", "(16, 1)").replace("get_write_ptr(0)", "get_write_ptr(16)")

device = ttnn.open_device(device_id=0)
words, low = grid.tiles(device, 4096, dtype=ttnn.int32, top=1 << 20)
cores = grid.cores_of(device)
for _ in range(3):
    grid.run(words, low, cores, grid.even(cores, 4096), reader=READ, writer=LOW_BYTE)
print(ttnn.to_torch(low).max())
ttnn.close_device(device)
