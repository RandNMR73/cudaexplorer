#include <stddef.h>
float total(const float *a, size_t n) {
    float s = 0, t = 0, u = 0, v = 0;
    for (size_t i = 0; i + 4 <= n; i += 4) { s += a[i]; t += a[i + 1]; u += a[i + 2]; v += a[i + 3]; }
    return s + t + u + v;
}
