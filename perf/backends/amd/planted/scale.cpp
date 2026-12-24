// Divides by the same number at every step.
#include <gpuintrin.h>

extern "C" [[clang::amdgpu_kernel]] void scale(__gpu_global float *out, const __gpu_global float *x, unsigned power) {
  unsigned i = __gpu_thread_id_x() + __gpu_block_id_x() * __gpu_num_threads_x();
  float by = (float)(1u << (power % 7 + 1)), sum = 0;
  for (int k = 0; k < 64; k++) sum += (x[i] + (float)k) / by;
  out[i] = sum;
}
