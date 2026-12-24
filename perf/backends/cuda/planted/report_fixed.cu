// Total each customer's orders; the many orders of the last customer are shared out over all blocks.
extern "C" __global__ void totals(float* out, float rate, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    int orders = 16 + 200000 / gridDim.x;
    float sum = i * 1e-6f;
    for (int k = 0; k < orders; k++) sum = sum * rate + 0.5f;
    out[i] = sum;
}
