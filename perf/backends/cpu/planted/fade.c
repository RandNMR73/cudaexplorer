/* Fades a picture. Its size is kept in a record. */
#include <stdint.h>
struct Picture { uint8_t *pixels; long size; int percent; };
static struct Picture shown;
void fade(uint8_t *pixels, long size, int percent) {
  shown.pixels = pixels;
  shown.size = size;
  shown.percent = percent & 127;
  for (long i = 0; i < shown.size; i++)
    shown.pixels[i] = (uint8_t)(shown.pixels[i] * shown.percent >> 7);
}
