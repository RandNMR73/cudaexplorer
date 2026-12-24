// Scale the mass of every particle, with the masses in an array of their own.
extern "C" __global__ void weigh(const float* mass, float* out, float g, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i < n) out[i] = mass[i] * g;
}
