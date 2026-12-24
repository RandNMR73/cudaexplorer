// Every block in the grid meets here. A gate counts up for ever, so the same buffer serves one launch after another.
__device__ void meet(int* gate) {
  __syncthreads();
  if (threadIdx.x == 0) {
    int turn = atomicAdd(gate, 1) / gridDim.x;
    while (*(volatile int*)gate < (turn + 1) * (int)gridDim.x) {}
  }
  __syncthreads();
}

__global__ void press(const float* in, const float4* table, float* out, int* gate, int n) {
  int me = blockIdx.x * blockDim.x + threadIdx.x;
  float v = in[me];
  {
    __mark__("warm");
    for (int i = 0; i < 3000; i++) v = v * 0.5f + 1.0f;
  }
  meet(gate);
  {
    __mark__("gather");
    unsigned at = me * 2654435761u;
    for (int i = 0; i < 1500; i++) {
      at = at * 1664525u + 1013904223u;
      v += table[(at >> 8) % 4096u].x;
    }
  }
  meet(gate + 1);
  {
    __mark__("seal");
    for (int i = 0; i < 3000; i++) v = v * 0.5f + 1.0f;
  }
  out[me] = v;
}
