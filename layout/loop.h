/* loop.h: part of replay.c. Do the turns of one loop depend on each other? The loop's source was given marks: 1 the loop begins, 2 a turn begins, 3 it is over.
   For every byte (or every four, when nothing smaller is touched) the last turn that wrote and read it is kept. A turn that reads what an earlier one wrote needs
   that one to come first; one that only writes over it needs a copy of its own. Memory given back and asked for again is forgotten in between, and the stack below
   the loop's own function belongs to the turn that called there. */
typedef struct { u32 w, r, wpc, rpc; } Cellx;
typedef struct { u64 key, n; u32 lo, hi, from, to, a, b; u64 at; int kind, group, field; } Dep;
static Map shadow_of; static Cellx **shadow; static u32 nshadow = 1, shadowcap; static int unit = 4, loops;
static Dep *deps; static u32 ndeps = 1, depcap; static Map dep_of;
static u32 turn_, entry_, entries, deepest; static int inside, loop_thread = -1;
static u64 loop_sp, loop_n, loop_turns, loop_most, loop_min = ~0ull, loop_from;
static Cellx *cell(u64 a) {
  u32 *v = map_at(&shadow_of, (a >> 12) + 1);
  if (!*v) { if (nshadow >= shadowcap) shadow = grow(shadow, (shadowcap = shadowcap ? shadowcap * 2 : 1024) * sizeof *shadow); shadow[nshadow] = grab((4096 / unit) * sizeof(Cellx)); *v = nshadow++; }
  return &shadow[*v][(a & 4095) / unit];
}
static void depends(int kind, u32 from, u32 to, u32 a, u32 b, int group, int field, u64 at) {
  u64 key = mix(mix((u64)a << 32 | b) ^ ((u64)group << 20 | (u64)field << 4 | kind)) | 1;
  u32 *v = map_at(&dep_of, key), d = to - from;
  if (!*v) { if (ndeps >= depcap) deps = grow(deps, (depcap = depcap ? depcap * 2 : 256) * sizeof(Dep)); deps[ndeps] = (Dep){key, 0, d, d, from - entry_, to - entry_, a, b, at, kind, group, field}; *v = ndeps++; }
  Dep *x = &deps[*v];
  x->n++; if (d < x->lo) x->lo = d; if (d > x->hi) x->hi = d;
}
static void loop_mark(int kind, int thread) {
  if (loop_thread < 0) loop_thread = thread;
  if (thread != loop_thread) return;
  if (kind == 1 && !inside++) { entries++; entry_ = turn_ + 1; }
  if (kind == 2 && inside == 1) turn_++;
  if (kind == 3 && inside && !--inside) { u64 n = turn_ + 1 - entry_; loop_turns += n; if (n > loop_most) loop_most = n; if (n < loop_min) loop_min = n; }
}
static void loop_access(u64 a, int n, int w, u32 pc, int thread, int group, int field, u64 at) {
  if (!inside || thread != loop_thread || turn_ < entry_) return;
  loop_n++;
  if (loop_sp && a < loop_sp && a > loop_sp - (8u << 20)) return;
  int flow = 0, anti = 0, over_ = 0; u32 fw = 0, fp = 0, ar = 0, ap = 0, ow = 0, op = 0;
  for (u64 x = a & ~(u64)(unit - 1); x < a + n; x += unit) {
    Cellx *c = cell(x);
    if (!w) { if (c->w >= entry_ && c->w < turn_ && c->w) flow = 1, fw = c->w, fp = c->wpc; c->r = turn_; c->rpc = pc; }
    else {
      if (c->r >= entry_ && c->r < turn_ && c->r) anti = 1, ar = c->r, ap = c->rpc;
      if (c->w >= entry_ && c->w < turn_ && c->w) over_ = 1, ow = c->w, op = c->wpc;
      c->w = turn_; c->wpc = pc;
    }
  }
  if (flow) depends(1, fw, turn_, fp, pc, group, field, at);
  if (anti) depends(2, ar, turn_, ap, pc, group, field, at);
  if (over_) depends(3, ow, turn_, op, pc, group, field, at);
}
static void loop_forget(u64 a, u64 n) {         /* a new block: what stood there before is over */
  if (!inside || n > 1u << 28) return;
  for (u64 x = a & ~(u64)(unit - 1); x < a + n; x += unit) { if (!map_see(&shadow_of, (x >> 12) + 1)) { x |= 4095 & ~(unit - 1); continue; } *cell(x) = (Cellx){0, 0, 0, 0}; }
}
static void loop_say(void) {
  printf("loop %u %llu %llu %llu %llu\n", entries, loop_turns, loop_min == ~0ull ? 0 : loop_min, loop_most, loop_n);
  for (u32 i = 1; i < ndeps; i++) { Dep *d = &deps[i]; printf("dep %d %d %d %u %u %llu %u %u %u %u %llu\n", d->kind, d->group, d->field, d->a, d->b, d->n, d->lo, d->hi, d->from, d->to, d->at); }
}
