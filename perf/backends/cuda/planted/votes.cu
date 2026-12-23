// Count the values above a limit.
extern "C" __global__ void tally(const float* x, unsigned* count, float limit, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i < n) atomicAdd(count, x[i] > limit ? 1u : 0u);
}
