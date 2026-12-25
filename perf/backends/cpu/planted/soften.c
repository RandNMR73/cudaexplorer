/* Each sample becomes a weighted mean of itself and its neighbours. */
#include <stddef.h>
void soften(float *restrict out, const float *restrict in, float side, float middle, size_t n) {
  for (size_t i = 1; i + 1 < n; i++) out[i] = (in[i - 1] + in[i + 1]) * side + in[i] * middle;
}
