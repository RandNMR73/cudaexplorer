#include <metal_stdlib>
using namespace metal;

kernel void hash(device uint *out [[buffer(0)]], uint i [[thread_position_in_grid]]) {
    uint h = i;
    for (uint k = 0; k < 256; k++) {
        h ^= h << 13;
        h ^= h >> 17;
        h ^= h << 5;
    }
    out[i] = h;
}
