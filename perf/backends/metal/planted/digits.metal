#include <metal_stdlib>
using namespace metal;

kernel void digit_sum(device uint *out [[buffer(0)]], constant uint &base [[buffer(1)]], uint i [[thread_position_in_grid]]) {
    uint sum = 0;
    for (uint k = 0; k < 16; k++) {
        uint left = i * 4001u + k * 7919u;
        while (left > 9) {
            sum += left % (base | 1);
            left /= 10 + (base >> 31);
        }
    }
    out[i] = sum;
}
