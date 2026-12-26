#include <metal_stdlib>
using namespace metal;

kernel void wrap(device uint *out [[buffer(0)]], constant uint &n [[buffer(1)]], uint i [[thread_position_in_grid]]) {
    uint at = i, sum = 0;
    uint mask = n - 1;      // n is a power of two
    for (uint k = 0; k < 64; k++) {
        at = (at * 5 + 12345) & mask;
        sum ^= at;
    }
    out[i] = sum;
}
