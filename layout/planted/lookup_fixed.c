/* Looks up scores of players in no order. Their scores are kept apart from the rest. */
#include <stdio.h>
#include <stdlib.h>
typedef struct { int id; char name[40]; char notes[48]; } Player;
enum { PLAYERS = 400000, LOOKUPS = 3000000 };
static unsigned long long seed = 88172645463325252ull;
static unsigned next(void) { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; return (unsigned)(seed >> 20); }
int main(void) {
  Player *players = malloc(PLAYERS * sizeof *players);
  float *scores = malloc(PLAYERS * sizeof *scores);
  for (int i = 0; i < PLAYERS; i++) { players[i] = (Player){.id = i, .name = "n", .notes = "-"}; scores[i] = i % 100; }
  double sum = 0;
  for (int i = 0; i < LOOKUPS; i++) sum += scores[next() % PLAYERS];
  printf("%g %d\n", sum, players[7].id);
}
