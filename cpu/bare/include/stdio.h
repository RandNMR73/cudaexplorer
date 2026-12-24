/* Declared so that a file which includes it builds. There is nothing to print to: a build that calls one of these is refused with its name. */
#pragma once
#include <stdarg.h>
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
#define EOF (-1)
int printf(const char *, ...), puts(const char *), putchar(int), snprintf(char *, size_t, const char *, ...), sprintf(char *, const char *, ...);
#ifdef __cplusplus
}
#endif
