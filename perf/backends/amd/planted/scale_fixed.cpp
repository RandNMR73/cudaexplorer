// Divides once and multiplies after that. The number is a power of two, so the results are the same to the last bit.
#include <gpuintrin.h>

extern "C" [[clang::amdgpu_kernel]] void scale(__gpu_global float *out, const __gpu_global float *x, unsigned power) {
  unsigned i = __gpu_thread_id_x() + __gpu_block_id_x() * __gpu_num_threads_x();
  float by = (float)(1u << (power % 7 + 1)), sum = 0;
  float one = 1.0f / by;
  for (int k = 0; k < 64; k++) sum += (x[i] + (float)k) * one;
  out[i] = sum;
}
