/* Adds up orders kept in an array. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef struct Order { struct Order *next; long price, amount; char note[40]; } Order;
static long worth(const Order *o, size_t n) {
  long sum = 0;
  for (size_t i = 0; i < n; i++) sum += o[i].price * o[i].amount;
  return sum;
}
int main(void) {
  size_t n = 1 << 20;
  Order *all = malloc(n * sizeof *all);
  size_t *at = malloc(n * sizeof *at);
  uint64_t s = 88172645463325252ull;
  for (size_t i = 0; i < n; i++) at[i] = i;
  for (size_t i = n - 1; i > 0; i--) { s ^= s << 13; s ^= s >> 7; s ^= s << 17; size_t j = s % (i + 1), t = at[i]; at[i] = at[j]; at[j] = t; }
  for (size_t i = 0; i < n; i++) { Order *o = &all[at[i]]; o->next = i + 1 < n ? &all[at[i + 1]] : 0; o->price = i % 91; o->amount = i % 7; }
  long sum = 0;
  for (int k = 0; k < 6; k++) sum += worth(all, n);
  printf("%ld\n", sum);
}
