// Count the dark and the bright pixels.
extern "C" __global__ void tally(const unsigned char* pixels, unsigned* count, int limit, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i < n) atomicAdd(&count[pixels[i] > limit], 1u);
}
