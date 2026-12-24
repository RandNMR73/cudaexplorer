/* So that a file which prints still builds here. Nothing prints: running a function that calls one of these is refused, by name. */
#pragma once
#include <stdarg.h>
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef struct FILE FILE;
extern FILE *stdin, *stdout, *stderr;
#define EOF (-1)
int printf(const char *, ...), fprintf(FILE *, const char *, ...), sprintf(char *, const char *, ...), snprintf(char *, size_t, const char *, ...);
int vprintf(const char *, va_list), vsnprintf(char *, size_t, const char *, va_list), scanf(const char *, ...), sscanf(const char *, const char *, ...);
int puts(const char *), putchar(int), getchar(void), fputs(const char *, FILE *), fflush(FILE *), fclose(FILE *);
char *fgets(char *, int, FILE *);
FILE *fopen(const char *, const char *);
size_t fread(void *, size_t, size_t, FILE *), fwrite(const void *, size_t, size_t, FILE *);
#ifdef __cplusplus
}
#endif
