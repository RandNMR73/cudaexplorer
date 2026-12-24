// Loops whose branches go now one way and now the other, for core/tests/branchy/run.py. None of them was used to make the model.
// The buffers hold numbers from 0 to 63 in no order (cpu/harness.h). A call is made again and again on the same data.
#include <stddef.h>
#include <stdint.h>
#define KEEP(x) __asm__ volatile("" : "+r"(x))          // so that the branch stays one

//@ n = 4096
int32_t above(const int32_t *a, int n) {                 // half jump, at random
  int32_t s = 0;
  for (int i = 0; i < n; i++) if (a[i] > 31) { s += a[i]; KEEP(s); }
  return s;
}
int32_t rare(const int32_t *a, int n) {                  // one in 64
  int32_t s = 0;
  for (int i = 0; i < n; i++) if (a[i] == 7) { s ^= i; KEEP(s); s *= 3; KEEP(s); }
  return s;
}
int32_t ladder(const int32_t *a, int n) {                // which of five ways
  int32_t s = 0;
  for (int i = 0; i < n; i++) {
    if (a[i] < 8) { s += 1; KEEP(s); }
    else if (a[i] < 24) { s += a[i]; KEEP(s); }
    else if (a[i] < 40) { s -= a[i]; KEEP(s); }
    else if (a[i] < 60) { s ^= a[i]; KEEP(s); }
    else { s *= a[i]; KEEP(s); }
  }
  return s;
}
size_t pack(const int32_t *a, int32_t *out, int n) {     // keeps some: a store in the branch
  size_t k = 0;
  for (int i = 0; i < n; i++) if (a[i] & 4) { out[k] = a[i]; k++; KEEP(k); }
  return k;
}
int32_t bits(const int32_t *a, int n) {                  // a loop in the loop, as long as there are bits: up to 6 turns
  int32_t s = 0;
  for (int i = 0; i < n; i++) for (int32_t v = a[i]; v; v &= v - 1) { s++; KEEP(s); }
  return s;
}
int32_t gcds(const int32_t *a, const int32_t *b, int n) { // divisions, each waiting for the last, and how many isn't known
  int32_t s = 0;
  for (int i = 0; i < n; i++) { uint32_t x = a[i], y = b[i]; while (y) { uint32_t t = x % y; x = y; y = t; } s += x; }
  return s;
}
int32_t words(const int32_t *a, int n) {                 // where a run begins: two branches that know of each other
  int32_t in = 0, count = 0;
  for (int i = 0; i < n; i++) { if (a[i] < 12) { in = 0; KEEP(in); } else if (!in) { in = 1; KEEP(in); count++; KEEP(count); } }
  return count;
}
double steps(const double *a, int n) {                   // a chain in one way and none in the other
  double s = 0;
  for (int i = 0; i < n; i++) { if (a[i] > 1.0) s = s * 0.5 + a[i]; else __asm__ volatile("" : "+w"(s)); }
  return s;
}
