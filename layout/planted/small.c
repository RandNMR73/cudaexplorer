/* A poor layout that doesn't matter: 60 structs stay in the first cache, and the time goes into square roots. */
#include <math.h>
#include <stdio.h>
typedef struct { char kind; double size; char state; double weight; char name[70]; } Item;
static Item items[60];
int main(void) {
  double sum = 0;
  for (int i = 0; i < 60; i++) { items[i].size = i; items[i].weight = 1 + i; }
  for (int k = 0; k < 30000; k++)
    for (int i = 0; i < 60; i++) sum += sqrt(items[i].size + k) / items[i].weight;
  printf("%g\n", sum);
}
