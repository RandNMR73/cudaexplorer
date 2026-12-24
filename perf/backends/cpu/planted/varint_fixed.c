/* Reads numbers written in as few bytes as each needs, seven bits a byte. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
enum { NUMBERS = 1 << 20 };
static uint8_t text[NUMBERS * 4 + 8];
__attribute__((noinline)) static uint64_t read_all(void) {
  const uint8_t *p = text;
  uint64_t sum = 0;
  for (int i = 0; i < NUMBERS; i++) {
    uint32_t w;
    memcpy(&w, p, 4);
    const int last = __builtin_ctz(~w & 0x80808080u);          /* the top bit of the number's last byte */
    w &= 0x7f7f7f7fu & (uint32_t)((2ull << last) - 1);
    sum += (w & 127) | (w >> 8 & 127) << 7 | (w >> 16 & 127) << 14 | w >> 24 << 21;
    p += (last + 1) / 8;
  }
  return sum;
}
int main(void) {
  uint32_t s = 2463534242u;
  uint8_t *p = text;
  for (int i = 0; i < NUMBERS; i++) {
    s ^= s << 13; s ^= s >> 17; s ^= s << 5;
    const int more = (s >> 7) & 3;
    for (int k = 0; k < more; k++) *p++ = 128 | (s >> (8 + 5 * k) & 127);
    *p++ = s >> 25;
  }
  uint64_t sum = 0;
  for (int k = 0; k < 60; k++) sum += read_all();
  printf("%llu\n", (unsigned long long)sum);
}
