// Four filters: each sample takes one by its position.
extern "C" __global__ void filter(const float* x, float* y, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    float v = x[i];
    switch (i & 3) {
        case 0:  for (int k = 0; k < 256; k++) v = v * 0.5f + 0.25f; break;
        case 1:  for (int k = 0; k < 256; k++) v = v * 0.75f - 0.125f; break;
        case 2:  for (int k = 0; k < 256; k++) v = v * 0.25f + 0.5f; break;
        default: for (int k = 0; k < 256; k++) v = v * 0.625f - 0.375f; break;
    }
    y[i] = v;
}
