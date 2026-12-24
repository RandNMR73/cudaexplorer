#include <metal_stdlib>
using namespace metal;

kernel void smooth(device const float *in [[buffer(0)]], device float *out [[buffer(1)]], uint i [[thread_position_in_grid]]) {
    float v = in[i];
    for (uint step = 0; step < 64; step++) {
        v = v * 0.75f + 0.125f;
        threadgroup_barrier(mem_flags::mem_threadgroup);
    }
    out[i] = v;
}
