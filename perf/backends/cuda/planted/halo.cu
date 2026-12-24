// Smooth each block's tile a few times through a scratch buffer.
extern "C" __global__ void smooth(const float* in, float* out, int n) {
    __shared__ float tile[12000];
    int t = threadIdx.x, size = blockDim.x;
    int i = blockIdx.x * size + t;
    if (i >= n) return;
    tile[t] = in[i];
    float v = tile[t];
    for (int k = 0; k < 64; k++) { v = tile[t] * 0.5f + v * 0.25f; tile[t] = v; }
    out[i] = v;
}
