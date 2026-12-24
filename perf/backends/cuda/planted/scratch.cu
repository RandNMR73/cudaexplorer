// Each row of 32 threads follows one trail through a table and keeps the steps in a scratch buffer.
extern "C" __global__ void walk(const int* next, int* out, int n) {
    __shared__ int steps[12288];
    int t = threadIdx.x, i = blockIdx.x * blockDim.x + t;
    if (i >= n) return;
    int at = i / 32 * 32;
    for (int k = 0; k < 32; k++) at = next[at];
    steps[t] = at;
    __syncthreads();
    out[i] = steps[t ^ 1];
}
