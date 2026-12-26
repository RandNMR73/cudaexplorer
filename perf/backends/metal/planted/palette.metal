#include <metal_stdlib>
using namespace metal;

constant uint colors = 16384;

kernel void paint(device const float4 *palette [[buffer(0)]], device float4 *image [[buffer(1)]], uint2 at [[thread_position_in_grid]], uint2 size [[threads_per_grid]]) {
    float4 c = 0;
    uint key = at.y * size.x + at.x;
    for (uint layer = 0; layer < 32; layer++) {
        key = (key ^ (key >> 15)) * 2246822519u + layer;
        c += palette[(key >> 9) % colors];
    }
    image[at.y * size.x + at.x] = c;
}
