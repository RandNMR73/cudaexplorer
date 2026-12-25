#include <stddef.h>
void ratio(double *restrict out, const double *a, const double *b, size_t n) {
    for (size_t i = 0; i < n; i++) out[i] = a[i] * b[i];
}
