#include <metal_stdlib>
using namespace metal;

kernel void refine(device float *out [[buffer(0)]], uint i [[thread_position_in_grid]]) {
    // a small part of the work needs far more turns than the rest
    uint turns = (i / 32) % 1024 == 0 ? 40000 : 4;
    float v = float(i) * 1e-6f;
    for (uint k = 0; k < turns; k++)
        v = v * 0.9999f + 0.0001f;
    out[i] = v;
}
