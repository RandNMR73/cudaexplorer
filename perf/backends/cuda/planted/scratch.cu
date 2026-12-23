// Blend each block's values with their neighbours in a scratch buffer.
extern "C" __global__ void blend(const float* in, float* out, int n) {
    __shared__ float work[12288];
    int t = threadIdx.x, size = blockDim.x;
    int i = blockIdx.x * size + t;
    if (i >= n) return;
    work[t] = in[i];
    __syncthreads();
    float v = 0.0f;
    for (int k = 0; k < 64; k++) v = v * 0.5f + work[(t + k) % size];
    out[i] = v;
}
