/* The total age of everybody on file. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { PEOPLE = 2000000 };
typedef int Person;                                /* the ages alone; the rest is kept elsewhere */
__attribute__((noinline)) static long ages(const Person *all) {
  long sum = 0;
  for (int i = 0; i < PEOPLE; i++) sum += all[i];
  return sum;
}
int main(void) {
  Person *all = malloc(PEOPLE * sizeof *all);
  for (int i = 0; i < PEOPLE; i++) all[i] = i % 90;
  long sum = 0;
  for (int k = 0; k < 250; k++) { sum += ages(all); __asm__ volatile("" : : : "memory"); }
  printf("%ld\n", sum);
}
