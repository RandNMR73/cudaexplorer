#include <cstdio>
#include <vector>

__global__ void add(float* x, float v, int n) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i < n) for (int k = 0; k < 100; k++) x[i] += v;
}

int main() {
  const int n = 1 << 14;
  float* x;
  cudaMalloc(&x, n * sizeof(float));
  cudaMemset(x, 0, n * sizeof(float));
  for (int step = 0; step < 1000; step++) {
    add<<<n / 256, 256>>>(x, 0.5f, n);
    cudaDeviceSynchronize();
  }
  float first;
  cudaMemcpy(&first, x, sizeof first, cudaMemcpyDeviceToHost);
  printf("%f\n", first);
}
