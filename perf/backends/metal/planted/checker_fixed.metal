#include <metal_stdlib>
using namespace metal;

kernel void shade(device const float *in [[buffer(0)]], device float *out [[buffer(1)]], uint i [[thread_position_in_grid]]) {
    float v = in[i];
    if ((i / 32) & 1) {
        for (uint k = 0; k < 200; k++)
            v = v * v + 0.1f - v;
    } else {
        for (uint k = 0; k < 200; k++)
            v = fma(v, 0.99f, 0.01f) * v;
    }
    out[i] = v;
}
