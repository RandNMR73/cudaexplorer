// March rays through a volume; every eighth ray starts inside it and takes many more steps.
extern "C" __global__ void march(float* out, float step, int n) {
    int t = threadIdx.x;
    int i = blockIdx.x * blockDim.x + ((t & 31) * 8 + (t >> 5) % 8);
    if (i >= n) return;
    int steps = (i & 7) == 0 ? 1024 : 16;
    float x = i * 1e-6f, y = 0.5f;
    for (int s = 0; s < steps; s++) { x = x * step + y; y = y * step + 0.125f; }
    out[i] = x + y;
}
