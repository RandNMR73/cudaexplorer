/* Made-up inputs, and writing down what a function left: the same code on a board's emulator and on the Mac, so the same numbers.
   Who includes this gives em_room() (memory for one buffer) and em_out(). Nothing here divides or uses floating point: on a chip without them that
   would call the same routines as the person's code, and be counted with them. */
#define MOST 48                                                     /* callplan.py has the same */
typedef unsigned long long u64;
typedef long long i64;
typedef struct Block { struct Block *next; void *at; __SIZE_TYPE__ count, size; int site; } Block;
static i64 args[MOST];
static Block *first, **last = &first, *cursor;
static unsigned state, made;
static void *em_room(__SIZE_TYPE__ bytes, Block **b);
static void em_out(const void *, unsigned bytes);

i64 em_arg(int i) { return args[i]; }
float em_real32(int i) { float f; __builtin_memcpy(&f, &args[i], 4); return f; }
double em_real64(int i) { double d; __builtin_memcpy(&d, &args[i], 8); return d; }
u64 em_save(void) { return state; }
void em_load(u64 s) { state = (unsigned)s; }
void *em_alloc(int site, __SIZE_TYPE__ count, __SIZE_TYPE__ size) {
  Block *b;
  void *at = em_room(count * size, &b);
  b->next = 0; b->at = at; b->count = count; b->size = size; b->site = site;
  *last = b; last = &b->next;
  state = ++made * 2654435761u + 1;
  return at;
}
void *em_again(void) { cursor = cursor ? cursor->next : first; return cursor->at; }
static unsigned roll(void) { state ^= state << 13; state ^= state >> 17; state ^= state << 5; return state; }
int em_int(void) { return roll() & 63; }
int em_one(int of) { return (int)((roll() >> 16) * (unsigned)of >> 16); }
int em_text(int end) { unsigned r = roll() >> 8; return end ? 0 : (r & 7) == 0 ? ' ' : 'a' + (int)((r >> 8 & 255) * 26 >> 8); }
/* 0.5 + m / 2^23, from 0.5 up to 1.5, put together from its bits */
void em_float(void *p, int size) {
  unsigned m = roll() >> 9, low = m < 1u << 22;
  if (size == 4) { unsigned v = low ? 126u << 23 | m << 1 : 127u << 23 | (m - (1u << 22)); __builtin_memcpy(p, &v, 4); }
  else if (size == 8) { u64 v = low ? 1022ull << 52 | (u64)m << 30 : 1023ull << 52 | (u64)(m - (1u << 22)) << 29; __builtin_memcpy(p, &v, 8); }
  else { unsigned short v = low ? 14 << 10 | m >> 12 : 15 << 10 | (m - (1u << 22)) >> 13; __builtin_memcpy(p, &v, 2); }
}

static char line[9 * 56];
static unsigned held;
static void em_flush(void) { if (held) em_out(line, held); held = 0; }
void em_put(char kind, i64 v) {
  line[held] = kind;
  for (int i = 0; i < 8; i++) line[held + 1 + i] = (char)((unsigned)(i < 4 ? (unsigned)v : (unsigned)((u64)v >> 32)) >> 8 * (i & 3));
  held += 9;
  if (held == sizeof line) em_flush();
}
void em_bits(char kind, const void *p, int size) { i64 v = 0; for (int i = 0; i < size; i++) ((char *)&v)[i] = ((const char *)p)[i]; em_put(kind, v); }
void em_part(int site) { em_put('P', site); }
/* Where a pointer goes: which buffer and which element, since addresses differ between machines */
void em_where(const void *p) {
  int k = 1;
  if (!p) { em_put('p', 0); return; }
  for (Block *b = first; b; b = b->next, k++) {
    const char *at = (const char *)b->at;
    if ((const char *)p < at || (const char *)p > at + b->count * b->size) continue;
    unsigned i = 0;
    for (at += b->size; at <= (const char *)p; at += b->size) { i++; __asm__ volatile("" : "+r"(at)); }        /* or the compiler makes a division of it */
    em_put('p', (i64)(((u64)k << 32) | i));
    return;
  }
  em_put('p', -1);
}
