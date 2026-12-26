#include <metal_stdlib>
using namespace metal;

constant uint side = 4096;

kernel void column_means(device const float *image [[buffer(0)]], device float *means [[buffer(1)]], uint2 at [[thread_position_in_grid]]) {
    // each thread adds up a piece of 16 values of a column
    float sum = 0;
    for (uint k = 0; k < 16; k++)
        sum += image[(((at.x * 16 + k) * 61) % side) * side + at.y];
    means[at.y * 1024 + at.x] = sum / 16;
}
