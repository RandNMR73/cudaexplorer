// Iterate the logistic map for a fixed number of steps from many starting points.
extern "C" __global__ void curve(float* out, float rate, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    float a = i * 1e-7f, b = a + 0.1f, c = a + 0.2f, d = a + 0.3f;
    for (int r = 0; r < 256; r++) {
        a = a * rate + 0.25f; b = b * rate + 0.5f;
        c = c * rate + 0.75f; d = d * rate + 1.0f;
    }
    out[i] = a + b + c + d;
}
