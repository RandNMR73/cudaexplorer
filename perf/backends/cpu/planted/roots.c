/* Adds up square roots, each found by better and better guesses. */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
enum { COUNT = 6000000 };
__attribute__((noinline)) static double root(double of) {
  double guess = of, last;
  do { last = guess; guess = (guess + of / guess) / 2; } while (last - guess > 1e-9 * guess);
  return guess;
}
int main(void) {
  uint32_t x = 9;
  double sum = 0;
  for (int i = 0; i < COUNT; i++) {
    x = x * 1664525u + 1013904223u;
    sum += root(1 + (x >> 16));
  }
  printf("%.0f\n", sum / 1000);
}
