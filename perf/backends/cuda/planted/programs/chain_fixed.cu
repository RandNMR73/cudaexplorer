#include <cstdio>

// The running sum of a long series: each block sums its part, then adds what the parts before it came to.
const int PART = 4096;

__global__ void parts(const float* in, float* out, float* sums) {
  int b = blockIdx.x;
  float sum = 0.0f;
  for (int i = b * PART; i < (b + 1) * PART; i++) {
    sum += in[i];
    out[i] = sum;
  }
  sums[b] = sum;
}

__global__ void shift(float* out, const float* sums) {
  int b = blockIdx.x;
  float before = 0.0f;
  for (int i = 0; i < b; i++) before += sums[i];
  for (int i = b * PART + threadIdx.x; i < (b + 1) * PART; i += blockDim.x) out[i] += before;
}

int main() {
  const int n = 1 << 21;
  float *in, *out, *sums;
  cudaMalloc(&in, n * sizeof(float));
  cudaMalloc(&out, n * sizeof(float));
  cudaMalloc(&sums, n / PART * sizeof(float));
  cudaMemset(in, 0, n * sizeof(float));
  for (int step = 0; step < 180; step++) {
    parts<<<n / PART, 1>>>(in, out, sums);
    shift<<<n / PART, 64>>>(out, sums);
  }
  cudaDeviceSynchronize();
  float last;
  cudaMemcpy(&last, out + n - 1, sizeof last, cudaMemcpyDeviceToHost);
  printf("%f\n", last);
}
