#include <metal_stdlib>
using namespace metal;

struct Cell { float4 v[4]; };

kernel void gather(device const Cell *cells [[buffer(0)]], device float *out [[buffer(1)]], constant uint &n [[buffer(2)]], uint i [[thread_position_in_grid]]) {
    float sum = 0;
    for (uint k = 0; k < 8; k++)
        sum += cells[((i * 8 + k) * 2654435761u) % n].v[0].x;
    out[i] = sum;
}
