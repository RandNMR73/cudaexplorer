#include <cstdio>

// The running sum of a long series, each value from the one before.
__global__ void running(const float* in, float* out, int n) {
  float sum = 0.0f;
  for (int i = 0; i < n; i++) {
    sum += in[i];
    out[i] = sum;
  }
}

int main() {
  const int n = 1 << 21;
  float *in, *out;
  cudaMalloc(&in, n * sizeof(float));
  cudaMalloc(&out, n * sizeof(float));
  cudaMemset(in, 0, n * sizeof(float));
  for (int step = 0; step < 180; step++) running<<<1, 1>>>(in, out, n);
  cudaDeviceSynchronize();
  float last;
  cudaMemcpy(&last, out + n - 1, sizeof last, cudaMemcpyDeviceToHost);
  printf("%f\n", last);
}
