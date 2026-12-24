#include <metal_stdlib>
using namespace metal;

static float bend(float x) {
    return sin(x) * 2.0f;
}

kernel void mixed(device float *y [[buffer(0)]], device const uint *next [[buffer(1)]], constant uint &n [[buffer(2)]], device atomic_uint *hits [[buffer(3)]],
                  threadgroup float *near [[threadgroup(0)]], uint i [[thread_position_in_grid]], uint l [[thread_index_in_threadgroup]]) {
    float s = 0;
    uint at = i;
    near[l & 7] = float(i);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    for (uint k = 0; k < next[i] % 50; k++) {
        s += y[at] * bend(s);
        if (s > 3)
            s = sqrt(s) / float(k + 3);
        at = next[at % n];
    }
    atomic_fetch_add_explicit(&hits[at & 15], 1, memory_order_relaxed);
    y[i] = s + near[(l + 1) & 7];
}
