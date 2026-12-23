/* Fades a picture. */
#include <stdint.h>
struct Picture { uint8_t *pixels; long size; int percent; };
static struct Picture shown;
void fade(uint8_t *pixels, long size, int percent) {
  shown.pixels = pixels;
  shown.size = size;
  shown.percent = percent & 127;
  const int by = percent & 127;
  for (long i = 0; i < size; i++)
    pixels[i] = (uint8_t)(pixels[i] * by >> 7);
}
