/* Reads the price and the stock of goods in no order. One is at the beginning and one at the end. */
#include <stdio.h>
#include <stdlib.h>
typedef struct { double price; char title[112]; char maker[64]; char origin[64]; double stock; } Good;
enum { GOODS = 200000, READS = 1500000 };
static unsigned long long seed = 88172645463325252ull;
static unsigned next(void) { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; return (unsigned)(seed >> 20); }
int main(void) {
  Good *goods = aligned_alloc(128, GOODS * sizeof *goods);
  for (int i = 0; i < GOODS; i++) goods[i] = (Good){.price = i % 91, .stock = i % 7, .title = "t"};
  double sum = 0;
  for (int i = 0; i < READS; i++) { const Good *g = &goods[next() % GOODS]; sum += g->price * g->stock; }
  printf("%g %c\n", sum, goods[3].title[0]);
}
