/* The C library's plain loops over memory, built with every load and store watched, so that what they touch is counted too. */
#include <stddef.h>
void *memcpy(void *restrict d, const void *restrict s, size_t n) { for (size_t i = 0; i < n; i++) ((char *)d)[i] = ((const char *)s)[i]; return d; }
void *memmove(void *d, const void *s, size_t n) {
  if ((char *)d < (const char *)s) for (size_t i = 0; i < n; i++) ((char *)d)[i] = ((const char *)s)[i];
  else while (n--) ((char *)d)[n] = ((const char *)s)[n];
  return d;
}
void *memset(void *d, int c, size_t n) { for (size_t i = 0; i < n; i++) ((char *)d)[i] = (char)c; return d; }
int memcmp(const void *a, const void *b, size_t n) { const unsigned char *x = a, *y = b; for (; n--; x++, y++) if (*x != *y) return *x - *y; return 0; }
size_t strlen(const char *s) { size_t n = 0; while (s[n]) n++; return n; }
int strcmp(const char *a, const char *b) { while (*a && *a == *b) a++, b++; return (unsigned char)*a - (unsigned char)*b; }
