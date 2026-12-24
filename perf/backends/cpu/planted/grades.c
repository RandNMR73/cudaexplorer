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
    if (m < 40) { a += m; __asm__ volatile("" : "+r"(a)); }
    else if (m < 70) { b += m; __asm__ volatile("" : "+r"(b)); }
    else { c += m; __asm__ volatile("" : "+r"(c)); }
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
