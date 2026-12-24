/* math.h. The square root and the ones the compiler does itself work here; sinf, expf and the like need the board's own C library: they build, and running what
   calls them is refused, by name. */
#pragma once
#ifdef __cplusplus
extern "C" {
#endif
#define M_PI 3.14159265358979323846
#define M_PI_2 1.57079632679489661923
#define M_E 2.7182818284590452354
#define INFINITY __builtin_inff()
#define NAN __builtin_nanf("")
#define HUGE_VALF __builtin_huge_valf()
#define isnan __builtin_isnan
#define isinf __builtin_isinf
#define isfinite __builtin_isfinite
#define signbit __builtin_signbit
#define fabsf __builtin_fabsf
#define fabs __builtin_fabs
#define copysignf __builtin_copysignf
#define copysign __builtin_copysign
#define KX_ONE(name) float name##f(float); double name(double);
#define KX_TWO(name) float name##f(float, float); double name(double, double);
KX_ONE(sqrt) KX_ONE(sin) KX_ONE(cos) KX_ONE(tan) KX_ONE(asin) KX_ONE(acos) KX_ONE(atan) KX_ONE(sinh) KX_ONE(cosh) KX_ONE(tanh) KX_ONE(exp) KX_ONE(exp2) KX_ONE(log)
KX_ONE(log2) KX_ONE(log10) KX_ONE(cbrt) KX_ONE(floor) KX_ONE(ceil) KX_ONE(round) KX_ONE(trunc) KX_ONE(rint) KX_ONE(nearbyint)
KX_TWO(pow) KX_TWO(atan2) KX_TWO(fmod) KX_TWO(hypot) KX_TWO(fmin) KX_TWO(fmax) KX_TWO(remainder)
float fmaf(float, float, float), frexpf(float, int *), ldexpf(float, int);
double fma(double, double, double), frexp(double, int *), ldexp(double, int);
long lrintf(float), lrint(double), lroundf(float), lround(double);
#undef KX_ONE
#undef KX_TWO
#ifdef __cplusplus
}
#endif
