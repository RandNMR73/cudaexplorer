"""Squares numbers in place of a log: each core adds its block after the core before it has added its own."""
import grid
import ttnn

ORDERED = """
#include "api/dataflow/dataflow_api.h"
void kernel_main() {
    const uint32_t address = get_arg_val<uint32_t>(0), first = get_arg_val<uint32_t>(1), pages = get_arg_val<uint32_t>(2);
    const uint32_t mine = get_arg_val<uint32_t>(3), next_x = get_arg_val<uint32_t>(4), next_y = get_arg_val<uint32_t>(5), last = get_arg_val<uint32_t>(6);
    constexpr auto args = TensorAccessorArgs<0>();
    const auto source = TensorAccessor(args, address);
    volatile tt_l1_ptr uint32_t* turn = reinterpret_cast<volatile tt_l1_ptr uint32_t*>(get_semaphore(0));
    if (mine) {
        noc_semaphore_wait(turn, 1);
        noc_semaphore_set(turn, 0);
    }
    for (uint32_t i = first; i < first + pages; i++) {
        cb_reserve_back(0, 1);
        noc_async_read_page(i, source, get_write_ptr(0));
        noc_async_read_barrier();
        cb_push_back(0, 1);
    }
    if (!last) {
        noc_semaphore_inc(get_noc_addr(next_x, next_y, get_semaphore(0)), 1);
        noc_async_atomic_barrier();
    }
}
"""

device = ttnn.open_device(device_id=0)
source, target = grid.tiles(device, 2048)
cores = grid.cores_of(device)
at = [device.worker_core_from_logical_core(c) for c in cores]
turn = ttnn.SemaphoreDescriptor(id=0, core_ranges=ttnn.CoreRangeSet([ttnn.CoreRange(c, c) for c in cores]), initial_value=0)
kernel = grid.each_tile('#include "api/compute/compute_kernel_api.h"', "square_tile_init();", "square_tile(0);")


def order(i):
    after = at[(i + 1) % len(at)]
    return [i, after.x, after.y, int(i == len(at) - 1)]


for _ in range(3):
    grid.run(source, target, cores, grid.even(cores, 2048), reader=ORDERED, compute=kernel, reader_more=order, semaphores=[turn])
print(ttnn.to_torch(target).mean())
ttnn.close_device(device)
