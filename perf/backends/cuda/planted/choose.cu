// Two filters: even samples take one, odd samples the other.
extern "C" __global__ void filter(const float* x, float* y, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    float v = x[i];
    if (i & 1) { for (int k = 0; k < 256; k++) v = v * 0.5f + 0.25f; }
    else       { for (int k = 0; k < 256; k++) v = v * 0.75f - 0.125f; }
    y[i] = v;
}
