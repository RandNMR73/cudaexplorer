// Brighten one channel of an image kept as records of sixteen channels.
struct Pixel { float channel[16]; };
extern "C" __global__ void brightness(const Pixel* image, float* out, float gain, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i < n) out[i] = image[i].channel[3] * gain;
}
