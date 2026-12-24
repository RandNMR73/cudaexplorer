// Apply a gain a few times over.
extern "C" __global__ void amplify(const float* x, float* y, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    float v = x[i];
    for (int k = 0; k < 32; k++) v = v * 1.0001f + 0.1f;
    y[i] = v;
}
