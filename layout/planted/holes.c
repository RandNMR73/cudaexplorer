/* A register of sensors, with structs whose padding is known. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stddef.h>
typedef struct { char tag; double value; char unit; int id; char state; double limit; } Sensor;
typedef struct { double value, limit; int id; char tag, unit, state; } Tight;
struct Header { char magic; int length; char version; long checksum; };                /* written to a file as it is */
struct __attribute__((packed)) Wire { char kind; int length; short port; };
struct Port { volatile unsigned control; volatile char ready; volatile unsigned data; };
typedef struct { short a; long b; short c; } Pair;                                      /* filled in by order below */
struct Bits { unsigned a : 3, b : 7; char c; double d; char e; };
struct Tail { char kind; long id; char mark; float samples[]; };
static Pair pairs[] = {{1, 2, 3}, {4, 5, 6}};
int main(void) {
  Sensor *s = calloc(100, sizeof *s);
  Tight t = {0};
  struct Header h = {.magic = 'x', .length = 4};
  struct Wire w = {0};
  struct Port p = {0};
  struct Bits b = {0};
  struct Tail *tail = calloc(1, sizeof *tail + 40);
  for (int i = 0; i < 100; i++) s[i].value = i;
  fwrite(&h, sizeof h, 1, stdout);
  printf("%g %g %d %u %d %ld %d\n", s[7].value, t.value, w.length, p.control, b.c, pairs[1].b, tail->kind);
}
