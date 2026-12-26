/* Sorts rows of numbers. */
#include <stdint.h>
#include <stdio.h>
enum { ROW = 1 << 14, ROWS = 250 };
static uint32_t row[ROW];
static uint64_t state = 88172645463325252u;
static uint32_t draw(void) {
  state ^= state << 13; state ^= state >> 7; state ^= state << 17;
  return (uint32_t)(state >> 32);
}
__attribute__((noinline)) static void sort(uint32_t *a, long n) {
  while (n > 1) {
    const uint32_t middle = a[n / 2];
    long i = 0, j = n - 1;
    while (i <= j) {
      while (a[i] < middle) i++;
      while (a[j] > middle) j--;
      if (i <= j) { const uint32_t t = a[i]; a[i++] = a[j]; a[j--] = t; }
    }
    sort(a, j + 1);
    a += i; n -= i;
  }
}
int main(void) {
  uint64_t sum = 0;
  for (int r = 0; r < ROWS; r++) {
    for (int i = 0; i < ROW; i++) row[i] = draw();
    sort(row, ROW);
    for (int i = 0; i < ROW; i += 1000) sum = sum * 31 + row[i];
  }
  printf("%llu\n", (unsigned long long)sum);
}
