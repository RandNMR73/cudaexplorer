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

__global__ void kiln(const float* in, float* out, int* gate) {
  int me = blockIdx.x * blockDim.x + threadIdx.x;
  float v = in[me];
  {
    __mark__("mix");
    v = turn(v, 4000);
  }
  meet(gate);
  {
    __mark__("bake");
    v = turn(v, 40000);
  }
  meet(gate + 1);
  {
    __mark__("cool");
    v = turn(v, 4000);
  }
  out[me] = v;
}
