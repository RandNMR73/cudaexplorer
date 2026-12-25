/* The mean of each column of a table. Row by row. */
#include <stdio.h>
enum { ROWS = 2048, COLUMNS = 1024 };
static float table[ROWS][COLUMNS];
static double sums[COLUMNS];
int main(void) {
  for (int r = 0; r < ROWS; r++) for (int c = 0; c < COLUMNS; c++) table[r][c] = (r ^ c) & 255;
  for (int k = 0; k < 3; k++)
    for (int r = 0; r < ROWS; r++) for (int c = 0; c < COLUMNS; c++) sums[c] += table[r][c] * (k + 1);
  double all = 0;
  for (int c = 0; c < COLUMNS; c++) all += sums[c] / ROWS;
  printf("%g\n", all);
}
