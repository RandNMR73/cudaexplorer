// Count how many values fall in each of eight bins, first within a block and then for the whole grid.
extern "C" __global__ void histogram(const unsigned* values, unsigned* bins, int n) {
    __shared__ unsigned local[8];
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (threadIdx.x < 8) local[threadIdx.x] = 0;
    __syncthreads();
    if (i < n) atomicAdd(&local[values[i] & 7], 1u);
    __syncthreads();
    if (threadIdx.x < 8) atomicAdd(&bins[threadIdx.x], local[threadIdx.x]);
}
