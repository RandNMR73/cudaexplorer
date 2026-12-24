/* The part of math.h that works here: what the processor or soft.c can do. sinf, expf and the like need the board's own C library. */
#pragma once
#ifdef __cplusplus
extern "C" {
#endif
float sqrtf(float);
double sqrt(double);
#define fabsf __builtin_fabsf
#define fabs __builtin_fabs
#ifdef __cplusplus
}
#endif
