/* Loops whose turns depend on each other in known ways. Answers in cases.json. */
#include <stdio.h>
#include <stdlib.h>
enum { N = 3000 };
typedef struct Node { struct Node *next; long value; } Node;
static double a[N], b[N], t[N];
static int counts[16], keys[N];
static long total_of(Node *p) {
  long sum = 0;
  while (p) {                                                  /* chain */
    sum += p->value;
    p = p->next;
  }
  return sum;
}
int main(void) {
  double scratch[8], sum = 0, best = -1;
  for (int i = 0; i < N; i++) { b[i] = (i * 37) % 101; keys[i] = (i * 7) & 15; }
  for (int i = 0; i < N; i++) a[i] = b[i] * 2;                 /* scale */
  for (int i = 1; i < N; i++)                                  /* prefix */
    a[i] = a[i] + a[i - 1];
  for (int i = 7; i < N; i++) t[i] = t[i - 7] + 1;             /* seven */
  for (int i = 0; i < N; i++) sum += b[i];                     /* sum */
  for (int i = 0; i < N; i++) counts[keys[i]]++;               /* histogram */
  for (int i = 0; i < N; i++) {                                /* scratch */
    for (int k = 0; k < 8; k++) scratch[k] = b[i] + k;
    double s = 0;
    for (int k = 0; k < 8; k++) s += scratch[k] * scratch[7 - k];
    t[i] = s;
  }
  for (int i = 0; i < N; i++)                                  /* largest */
    if (a[i] > best) best = a[i];
  int found = -1;
  for (int i = 0; i < N; i++)                                  /* search */
    if (b[i] == 77) { found = i; break; }
  double last = 0;
  for (int i = 0; i < N; i++) {                                /* smooth */
    a[i] = 0.5 * (b[i] + last);
    last = a[i];
  }
  Node *head = 0;
  for (int i = 0; i < 100; i++) { Node *n = malloc(sizeof *n); n->value = i; n->next = head; head = n; }
  printf("%g %g %d %d %ld %g\n", sum, best, counts[3], found, total_of(head), a[5] + t[9]);
}
