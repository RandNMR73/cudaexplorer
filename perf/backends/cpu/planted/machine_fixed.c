/* Runs a long list of small instructions for an accumulator machine. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { STEPS = 1 << 20 };
static uint8_t code[STEPS];
static int32_t value[STEPS];
__attribute__((noinline)) static long execute(void) {
  long a = 0;
  static const long times[8] = {1, -1, 3, -5, 16, 0}, plus[8] = {0, 0, 0, 0, 0, 1};
  for (int i = 0; i < STEPS; i++) a += value[i] * times[code[i]] + plus[code[i]];
  return a;
}
int main(void) {
  uint32_t s = 2463534242u;
  for (int i = 0; i < STEPS; i++) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; code[i] = (s >> 9) % 6; value[i] = (int)(s >> 16); }
  long sum = 0;
  for (int k = 0; k < 60; k++) sum += execute();
  printf("%ld\n", sum);
}
