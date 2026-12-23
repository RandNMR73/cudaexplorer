// Two filters that differ only in their numbers.
extern "C" __global__ void filter(const float* x, float* y, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    float v = x[i], a = (i & 1) ? 0.5f : 0.75f, b = (i & 1) ? 0.25f : -0.125f;
    for (int k = 0; k < 256; k++) v = v * a + b;
    y[i] = v;
}
