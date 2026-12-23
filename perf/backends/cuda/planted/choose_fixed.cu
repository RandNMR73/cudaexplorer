// Four filters that differ only in their numbers.
extern "C" __global__ void filter(const float* x, float* y, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    int which = i & 3;
    float a = which == 0 ? 0.5f : which == 1 ? 0.75f : which == 2 ? 0.25f : 0.625f;
    float b = which == 0 ? 0.25f : which == 1 ? -0.125f : which == 2 ? 0.5f : -0.375f;
    float v = x[i];
    for (int k = 0; k < 256; k++) v = v * a + b;
    y[i] = v;
}
