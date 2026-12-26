/* The total area of a pile of shapes of four kinds. */
#include <stdint.h>
#include <stdio.h>
enum { SHAPES = 1 << 20, TIMES = 25 };
typedef struct Shape { uint16_t kind, a, b, c; } Shape;
static Shape pile[SHAPES], spare[SHAPES + 1];
static uint64_t state = 88172645463325252u;
static uint32_t draw(void) {
  state ^= state << 13; state ^= state >> 7; state ^= state << 17;
  return (uint32_t)(state >> 32);
}
typedef uint32_t (*Area)(const Shape *);
__attribute__((noinline)) static uint32_t square(const Shape *s) { return s->a * s->a; }
__attribute__((noinline)) static uint32_t box(const Shape *s) { return s->a * s->b; }
__attribute__((noinline)) static uint32_t frame(const Shape *s) { return s->a * s->b - s->c; }
__attribute__((noinline)) static uint32_t slope(const Shape *s) { return s->a * s->b / 2; }
static const Area area[4] = {square, box, frame, slope};
int main(void) {
  for (int i = 0; i < SHAPES; i++) {
    const uint32_t r = draw();
    pile[i] = (Shape){(uint16_t)(r & 3), (uint16_t)(1 + (r >> 2 & 255)), (uint16_t)(1 + (r >> 10 & 255)), (uint16_t)(r >> 18 & 1)};
  }
  int at = 0;
  for (int k = 0; k < 4; k++)
    for (int i = 0; i < SHAPES; i++) { spare[at] = pile[i]; at += pile[i].kind == k; }
  const Shape *from = spare;
  uint64_t sum = 0;
  for (int t = 0; t < TIMES; t++)
    for (int i = 0; i < SHAPES; i++) sum += area[from[i].kind](&from[i]);
  printf("%llu\n", (unsigned long long)sum);
}
