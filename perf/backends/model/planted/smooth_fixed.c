#include <stddef.h>
void smooth(double *restrict out, const double *a, size_t n) {
    for (size_t i = 0; i < n; i++) out[i] = a[i] * 0.9 + a[i];
}
