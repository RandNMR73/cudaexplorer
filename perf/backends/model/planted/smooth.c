#include <stddef.h>
void smooth(double *restrict out, const double *a, size_t n) {
    double old = 0;
    for (size_t i = 0; i < n; i++) { old = old * 0.9 + a[i]; out[i] = old; }
}
