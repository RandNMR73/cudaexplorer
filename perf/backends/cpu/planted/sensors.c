/* Follows a trail through many logs: the first entry of each points to the next one. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { LOGS = 8000, SIZE = 16384 };
typedef struct Log { struct Log *next; long reading; } Log;
static long trail(const Log *log) {
  long sum = 0;
  for (int i = 0; i < LOGS; i++) { sum += log->reading; log = log->next; }
  return sum;
}
int main(void) {
  char *room = aligned_alloc(16384, ((size_t)LOGS * SIZE + 16383) & ~16383ul);
  int *mix = malloc(LOGS * sizeof *mix);
  uint32_t s = 2463534242u;
#define LOG(i) ((Log *)(room + (size_t)(i) * SIZE + (SIZE > 128 ? (i) % 127 * 128 : 0)))
  for (int i = 0; i < LOGS; i++) mix[i] = i;
  for (int i = LOGS - 1; i > 0; i--) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; int j = s % (i + 1), t = mix[i]; mix[i] = mix[j]; mix[j] = t; }
  for (int i = 0; i < LOGS; i++) { LOG(mix[i])->next = LOG(mix[(i + 1) % LOGS]); LOG(mix[i])->reading = i; }
  long sum = 0;
  for (int k = 0; k < 5000; k++) sum += trail(LOG(k));
  printf("%ld\n", sum);
}
