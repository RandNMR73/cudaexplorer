"""Runs three kernels on a set of Tensix cores with ttnn.generic_op: the part every program here would otherwise repeat."""
import ttnn

TILE = {ttnn.bfloat16: 2048, ttnn.int32: 4096, ttnn.uint32: 4096}

# One page at a time from an interleaved tensor into buffer 0
READ = """
#include "api/dataflow/dataflow_api.h"
void kernel_main() {
    const uint32_t address = get_arg_val<uint32_t>(0), first = get_arg_val<uint32_t>(1), pages = get_arg_val<uint32_t>(2);
    constexpr auto args = TensorAccessorArgs<0>();
    const auto source = TensorAccessor(args, address);
    for (uint32_t i = first; i < first + pages; i++) {
        cb_reserve_back(0, 1);
        noc_async_read_page(i, source, get_write_ptr(0));
        noc_async_read_barrier();
        cb_push_back(0, 1);
    }
}
"""

# One page at a time from buffer 16 to an interleaved tensor
WRITE = """
#include "api/dataflow/dataflow_api.h"
void kernel_main() {
    const uint32_t address = get_arg_val<uint32_t>(0), first = get_arg_val<uint32_t>(1), pages = get_arg_val<uint32_t>(2);
    constexpr auto args = TensorAccessorArgs<0>();
    const auto target = TensorAccessor(args, address);
    for (uint32_t i = first; i < first + pages; i++) {
        cb_wait_front(16, 1);
        noc_async_write_page(i, target, get_read_ptr(16));
        noc_async_writes_flushed();
        cb_pop_front(16, 1);
    }
    noc_async_write_barrier();
}
"""


def each_tile(include, start, body):
    """A compute kernel that takes a tile from buffer 0, runs `body` on it in the vector unit, and puts it in buffer 16."""
    return f"""
#include <cstdint>
#include "api/compute/common.h"
#include "api/compute/tile_move_copy.h"
#include "api/compute/eltwise_unary/eltwise_unary.h"
{include}
void kernel_main() {{
    const uint32_t tiles = get_arg_val<uint32_t>(0);
    compute_kernel_hw_startup(tt::CBIndex::c_0, tt::CBIndex::c_16);
    copy_init(tt::CBIndex::c_0);
    {start}
    for (uint32_t i = 0; i < tiles; i++) {{
        tile_regs_acquire();
        cb_wait_front(tt::CBIndex::c_0, 1);
        copy_tile(tt::CBIndex::c_0, 0, 0);
        {body}
        tile_regs_commit();
        tile_regs_wait();
        cb_reserve_back(tt::CBIndex::c_16, 1);
        pack_tile(0, tt::CBIndex::c_16);
        cb_pop_front(tt::CBIndex::c_0, 1);
        tile_regs_release();
        cb_push_back(tt::CBIndex::c_16, 1);
    }}
}}
"""


def cores_of(device):
    size = device.compute_with_storage_grid_size()
    return [ttnn.CoreCoord(x, y) for y in range(size.y) for x in range(size.x)]


def even(cores, tiles):
    """[(first, count)] for each core, no two counts more than one apart."""
    ends = [tiles * (i + 1) // len(cores) for i in range(len(cores))]
    return [(a, b - a) for a, b in zip([0, *ends], ends)]


def run(source, target, cores, work, reader=READ, compute=None, writer=WRITE, reader_more=None, depth=4, semaphores=()):
    """`work` is each core's (first page, pages); `reader_more` gives each core's extra reader arguments."""
    where = ttnn.CoreRangeSet([ttnn.CoreRange(c, c) for c in cores])
    size, into = TILE[source.dtype], 16 if compute is None else 0
    r_args, w_args, c_args = ttnn.RuntimeArgs(), ttnn.RuntimeArgs(), ttnn.RuntimeArgs()
    for i, (c, (first, pages)) in enumerate(zip(cores, work)):
        r_args[c.x][c.y] = [source.buffer_address(), first, pages, *(reader_more(i) if reader_more else [])]
        w_args[c.x][c.y] = [target.buffer_address(), first, pages]
        c_args[c.x][c.y] = [pages]

    def kernel(code, args, config, compiled=()):
        return ttnn.KernelDescriptor(kernel_source=code, source_type=ttnn.KernelDescriptor.SourceType.SOURCE_CODE, core_ranges=where,
                                     compile_time_args=list(compiled), runtime_args=args, config=config)

    def buffer(index):
        return ttnn.CBDescriptor(total_size=depth * size, core_ranges=where,
                                 format_descriptors=[ttnn.CBFormatDescriptor(buffer_index=index, data_format=source.dtype, page_size=size)])
    kernels = [kernel(reader, r_args, ttnn.ReaderConfigDescriptor(), ttnn.TensorAccessorArgs(source).get_compile_time_args()),
               kernel(writer, w_args, ttnn.WriterConfigDescriptor(), ttnn.TensorAccessorArgs(target).get_compile_time_args())]
    if compute:
        kernels.append(kernel(compute, c_args, ttnn.ComputeConfigDescriptor(fp32_dest_acc_en=size == 4096)))
    program = ttnn.ProgramDescriptor(kernels=kernels, semaphores=list(semaphores), cbs=[buffer(16)] if into == 16 else [buffer(0), buffer(16)])
    return ttnn.generic_op([source, target], program)


def tiles(device, count, dtype=ttnn.bfloat16, memory=ttnn.DRAM_MEMORY_CONFIG, top=100):
    """A row of `count` tiles of numbers, and an empty one of the same shape."""
    import torch
    shape = [1, 1, 32, 32 * count]
    data = torch.randint(0, top, shape, dtype=torch.int32) if dtype != ttnn.bfloat16 else torch.rand(shape, dtype=torch.bfloat16)
    return (ttnn.from_torch(data, dtype=dtype, layout=ttnn.TILE_LAYOUT, device=device, memory_config=memory),
            ttnn.allocate_tensor_on_device(ttnn.Shape(shape), dtype, ttnn.TILE_LAYOUT, device, memory))
