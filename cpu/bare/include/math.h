/* Only what becomes one instruction, or a few: there is no maths library without an operating system. */
#pragma once
#ifdef __cplusplus
extern "C" {
#endif
float sqrtf(float); double sqrt(double);
float fabsf(float); double fabs(double);
float fmaf(float, float, float); double fma(double, double, double);
float fminf(float, float); double fmin(double, double);
float fmaxf(float, float); double fmax(double, double);
#ifdef __cplusplus
}
#endif
