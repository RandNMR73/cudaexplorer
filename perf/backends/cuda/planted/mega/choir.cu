// Every block in the grid meets here. A gate counts up for ever, so the same buffer serves one launch after another.
__device__ void meet(int* gate) {
  __syncthreads();
  if (threadIdx.x == 0) {
    int turn = atomicAdd(gate, 1) / gridDim.x;
    while (*(volatile int*)gate < (turn + 1) * (int)gridDim.x) {}
  }
  __syncthreads();
}

__global__ void choir(const float* in, float* out, int* gate) {
  int me = blockIdx.x * blockDim.x + threadIdx.x;
  float a = in[me], b = a + 1, c = a + 2, d = a + 3;
  for (int verse = 0; verse < 3; verse++) {
    {
      __mark__("sing");
      for (int i = 0; i < 12000; i++) {
        a = fmaf(a, 0.5f, 1.0f);
        b = fmaf(b, 0.5f, 2.0f);
        c = fmaf(c, 0.5f, 3.0f);
        d = fmaf(d, 0.5f, 4.0f);
      }
    }
    meet(gate + verse);
  }
  out[me] = a + b + c + d;
}
