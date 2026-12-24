#include <metal_stdlib>
using namespace metal;

kernel void count_votes(device const uint *votes [[buffer(0)]], device atomic_uint *counts [[buffer(1)]], uint i [[thread_position_in_grid]]) {
    for (uint k = 0; k < 4; k++)
        atomic_fetch_add_explicit(&counts[(votes[i] >> k) & 7], 1, memory_order_relaxed);
}
