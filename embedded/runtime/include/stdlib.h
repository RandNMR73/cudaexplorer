/* The names in stdlib.h. Only abs and labs work here: the others need the board's own C library, and running what calls them is refused, by name. */
#pragma once
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
#define abs __builtin_abs
#define labs __builtin_labs
#define EXIT_SUCCESS 0
#define EXIT_FAILURE 1
#define RAND_MAX 0x7fffffff
void *malloc(size_t), *calloc(size_t, size_t), *realloc(void *, size_t), free(void *), exit(int) __attribute__((noreturn)), abort(void) __attribute__((noreturn)), srand(unsigned);
int rand(void), atoi(const char *);
long strtol(const char *, char **, int);
unsigned long strtoul(const char *, char **, int);
double atof(const char *), strtod(const char *, char **);
void qsort(void *, size_t, size_t, int (*)(const void *, const void *));
#ifdef __cplusplus
}
#endif
