#include <metal_stdlib>
using namespace metal;

static uint scramble(uint x) {
    x ^= x >> 16; x *= 0x45d9f3bu; x ^= x >> 16; x *= 0x45d9f3bu; return x ^ (x >> 16);
}

kernel void march(device float *depth [[buffer(0)]], uint i [[thread_position_in_grid]]) {
    // each ray takes between 1 and 256 steps
    uint steps = 1 + (scramble(i / 32) & 255);
    float t = float(i & 1023) * 0.001f;
    for (uint k = 0; k < steps; k++)
        t = t * 0.999f + 0.001f * t * t;
    depth[i] = t;
}
