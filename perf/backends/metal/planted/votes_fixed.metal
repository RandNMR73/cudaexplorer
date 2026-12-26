#include <metal_stdlib>
using namespace metal;

kernel void count_votes(device const uint *votes [[buffer(0)]], device atomic_uint *counts [[buffer(1)]], uint i [[thread_position_in_grid]],
                        uint lane [[thread_index_in_simdgroup]]) {
    // each SIMD group counts its own votes first, and adds them once
    for (uint b = 0; b < 8; b++) {
        uint mine = 0;
        for (uint k = 0; k < 4; k++)
            mine += ((votes[i] >> k) & 7) == b;
        uint all = simd_sum(mine);
        if (lane == 0)
            atomic_fetch_add_explicit(&counts[b], all, memory_order_relaxed);
    }
}
