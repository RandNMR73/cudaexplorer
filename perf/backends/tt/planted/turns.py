"""Copies 16 tiles a core. The cores of a row take turns, a tile each, so that no two read at once."""
import grid
import ttnn

TURNS = """
#include "api/dataflow/dataflow_api.h"
void kernel_main() {
    const uint32_t address = get_arg_val<uint32_t>(0), first = get_arg_val<uint32_t>(1), pages = get_arg_val<uint32_t>(2);
    const uint32_t start = get_arg_val<uint32_t>(3), next_x = get_arg_val<uint32_t>(4), next_y = get_arg_val<uint32_t>(5);
    constexpr auto args = TensorAccessorArgs<0>();
    const auto source = TensorAccessor(args, address);
    volatile tt_l1_ptr uint32_t* turn = reinterpret_cast<volatile tt_l1_ptr uint32_t*>(get_semaphore(0));
    const uint64_t after = get_noc_addr(next_x, next_y, get_semaphore(0));
    for (uint32_t k = 0; k < pages; k++) {
        if (!(start && k == 0)) {
            noc_semaphore_wait_min(turn, start ? k : k + 1);
        }
        cb_reserve_back(16, 1);
        noc_async_read_page(first + k, source, get_write_ptr(16));
        noc_async_read_barrier();
        cb_push_back(16, 1);
        noc_semaphore_inc(after, 1);
    }
    noc_async_atomic_barrier();
}
"""

device = ttnn.open_device(device_id=0)
size = device.compute_with_storage_grid_size()
cores = grid.cores_of(device)
count = 16 * len(cores)
source, target = grid.tiles(device, count)
where = ttnn.CoreRangeSet([ttnn.CoreRange(c, c) for c in cores])
turn = ttnn.SemaphoreDescriptor(id=0, core_ranges=where, initial_value=0)


def order(i):
    x, y = i % size.x, i // size.x
    after = device.worker_core_from_logical_core(ttnn.CoreCoord((x + 1) % size.x, y))
    return [int(x == 0), after.x, after.y]


for _ in range(3):
    grid.run(source, target, cores, grid.even(cores, count), reader=TURNS, reader_more=order, semaphores=[turn])
print(ttnn.to_torch(target).mean())
ttnn.close_device(device)
