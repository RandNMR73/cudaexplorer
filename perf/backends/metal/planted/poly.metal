#include <metal_stdlib>
using namespace metal;

kernel void poly(device const float *x [[buffer(0)]], device float *y [[buffer(1)]], uint i [[thread_position_in_grid]]) {
    float v = x[i], r = 0.5f;
    for (uint k = 0; k < 256; k++)
        r = fma(r, v, 0.25f);
    y[i] = r;
}
