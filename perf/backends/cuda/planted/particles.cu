// Scale the mass of every particle.
struct Particle { float position[3], velocity[3], mass, charge, spin[8]; };
extern "C" __global__ void weigh(const Particle* p, float* out, float g, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i < n) out[i] = p[i].mass * g;
}
