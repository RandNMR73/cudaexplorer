// Every block in the grid meets here. A gate counts up for ever, so the same buffer serves one launch after another.
__device__ void meet(int* gate) {
  __syncthreads();
  if (threadIdx.x == 0) {
    int turn = atomicAdd(gate, 1) / gridDim.x;
    while (*(volatile int*)gate < (turn + 1) * (int)gridDim.x) {}
  }
  __syncthreads();
}

__global__ void relay(const float* in, float* out, int* gate) {
  int me = blockIdx.x * blockDim.x + threadIdx.x;
  float v = in[me];
  for (int lap = 0; lap < 6; lap++) {
    int steps = blockIdx.x == (unsigned)(7 * lap) % gridDim.x ? 50000 : 2500;
    {
      __mark__("run");
      for (int i = 0; i < steps; i++) v = fmaf(v, 0.75f, 0.25f);
    }
    {
      __mark__("handover");
      meet(gate + lap);
    }
  }
  out[me] = v;
}
