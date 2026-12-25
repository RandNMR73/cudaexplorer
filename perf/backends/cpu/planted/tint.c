/* Brightens a row of pixels, as many times as asked. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef struct { uint8_t *pixels; int count, add; } Row;
__attribute__((noinline)) static void tint(Row *row) {
  for (int i = 0; i < row->count; i++) row->pixels[i] = (uint8_t)(row->pixels[i] + row->add);
}
int main(void) {
  Row row = {malloc(32768), 32768, 3};
  for (int i = 0; i < row.count; i++) row.pixels[i] = (uint8_t)(i * 7);
  for (int k = 0; k < 40000; k++) tint(&row);
  long sum = 0;
  for (int i = 0; i < row.count; i++) sum += row.pixels[i];
  printf("%ld\n", sum);
}
