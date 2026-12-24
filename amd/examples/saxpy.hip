#include <hip/hip_runtime.h>

// The same in HIP. The bounds check becomes a change of the exec mask.
extern "C" __global__ void saxpy(float *__restrict__ y, const float *__restrict__ x, float a, unsigned n) {
  unsigned i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i < n) y[i] = a * x[i] + y[i];
}
