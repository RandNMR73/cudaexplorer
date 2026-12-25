/* The dot product of two rows of numbers that fit in the first cache. */
#include <stdio.h>
#include <stdlib.h>
enum { N = 4000, TIMES = 1500 };
int main(void) {
  double *a = malloc(N * sizeof *a), *b = malloc(N * sizeof *b), sum = 0;
  for (int i = 0; i < N; i++) { a[i] = i; b[i] = N - i; }
  for (int k = 0; k < TIMES; k++) { for (int i = 0; i < N; i++) sum += a[i] * b[i]; a[k] += 1; }
  printf("%g\n", sum);
}
