// Add up all entries of a ledger.
extern "C" __global__ void balance(const int* entries, int* total, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    int stride = blockDim.x * gridDim.x;
    for (; i < n; i += stride) atomicAdd(total + (i & 1), entries[i]);
}
