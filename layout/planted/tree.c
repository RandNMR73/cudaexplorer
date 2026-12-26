/* A search tree whose nodes carry a description that a search doesn't need. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct Node { unsigned key; char about[88]; struct Node *left, *right; } Node;
enum { NODES = 150000, SEARCHES = 150000 };
static unsigned long long seed = 88172645463325252ull;
static unsigned next(void) { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; return (unsigned)(seed >> 20); }
static Node *add(Node *root, unsigned key) {
  Node *n = malloc(sizeof *n);
  n->key = key; n->left = n->right = 0; strcpy(n->about, "a node");
  if (!root) return n;
  for (Node *at = root;;) { Node **to = key < at->key ? &at->left : &at->right; if (!*to) { *to = n; return root; } at = *to; }
}
int main(void) {
  Node *root = 0;
  for (int i = 0; i < NODES; i++) root = add(root, next());
  long steps = 0;
  for (int i = 0; i < SEARCHES; i++) { unsigned key = next(); for (Node *n = root; n; n = key < n->key ? n->left : n->right) steps++; }
  printf("%ld %c\n", steps, root->about[0]);
}
