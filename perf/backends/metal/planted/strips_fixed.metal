#include <metal_stdlib>
using namespace metal;

// small groups, so that every core gets some of the rows
[[max_total_threads_per_threadgroup(32)]]
kernel void row_peaks(device const float *image [[buffer(0)]], device float *peaks [[buffer(1)]], uint row [[thread_position_in_grid]]) {
    float peak = 0;
    for (uint x = 0; x < 4096; x++) {
        float v = image[(row & 63) * 64 + (x & 63)];
        v = v * v * 0.5f + v * 0.25f + 0.125f;
        v = v * v * 0.5f + v * 0.25f + 0.125f;
        peak = max(peak, v + float(x) * 1e-9f);
    }
    peaks[row] = peak;
}
