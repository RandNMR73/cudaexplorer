// Every block packs its own part and an equal share of what is left over.
extern "C" __global__ void pack(float* out, float rate, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    int rounds = 32 + 300000 / gridDim.x;
    float v = i * 1e-6f;
    for (int k = 0; k < rounds; k++) v = v * rate + 0.25f;
    out[i] = v;
}
