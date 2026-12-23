/* Follows a trail through many logs: the first entry of each says which log comes next. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { LOGS = 20000, SIZE = 16384 };
static long trail(char *const *logs, long at) {
  long sum = 0;
  for (int i = 0; i < LOGS; i++) { at = *(const long *)logs[at]; sum += at; }
  return sum;
}
int main(void) {
  char **logs = malloc(LOGS * sizeof *logs), *room = aligned_alloc(16384, ((size_t)LOGS * SIZE + 16383) & ~16383ul);
  int *mix = malloc(LOGS * sizeof *mix);
  uint32_t s = 2463534242u;
  for (int i = 0; i < LOGS; i++) { logs[i] = room + (size_t)i * SIZE + (SIZE > 128 ? i % 127 * 128 : 0); mix[i] = i; }
  for (int i = LOGS - 1; i > 0; i--) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; int j = s % (i + 1), t = mix[i]; mix[i] = mix[j]; mix[j] = t; }
  for (int i = 0; i < LOGS; i++) *(long *)logs[mix[i]] = mix[(i + 1) % LOGS];
  long sum = 0;
  for (int k = 0; k < 1500; k++) sum += trail(logs, k);
  printf("%ld\n", sum);
}
