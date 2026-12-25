/* Smooths 2,000 rows. Each time it asks for a new scratch buffer, fills all of it and reads the first sixteenth. */
#include <stdio.h>
#include <stdlib.h>
enum { ROWS = 2000, WIDE = 1024, NEEDED = 64 };
__attribute__((noinline)) static double smooth(int row) {
  double *scratch = malloc(WIDE * sizeof *scratch), sum = 0;
  for (int i = 0; i < WIDE; i++) scratch[i] = row * 0.5 + i;
  for (int i = 1; i < NEEDED; i++) sum += scratch[i] - scratch[i - 1];
  free(scratch);
  return sum;
}
int main(void) {
  double sum = 0;
  for (int r = 0; r < ROWS; r++) sum += smooth(r);
  printf("%g\n", sum);
}
