/* Loops written after the tool, to try it on what it wasn't made with. Answers in cases.json. */
#include <stdio.h>
#include <stdlib.h>
enum { N = 2000 };
static double a[N], b[N], out[N], acc[8];
static int order[N], n;
static int ticket(void) { static int last; return last++; }
static double half(double x) { return x * 0.5; }
int main(void) {
  double pair[2] = {0, 0}, grid[4][4] = {{0}};
  for (int i = 0; i < N; i++) { b[i] = (i * 37) % 101; order[i] = (i * 7) % N; }
  for (int i = 0; i < N; i++) a[order[i]] = half(b[i]);        /* scattered */
  for (int i = 0; i < N; i++) if (b[i] > 50) out[n++] = b[i];  /* append */
  for (int i = 0; i < N; i++) a[i] = ticket();                 /* tickets */
  for (int i = 0; i < N; i++) acc[i & 7] = acc[i & 7] * 0.5 + b[i];        /* decay */
  for (int i = 0; i < N; i++) { acc[i & 7] += b[i]; b[i] = acc[3]; }       /* peek */
  for (int i = 0; i < N; i++) { double was = pair[0]; pair[0] = pair[1] + b[i]; pair[1] = was; }   /* swap */
  for (int k = 0; k < 4; k++)                                  /* rows */
    for (int j = 0; j < 4; j++) grid[k][j] += k * j + a[k];
  for (int j = 1; j < 4; j++) for (int k = 0; k < 4; k++) grid[k][j] += grid[k][j - 1];            /* across */
  int i = 0;
  double sum = 0, squares = 0;
  while (i < N) {                                              /* two */
    sum += b[i];
    squares += b[i] * b[i];
    i++;
  }
  printf("%g %g %g %d %g %g %g\n", sum, squares, a[5], n, acc[2], pair[0], grid[3][3]);
}
