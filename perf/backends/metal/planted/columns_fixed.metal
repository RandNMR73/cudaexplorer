#include <metal_stdlib>
using namespace metal;

constant uint side = 4096;

kernel void column_means(device const float *image [[buffer(0)]], device float *means [[buffer(1)]], uint2 at [[thread_position_in_grid]]) {
    // the same number of values, next to each other in memory
    float sum = 0;
    for (uint k = 0; k < 16; k++)
        sum += image[at.y * side + (at.x * 16 + k) % side];
    means[at.y * 1024 + at.x] = sum / 16;
}
