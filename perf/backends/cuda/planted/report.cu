// Total each customer's orders, one block for a customer; the last customer has most of them.
extern "C" __global__ void totals(float* out, float rate, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    int orders = blockIdx.x == gridDim.x - 1 ? 200000 : 16;
    float sum = i * 1e-6f;
    for (int k = 0; k < orders; k++) sum = sum * rate + 0.5f;
    out[i] = sum;
}
