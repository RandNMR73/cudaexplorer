/* A state machine reads a text, one character at a time. Only the kind of character matters: there are four. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { STATES = 4096, LENGTH = 1 << 16 };
static uint8_t text[LENGTH];
static uint16_t next[STATES][4] __attribute__((aligned(16384)));
static uint16_t go(int state, int kind) {
  uint32_t s = state * 4 + kind + 1;
  s *= 2654435761u; s ^= s << 13; s ^= s >> 17; s ^= s << 5;
  return s % STATES;
}
__attribute__((noinline)) static unsigned scan(unsigned state) {
  for (int i = 0; i < LENGTH; i++) state = next[state][text[i] & 3];
  return state;
}
int main(void) {
  uint32_t s = 2463534242u;
  for (int i = 0; i < LENGTH; i++) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; text[i] = s >> 11; }
  for (int a = 0; a < STATES; a++) for (int c = 0; c < 4; c++) next[a][c] = go(a, c & 3);
  unsigned state = 0;
  for (int k = 0; k < 800; k++) state = scan(state ^ (k & 1));
  printf("%u\n", state);
}
