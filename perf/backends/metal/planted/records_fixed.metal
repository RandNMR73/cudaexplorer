#include <metal_stdlib>
using namespace metal;

kernel void total_mass(device const float *mass [[buffer(0)]], device float *out [[buffer(1)]], uint i [[thread_position_in_grid]]) {
    out[i] = mass[i] * 0.5f;
}
