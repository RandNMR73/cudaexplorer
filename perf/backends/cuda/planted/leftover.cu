// Every block packs its own part, and the first one also handles everything left over.
extern "C" __global__ void pack(float* out, float rate, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    int rounds = blockIdx.x == 0 ? 300000 : 32;
    float v = i * 1e-6f;
    for (int k = 0; k < rounds; k++) v = v * rate + 0.25f;
    out[i] = v;
}
