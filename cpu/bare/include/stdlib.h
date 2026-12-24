/* Declared so that a file which includes it builds. A build that calls one of these is refused with its name, except abs. */
#pragma once
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef struct { int quot, rem; } div_t;
typedef struct { long quot, rem; } ldiv_t;
typedef struct { long long quot, rem; } lldiv_t;
#define EXIT_SUCCESS 0
#define EXIT_FAILURE 1
#define RAND_MAX 2147483647
int abs(int); long labs(long); long long llabs(long long);
div_t div(int, int); ldiv_t ldiv(long, long); lldiv_t lldiv(long long, long long);
void *malloc(size_t), *calloc(size_t, size_t), *realloc(void *, size_t), *aligned_alloc(size_t, size_t), free(void *);
void abort(void) __attribute__((noreturn)), exit(int) __attribute__((noreturn)), _Exit(int) __attribute__((noreturn)), quick_exit(int) __attribute__((noreturn));
int atexit(void (*)(void)), at_quick_exit(void (*)(void)), system(const char *), rand(void); void srand(unsigned); char *getenv(const char *);
double atof(const char *), strtod(const char *, char **); float strtof(const char *, char **); long double strtold(const char *, char **);
int atoi(const char *); long atol(const char *), strtol(const char *, char **, int); long long atoll(const char *), strtoll(const char *, char **, int);
unsigned long strtoul(const char *, char **, int); unsigned long long strtoull(const char *, char **, int);
void qsort(void *, size_t, size_t, int (*)(const void *, const void *)), *bsearch(const void *, const void *, size_t, size_t, int (*)(const void *, const void *));
#ifdef __cplusplus
}
#endif
