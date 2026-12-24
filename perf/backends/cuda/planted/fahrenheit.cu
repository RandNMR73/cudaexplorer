// Convert temperatures, smoothing each a few times.
extern "C" __global__ void convert(const float* celsius, float* out, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    float t = celsius[i];
    for (int k = 0; k < 16; k++) t = t * 9.0 / 5.0 + 32.0;
    out[i] = t;
}
