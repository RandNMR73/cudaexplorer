#include <metal_stdlib>
using namespace metal;

kernel void chunk_energy(device const float *signal [[buffer(0)]], device float *energy [[buffer(1)]],
                         uint i [[thread_position_in_grid]], uint threads [[threads_per_grid]]) {
    // 16384 pieces of 256 turns of work, shared by however many threads there are
    uint pieces = 16384 / threads;
    float sum = 0;
    for (uint p = 0; p < pieces; p++) {
        float v = signal[i * pieces + p];
        for (uint k = 0; k < 256; k++)
            v = v * 0.998f + 0.001f * v * v;
        sum += v;
    }
    energy[i] = sum;
}
