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
static uint32_t spare[ROW];
__attribute__((noinline)) static void sort(uint32_t *a, long n) {
  uint32_t *from = a, *to = spare;
  for (int shift = 0; shift < 32; shift += 8) {
    uint32_t at[257] = {0};
    for (long i = 0; i < n; i++) at[(from[i] >> shift & 255) + 1]++;
    for (int d = 0; d < 256; d++) at[d + 1] += at[d];
    for (long i = 0; i < n; i++) to[at[from[i] >> shift & 255]++] = from[i];
    uint32_t *t = from; from = to; to = t;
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
