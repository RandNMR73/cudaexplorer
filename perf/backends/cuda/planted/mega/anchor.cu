__device__ float turn(float v, int steps) {
  for (int i = 0; i < steps; i++) v = v * 0.999f + 0.001f;
  return v;
}

// Every block in the grid meets here. A gate counts up for ever, so the same buffer serves one launch after another.
__device__ void meet(int* gate) {
  __syncthreads();
  if (threadIdx.x == 0) {
    int turn = atomicAdd(gate, 1) / gridDim.x;
    while (*(volatile int*)gate < (turn + 1) * (int)gridDim.x) {}
  }
  __syncthreads();
}

__global__ void anchor(const float* in, float* out, int* gate) {
  int me = blockIdx.x * blockDim.x + threadIdx.x;
  float v = in[me];
  meet(gate);
  {
    __mark__("first");
    v = turn(v, 5000);
  }
  {
    __mark__("second");
    v = turn(v, blockIdx.x == 9 ? 60000 : 5000);
  }
  out[me] = v;
}
