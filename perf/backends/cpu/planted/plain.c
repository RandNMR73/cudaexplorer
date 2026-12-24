/* How far a text goes before its first character that isn't plain ASCII. */
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static uint8_t text[32768];
__attribute__((noinline)) static size_t plain(const uint8_t *s, size_t n) {
  size_t i = 0;
  while (i < n && s[i] < 128) i++;
  return i;
}
int main(void) {
  for (size_t i = 0; i < sizeof text; i++) text[i] = 32 + i % 90;
  size_t sum = 0;
  for (int k = 0; k < 40000; k++) sum += plain(text, sizeof text - k % 8);
  printf("%zu\n", sum);
}
