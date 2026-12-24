// Relax every cell toward its target, frame by frame.
extern "C" __global__ void settle(const float* target, float* out, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    float goal = target[i], v = 0.0f;
    for (int frame = 0; frame < 256; frame++) {
        v += (goal - v) * 0.1f;
        __syncthreads();
    }
    out[i] = v;
}
