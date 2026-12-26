// Four more loops for run.py, written after those of loops.c were timed and predicted before they were.
#include <stddef.h>
#include <stdint.h>
#define KEEP(x) __asm__ volatile("" : "+r"(x))

//@ n = 4096
int32_t clip(const int32_t *a, int32_t *out, int n) {    // three ways, and a store in each turn
  int32_t many = 0;
  for (int i = 0; i < n; i++) {
    int32_t v = a[i];
    if (v < 10) { v = 10; KEEP(v); many++; KEEP(many); } else if (v > 50) { v = 50; KEEP(v); }
    out[i] = v;
  }
  return many;
}
int32_t zeros(const int32_t *a, const int32_t *b, int n) { // two branches of which the second is rarely reached
  int32_t s = 0;
  for (int i = 0; i < n; i++) if (a[i] < 16) { if (b[i] < 16) { s += i; KEEP(s); } }
  return s;
}
int32_t every(const int32_t *a, int n) {                 // nothing random: goes the other way every 8 turns
  int32_t s = 0;
  for (int i = 0; i < n; i++) if (i & 8) { s += a[i]; KEEP(s); }
  return s;
}
int32_t digits(const int32_t *a, int n) {                // a loop of 1 to 3 turns in the loop
  int32_t s = 0;
  for (int i = 0; i < n; i++) { uint32_t v = a[i]; do { s++; KEEP(s); v >>= 2; KEEP(v); } while (v); }
  return s;
}
