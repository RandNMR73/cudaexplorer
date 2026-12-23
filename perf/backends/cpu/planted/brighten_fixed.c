/* Brightens an image a few times and prints a checksum. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { W = 8192, H = 4096 };
static void brighten(float *image, float by) {
  for (int y = 0; y < H; y++)
    for (int x = 0; x < W; x++)
      image[(size_t)y * W + x] += by;
}
int main(void) {
  float *image = malloc(sizeof(float) * W * H);
  for (size_t i = 0; i < (size_t)W * H; i++) image[i] = i % 251;
  for (int k = 0; k < 4; k++) brighten(image, 1.5f);
  double sum = 0;
  for (size_t i = 0; i < (size_t)W * H; i += 4097) sum += image[i];
  printf("%.1f\n", sum);
  free(image);
}
