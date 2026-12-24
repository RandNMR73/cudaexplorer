// Add up all entries of a ledger.
extern "C" __global__ void balance(const int* entries, int* total, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    int stride = blockDim.x * gridDim.x;
    int sum[2] = {0, 0};
    for (; i < n; i += stride) sum[i & 1] += entries[i];
    __shared__ int part[2];
    if (threadIdx.x < 2) part[threadIdx.x] = 0;
    __syncthreads();
    atomicAdd(&part[0], sum[0]);
    atomicAdd(&part[1], sum[1]);
    __syncthreads();
    if (threadIdx.x < 2) atomicAdd(total + threadIdx.x, part[threadIdx.x]);
}
