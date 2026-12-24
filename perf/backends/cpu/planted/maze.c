/* Follows a maze from room to room. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { ROOMS = 6000 };
typedef struct { uint16_t next; char picture[126]; } Room;
static Room rooms[ROOMS] __attribute__((aligned(16384)));
__attribute__((noinline)) static unsigned walk(unsigned at) {
  unsigned sum = 0;
  for (int i = 0; i < ROOMS; i++) { at = rooms[at].next; sum += at; }
  return sum;
}
int main(void) {
  static int mix[ROOMS];
  uint32_t s = 2463534242u;
  for (int i = 0; i < ROOMS; i++) mix[i] = i;
  for (int i = ROOMS - 1; i > 0; i--) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; int j = s % (i + 1), t = mix[i]; mix[i] = mix[j]; mix[j] = t; }
  for (int i = 0; i < ROOMS; i++) rooms[mix[i]].next = mix[(i + 1) % ROOMS];
  unsigned sum = 0;
  for (int k = 0; k < 12000; k++) sum += walk(k % ROOMS);
  printf("%u\n", sum);
}
