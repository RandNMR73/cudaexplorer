/* How many marks fall in each of three bands. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { N = 1 << 14 };
static int marks[N];
static long low, middle, high;
__attribute__((noinline)) static void sort_out(void) {
  long a = 0, b = 0, c = 0;
  for (int i = 0; i < N; i++) {
    const int m = marks[i];
    a += m < 40 ? m : 0;
    b += m >= 40 && m < 70 ? m : 0;
    c += m >= 70 ? m : 0;
  }
  low += a; middle += b; high += c;
}
int main(void) {
  uint32_t s = 2463534242u;
  for (int k = 0; k < 6000; k++) {
    if (k % 50 == 0) for (int i = 0; i < N; i++) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; marks[i] = (s >> 8) % 100; }
    sort_out();
  }
  printf("%ld %ld %ld\n", low, middle, high);
}
