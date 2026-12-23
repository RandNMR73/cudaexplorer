// Brighten one channel of an image that keeps each channel in an array of its own.
extern "C" __global__ void brightness(const float* channel3, float* out, float gain, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i < n) out[i] = channel3[i] * gain;
}
