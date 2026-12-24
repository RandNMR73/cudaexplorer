// Count how many values fall in each of eight bins.
extern "C" __global__ void histogram(const unsigned* values, unsigned* bins, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i < n) atomicAdd(&bins[values[i] & 7], 1u);
}
