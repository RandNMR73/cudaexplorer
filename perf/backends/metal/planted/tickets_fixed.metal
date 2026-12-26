#include <metal_stdlib>
using namespace metal;

kernel void keep_positive(device const float *in [[buffer(0)]], device float *kept [[buffer(1)]], device atomic_uint *next [[buffer(2)]], uint i [[thread_position_in_grid]]) {
    float v = in[i] - 0.25f;
    uint want = v > 0;
    uint before = simd_prefix_exclusive_sum(want), all = simd_sum(want), first = 0;
    if (simd_is_first())
        first = atomic_fetch_add_explicit(&next[0], all, memory_order_relaxed);
    first = simd_broadcast_first(first);
    if (want)
        kept[(first + before) & 0xfffff] = v;
}
