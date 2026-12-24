#include <metal_stdlib>
using namespace metal;

kernel void keep_positive(device const float *in [[buffer(0)]], device float *kept [[buffer(1)]], device atomic_uint *next [[buffer(2)]], uint i [[thread_position_in_grid]]) {
    float v = in[i] - 0.25f;
    if (v > 0) {
        uint at = atomic_fetch_add_explicit(&next[0], 1, memory_order_relaxed);
        kept[at & 0xfffff] = v;
    }
}
