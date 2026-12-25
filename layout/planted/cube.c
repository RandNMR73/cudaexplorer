/* The mean of a cube of numbers, walked the way it lies. */
#include <stdio.h>
enum { N = 220 };
static double cube[N][N][N];
int main(void) {
  double sum = 0;
  for (int k = 0; k < 2; k++)
    for (int x = 0; x < N; x++) for (int y = 0; y < N; y++) for (int z = 0; z < N; z++) { cube[x][y][z] += x + y; sum += cube[x][y][z]; }
  printf("%g\n", sum);
}
