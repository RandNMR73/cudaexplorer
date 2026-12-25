// Blur each block's tile a few times. Made to compare the slots view with a card: float, integer and slow arithmetic, shared memory, barriers, and little device memory.
extern "C" __global__ void blend(const float* in, float* out, int n) {
    __shared__ float tile[256];
    int t = threadIdx.x, i = blockIdx.x * blockDim.x + t;
    if (i >= n) return;
    float v = in[i];
    unsigned h = i;
    for (int round = 0; round < 6; round++) {
        tile[t] = v;
        __syncthreads();
        v = 0.5f * v + 0.25f * (tile[(t + 255) & 255] + tile[(t + 1) & 255]);
        for (int k = 0; k < 64; k++) v = v * 0.9f + 0.1f;
        for (int k = 0; k < 8; k++) h = (h ^ (h >> 3)) + t;
        v *= rsqrtf(1.0f + v * v);
        __syncthreads();
    }
    out[i] = v + (h & 1);
}
