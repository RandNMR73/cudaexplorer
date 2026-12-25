/* Looks up scores of players in no order. Each has a name and notes too. */
#include <stdio.h>
#include <stdlib.h>
typedef struct { int id; float score; char name[40]; char notes[48]; } Player;
enum { PLAYERS = 400000, LOOKUPS = 3000000 };
static unsigned long long seed = 88172645463325252ull;
static unsigned next(void) { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; return (unsigned)(seed >> 20); }
int main(void) {
  Player *players = malloc(PLAYERS * sizeof *players);
  for (int i = 0; i < PLAYERS; i++) players[i] = (Player){.id = i, .score = i % 100, .name = "n", .notes = "-"};
  double sum = 0;
  for (int i = 0; i < LOOKUPS; i++) sum += players[next() % PLAYERS].score;
  printf("%g %d\n", sum, players[7].id);
}
