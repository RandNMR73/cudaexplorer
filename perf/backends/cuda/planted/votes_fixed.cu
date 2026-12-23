// Count the dark and the bright pixels, adding up inside each block first.
extern "C" __global__ void tally(const unsigned char* pixels, unsigned* count, int limit, int n) {
    __shared__ unsigned part[256];
    int t = threadIdx.x, i = blockIdx.x * blockDim.x + t;
    part[t] = i < n && pixels[i] > limit;
    __syncthreads();
    for (int s = blockDim.x / 2; s > 0; s /= 2) {
        if (t < s) part[t] += part[t + s];
        __syncthreads();
    }
    if (t == 0) { atomicAdd(&count[1], part[0]); atomicAdd(&count[0], blockDim.x - part[0]); }
}
