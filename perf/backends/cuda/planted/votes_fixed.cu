// Count the values above a limit: once for each block, then for the grid.
extern "C" __global__ void tally(const float* x, unsigned* count, float limit, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    int here = __syncthreads_count(i < n && x[i] > limit);
    if (threadIdx.x == 0) atomicAdd(count, (unsigned)here);
}
