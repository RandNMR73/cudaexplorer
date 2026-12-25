#include <stddef.h>
void shade(float *restrict out, const float *a, const float *b, size_t n) {
    for (size_t i = 0; i < n; i++) out[i] = a[i] * 0.5f + b[i];
}
