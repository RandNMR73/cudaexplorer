// Evaluate a long polynomial at every point.
extern "C" __global__ void poly(const float* x, float* y, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    float v = x[i], a = 1.0f, b = 0.5f, c = 0.25f;
    for (int k = 0; k < 384; k++) { a = a * v + 0.1f; b = b * v + 0.2f; c = c * v + 0.3f; }
    y[i] = a + b + c;
}
