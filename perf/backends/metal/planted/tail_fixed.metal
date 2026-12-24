#include <metal_stdlib>
using namespace metal;

kernel void settle(device const float *in [[buffer(0)]], device float *out [[buffer(1)]], constant uint &n [[buffer(2)]], uint i [[thread_position_in_grid]]) {
    float v = in[i];
    uint turns = 8;
    if ((i / 32) % (n / 2048) == 0)
        turns = 30000;
    while (turns--)
        v = v * v * 0.5f + 0.25f;
    out[i] = v;
}
