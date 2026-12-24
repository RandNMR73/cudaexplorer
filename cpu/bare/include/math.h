/* Only what becomes one instruction, or a few, has code: there is no maths library without an operating system. The rest is declared because libc++'s
   <cmath> names it all, and a build that calls one of those is refused with its name. */
#pragma once
#ifdef __cplusplus
extern "C" {
#endif
#define FP_NAN 0
#define FP_INFINITE 1
#define FP_ZERO 2
#define FP_SUBNORMAL 3
#define FP_NORMAL 4
#define HUGE_VAL __builtin_huge_val()
#define HUGE_VALF __builtin_huge_valf()
#define INFINITY __builtin_inff()
#define NAN __builtin_nanf("")
#ifndef __cplusplus
#define isnan(x) __builtin_isnan(x)
#define isinf(x) __builtin_isinf(x)
#define isfinite(x) __builtin_isfinite(x)
#define signbit(x) __builtin_signbit(x)
#endif
typedef float float_t; typedef double double_t;
float sqrtf(float); double sqrt(double);
float fabsf(float); double fabs(double);
float fmaf(float, float, float); double fma(double, double, double);
float fminf(float, float); double fmin(double, double);
float fmaxf(float, float); double fmax(double, double);
#define KX_1(f) double f(double); float f##f(float); long double f##l(long double);
#define KX_2(f) double f(double, double); float f##f(float, float); long double f##l(long double, long double);
#define KX_T(t, f) t f(double); t f##f(float); t f##l(long double);
KX_1(acos) KX_1(asin) KX_1(atan) KX_1(cos) KX_1(sin) KX_1(tan) KX_1(cosh) KX_1(sinh) KX_1(tanh) KX_1(acosh) KX_1(asinh) KX_1(atanh) KX_1(exp) KX_1(exp2) KX_1(expm1)
KX_1(log) KX_1(log10) KX_1(log1p) KX_1(log2) KX_1(logb) KX_1(cbrt) KX_1(erf) KX_1(erfc) KX_1(tgamma) KX_1(lgamma) KX_1(ceil) KX_1(floor) KX_1(trunc) KX_1(round) KX_1(rint) KX_1(nearbyint)
KX_2(pow) KX_2(atan2) KX_2(fmod) KX_2(hypot) KX_2(fdim) KX_2(remainder) KX_2(copysign) KX_2(nextafter)
KX_T(long, lrint) KX_T(long, lround) KX_T(long long, llrint) KX_T(long long, llround) KX_T(int, ilogb)
#undef KX_1
#undef KX_2
#undef KX_T
long double sqrtl(long double), fabsl(long double), fmal(long double, long double, long double), fminl(long double, long double), fmaxl(long double, long double);
double frexp(double, int *), ldexp(double, int), modf(double, double *), scalbn(double, int), scalbln(double, long), remquo(double, double, int *), nan(const char *), nexttoward(double, long double);
float frexpf(float, int *), ldexpf(float, int), modff(float, float *), scalbnf(float, int), scalblnf(float, long), remquof(float, float, int *), nanf(const char *), nexttowardf(float, long double);
long double frexpl(long double, int *), ldexpl(long double, int), modfl(long double, long double *), scalbnl(long double, int), scalblnl(long double, long), remquol(long double, long double, int *), nanl(const char *),
  nexttowardl(long double, long double);
#ifdef __cplusplus
}
#endif
