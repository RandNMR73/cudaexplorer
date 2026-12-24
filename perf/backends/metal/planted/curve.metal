#include <metal_stdlib>
using namespace metal;

kernel void curve(device const float *x [[buffer(0)]], device float *y [[buffer(1)]], uint i [[thread_position_in_grid]]) {
    float2 p = float2(x[i], 1 - x[i]);
    for (uint k = 0; k < 200; k++)
        p = float2(p.x * 0.8f - p.y * 0.6f, p.x * 0.6f + p.y * 0.8f);
    y[i] = p.x + p.y;
}
