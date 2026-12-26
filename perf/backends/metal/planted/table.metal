#include <metal_stdlib>
using namespace metal;

constant uint entries = 65536;

kernel void look_up(device const uint *table [[buffer(0)]], device uint *out [[buffer(1)]], uint i [[thread_position_in_grid]]) {
    uint at = i * 40503u, sum = 0;
    for (uint k = 0; k < 64; k++) {
        at = at * 1664525u + 1013904223u;
        sum += table[(at >> 8) & (entries - 1)];
    }
    out[i] = sum;
}
