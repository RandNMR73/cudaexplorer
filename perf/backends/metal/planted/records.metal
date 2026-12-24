#include <metal_stdlib>
using namespace metal;

struct Particle { float4 position; float4 velocity; float4 color; float mass; float age; float2 spare; };

kernel void total_mass(device const Particle *particles [[buffer(0)]], device float *out [[buffer(1)]], uint i [[thread_position_in_grid]]) {
    out[i] = particles[i].mass * 0.5f;
}
