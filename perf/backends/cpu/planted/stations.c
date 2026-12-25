/* Goes round a line of stations, each with its own large log, and adds up their first readings. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { STATIONS = 800, SIZE = 16384 };
typedef struct Station { struct Station *next; long reading; } Station;
static long round_trip(const Station *at) {
  long sum = 0;
  for (int i = 0; i < STATIONS; i++) { sum += at->reading; at = at->next; }
  return sum;
}
int main(void) {
  char *room = aligned_alloc(16384, ((size_t)STATIONS * SIZE + 16383) & ~16383ul);
  int mix[STATIONS];
  uint32_t s = 2463534242u;
#define AT(i) ((Station *)(room + (size_t)(i) * SIZE + (SIZE > 128 ? (i) % 127 * 128 : 0)))
  for (int i = 0; i < STATIONS; i++) mix[i] = i;
  for (int i = STATIONS - 1; i > 0; i--) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; int j = s % (i + 1), t = mix[i]; mix[i] = mix[j]; mix[j] = t; }
  for (int i = 0; i < STATIONS; i++) { AT(mix[i])->next = AT(mix[(i + 1) % STATIONS]); AT(mix[i])->reading = i; }
  long sum = 0;
  for (int k = 0; k < 150000; k++) sum += round_trip(AT(k % STATIONS));
  printf("%ld\n", sum);
}
