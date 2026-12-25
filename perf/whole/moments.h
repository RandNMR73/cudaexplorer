// Labels, slow moments and locks for perf/whole. Part of watch.c, whose rules hold here too: no malloc, no lock.
//
// Nothing here is written down each time it happens. Each thread adds up what it did, by label and by lock, in the boxes of perf/parts.py, and writes the sums when it ends.
// One by one are written: the first 2,000 of each label, then fewer and fewer at random, and always the slowest. The last things a thread did are kept in a ring, which is
// written only when a region turned out slow, and for a few ordinary ones to compare with. Holding a lock is written one by one only when somebody waited for it.
#include "../labels/perf_label.h"
#include <os/signpost.h>

enum { R_LABEL = 48, R_SUM, R_REGION, R_MOMENT, R_RING, R_HOLD, R_ORDER, R_GONE, R_OPEN, R_LOCK_NAME, R_FULL, R_EACH };
enum { S_REGION = 1, S_GAP, S_VALUE, S_HELD, S_WAIT };
enum { F_SLOW = 1, F_DRAWN = 2, F_COUNTED = 4, F_FAULTS = 8, F_KEYED = 16, F_CROSSED = 32, F_FRAME = 64, F_NVTX = 128, F_AGAIN = 256 };
enum { G_CALL, G_REGION, G_HOLD, G_EVENT, G_VALUE };
#define LABELS 4096
#define SUMS 128
#define PLACES 512
#define BOXES 400
#define SLOWEST 16
#define DEEP 64
#define HELD 32
#define RING 2048
#define RING_OUT 1500
#define EACH_ONE 2000               // regions of a label a thread writes before it begins to draw
#define KEYED 1024
#define MANY_LOCKS 20               // sums written out this often: a program with a lock for every object. From then on they are added up by line

extern int thread_selfcounts(uint32_t kind, void *to, size_t n);     // 4: instructions, cycles, user and kernel time of this thread, for the fast cores and then the efficient ones

typedef struct {
    uint64_t key, a, site, stack, count, total, min, max, n, least;
    double d[3];                    // of values: sum, least, most
    uint32_t kind, inner;
    uint64_t top[SLOWEST], waited[64];
    uint32_t hist[BOXES];
} Sum;
typedef struct { uint64_t t0, key, faults, c[8]; int64_t number; uint32_t id, flags; } Region;
typedef struct { uint64_t p, t0, site, stack; Sum *sum; uint32_t mode, epoch; } Held;
typedef struct { uint64_t t0, what, a, b; } Lately;
typedef struct {
    int deep, over, held_n, held_over;
    uint32_t used, epoch, orders, rings;
    uint64_t dice, strays, turn, waits[64];
    Region open[DEEP];
    Held held[HELD];
    uint32_t pairs[1024];
    uint8_t place[PLACES];
    Lately ring[RING];
    Sum sums[SUMS];
} Moments;

static struct { _Atomic uint64_t hash; _Atomic uint64_t last; _Atomic uint32_t ready; uint32_t line, from; char name[128], file[232]; } labels[LABELS];
static struct { _Atomic uint64_t key; uint64_t tid; Region r; uint64_t waits[64]; } keyed[KEYED];
static _Atomic uint8_t ordered[4096];           // locks that were taken in some order: their end is written down, because another can come to live at the same address
static _Atomic uint32_t no_room;
static int labelled;                             // 0 when PERF_WHOLE_MOMENTS is 0, to measure what this costs

static inline uint64_t ns(uint64_t ticks) { return ticks * 125 / 3; }
static inline int box(uint64_t v) {              // perf/parts.py, bucket()
    if (v < 16) return (int)v;
    int e = 60 - __builtin_clzll(v), b = e * 8 + (int)(v >> e);
    return b < BOXES ? b : BOXES - 1;
}
static inline Moments *moments(T *t) {
    if (__builtin_expect(!t->m, 0) && labelled) t->m = ours(sizeof(Moments), 0);
    return t->m;
}
static inline T *quick(void) {                  // for what happens very often: no slot is made for a thread that is ending
    T *t;
    return on && (t = pthread_getspecific(key)) && t->generation == generation && !t->busy && !t->forking ? t : 0;
}

// --- sums ---

static void sum_out(T *t, uint64_t tid, Sum *s) {
    uint64_t w[14 + 64 + BOXES];
    int n = 14, waits = 0, boxes = 0;
    for (int i = 0; i < 64; i++) if (s->waited[i]) { w[n++] = (uint64_t)i << 56 | s->waited[i]; waits++; }
    for (int i = 0; i < BOXES; i++) if (s->hist[i]) { w[n++] = (uint64_t)i << 40 | s->hist[i]; boxes++; }
    uint64_t first[14] = {s->kind | (uint64_t)s->inner << 32, tid, s->a, s->stack, s->count, s->total, s->min, s->max, s->n, 0, 0, 0, (uint64_t)waits | (uint64_t)boxes << 32, s->site};
    memcpy(first + 9, s->d, 24);
    memcpy(w, first, sizeof first);
    put(t, R_SUM, w, n, 0, 0);
}
static void sums_out(T *t, uint64_t tid, Moments *m) {
    for (uint32_t i = 0; i < m->used; i++) sum_out(t, tid, &m->sums[i]);
}
static void sums_clear(Moments *m) {
    memset(m->sums, 0, sizeof(Sum) * m->used);
    memset(m->place, 0, sizeof m->place);
    m->used = 0;
    m->epoch++;
}
static Sum *sum_of(T *t, Moments *m, uint32_t kind, uint64_t a, uint64_t site) {
    uint64_t k = mix(mix(kind * 0x9E3779B97F4A7C15ull, a), site) | 1;
    uint32_t at = (uint32_t)(k >> 40) & (PLACES - 1);
    for (;; at = (at + 1) & (PLACES - 1)) {
        uint32_t i = m->place[at];
        if (!i) break;
        if (m->sums[i - 1].key == k) return &m->sums[i - 1];
    }
    if (m->used == SUMS) {
        sums_out(t, t->tid, m);
        sums_clear(m);
        at = (uint32_t)(k >> 40) & (PLACES - 1);
    }
    Sum *s = &m->sums[m->used++];
    m->place[at] = (uint8_t)m->used;
    s->key = k; s->a = a; s->site = site; s->kind = kind; s->min = ~0ull;
    return s;
}
static inline void sum_add(Sum *s, uint64_t v) {
    s->count++;
    s->total += v;
    if (v < s->min) s->min = v;
    if (v > s->max) s->max = v;
    s->hist[box(v)]++;
}
static inline uint32_t draw(Moments *m) {
    uint64_t x = m->dice;
    x ^= x << 13; x ^= x >> 7; x ^= x << 17;
    m->dice = x;
    return (uint32_t)(x >> 32);
}
static inline int chosen_one(Moments *m, uint64_t count) { return count <= EACH_ONE || draw(m) % (count / EACH_ONE + 1) == 0; }
static inline void lately(Moments *m, uint64_t t0, uint64_t dt, int type, uint32_t kind, uint64_t a, uint64_t b) {
    m->ring[m->turn++ & (RING - 1)] = (Lately){t0, (dt >> 40 ? (1ull << 40) - 1 : dt) | (uint64_t)kind << 40 | (uint64_t)type << 60, a, b};
}

// --- the names of labels ---

static void label_out(T *t, uint32_t i) {
    char both[364];
    size_t a = strlen(labels[i].name), b = strlen(labels[i].file);
    memcpy(both, labels[i].name, a);
    memcpy(both + a, labels[i].file, b);
    PUTS(t, R_LABEL, both, a + b, i, a, labels[i].line, labels[i].from);
}
static uint32_t label_id(const char *name, const char *file, int line, int from) {
    char s[128];
    if (!name || !strlcpy(s, name, sizeof s)) strlcpy(s, "(no name)", sizeof s);
    uint64_t h = 1469598103934665603ull;
    for (const char *c = s; *c; c++) h = mix(h, (uint8_t)*c);
    h |= 1;
    for (uint32_t i = 0, at = (uint32_t)(h >> 40) & (LABELS - 1); i < 64; i++, at = (at + 1) & (LABELS - 1)) {
        if (!at) continue;                      // 0 means none
        uint64_t none = 0;
        if (labels[at].hash == h) return at;
        if (labels[at].hash || !atomic_compare_exchange_strong(&labels[at].hash, &none, h)) { if (none == h) return at; continue; }
        strlcpy(labels[at].name, s, sizeof labels[at].name);
        strlcpy(labels[at].file, file ? file : "", sizeof labels[at].file);
        labels[at].line = line;
        labels[at].from = from;
        atomic_store(&labels[at].ready, 1);
        T *t = on ? me() : 0;
        if (t && !t->forking) label_out(t, at);
        return at;
    }
    atomic_fetch_add(&no_room, 1);
    return LABELS - 1;                          // too many names: they are added up as one, and the answer says so
}
// "step 12" and "ProfilerStep#12" are a name and a number. Only for labels other tools' calls give, where the name is made anew each time.
static uint32_t label_split(const char *text, int from, int64_t *number) {
    char s[128];
    *number = PERF_NONE;
    if (!text) return label_id(0, 0, 0, from);
    size_t n = strlcpy(s, text, sizeof s), i;
    if (n >= sizeof s) n = sizeof s - 1;
    for (i = n; i && s[i - 1] >= '0' && s[i - 1] <= '9'; i--) {}
    if (i < n && n - i < 18 && i > 1 && strchr(" #:=_", s[i - 1])) {
        *number = strtoll(s + i, 0, 10);
        for (i--; i > 1 && strchr(" #:=_", s[i - 1]); i--) {}
        s[i] = 0;
    }
    return label_id(s, 0, 0, from);
}

// --- regions ---

static void region_in(T *t, Moments *m, Region *r, uint32_t id, int64_t number, uint32_t flags) {
    Sum *s = sum_of(t, m, S_REGION, id, 0);
    r->id = id; r->number = number; r->flags = flags; r->key = 0;
    if (s->count < 64 || s->total > s->count * 300000) {        // a look costs 0.3 us, and the faults up to 3 us: not for regions they would swamp
        task_events_info_data_t e;
        mach_msg_type_number_t n = TASK_EVENTS_INFO_COUNT;
        if (!task_info(mach_task_self(), TASK_EVENTS_INFO, (task_info_t)&e, &n)) { r->faults = (uint32_t)e.faults; r->flags |= F_FAULTS; }
    }
    if ((s->count < 64 || s->total > s->count * 30000) && !thread_selfcounts(4, r->c, sizeof r->c)) r->flags |= F_COUNTED;
    r->t0 = now();
}
static void ring_out(T *t, Moments *m, Region *r, uint64_t t1) {
    uint64_t from = m->turn, least = m->turn > RING ? m->turn - RING : 0;
    while (from > least && m->ring[(from - 1) & (RING - 1)].t0 >= r->t0) from--;
    uint64_t n = m->turn - from, lost = from == least && least > 0;
    if (!n || m->rings++ > 400) return;
    if (n > RING_OUT) { from = m->turn - RING_OUT; n = RING_OUT; lost = 1; }
    uint8_t *p = space(t, 8 + 32 + n * sizeof(Lately));
    if (!p) return;
    uint64_t w[4] = {r->t0, t1, r->id, lost};
    memcpy(p + 8, w, 32);
    for (uint64_t i = 0; i < n; i++) memcpy(p + 40 + i * sizeof(Lately), &m->ring[(from + i) & (RING - 1)], sizeof(Lately));
    atomic_store_explicit((_Atomic uint64_t *)p, R_RING | (uint64_t)(5 + n * 4) << 16, memory_order_release);
}
static void region_out(T *t, Moments *m, Region *r, uint64_t t1, uint64_t from_tid) {
    uint64_t c[8], w[20], d = ns(t1 - r->t0);
    if (r->flags & F_CROSSED) r->flags &= ~F_COUNTED;
    if (r->flags & F_COUNTED && thread_selfcounts(4, c, sizeof c)) r->flags &= ~F_COUNTED;
    Sum *s = sum_of(t, m, S_REGION, r->id, 0);
    sum_add(s, d);
    int slow = 0;
    if (d > s->least) {
        int k = 0;
        for (int i = 1; i < SLOWEST; i++) if (s->top[i] < s->top[k]) k = i;
        s->top[k] = d;
        s->least = d;
        for (int i = 0; i < SLOWEST; i++) if (s->top[i] < s->least) s->least = s->top[i];
        slow = s->count > 20 && (double)d * s->count > 1.5 * s->total;
    }
    if (slow || chosen_one(m, s->count)) {
        if (slow) r->flags |= F_SLOW;
        if (s->count > EACH_ONE) r->flags |= F_DRAWN;
        int n = 5;
        w[0] = r->t0; w[1] = t1; w[2] = r->id | (uint64_t)r->flags << 32; w[3] = (uint64_t)r->number; w[4] = from_tid;
        if (r->flags & F_COUNTED) for (int i = 0; i < 8; i++) w[n++] = c[i] - r->c[i];
        if (r->flags & F_FAULTS) {
            task_events_info_data_t e;
            mach_msg_type_number_t k = TASK_EVENTS_INFO_COUNT;
            w[n++] = task_info(mach_task_self(), TASK_EVENTS_INFO, (task_info_t)&e, &k) ? 0 : (uint32_t)e.faults - (uint32_t)r->faults;
        }
        put(t, R_REGION, w, n, 0, 0);
        if (slow || (s->count > 20 && s->count <= 28)) ring_out(t, m, r, t1);
    }
    if (m->deep) lately(m, r->t0, t1 - r->t0, G_REGION, 0, r->id, (uint64_t)r->number);
}
static T *label_in(Moments **m) {
    T *t = on ? me() : 0;
    if (!t || t->busy || t->forking || !(*m = moments(t))) return 0;
    if (!(*m)->dice) (*m)->dice = mix(now(), t->tid) | 1;
    t->busy = 1;
    return t;
}
static void push(uint32_t id, int64_t number, uint32_t flags, uint64_t domain) {
    Moments *m;
    T *t = label_in(&m);
    if (!t) return;
    if (m->deep == DEEP) m->over++;
    else {
        region_in(t, m, &m->open[m->deep], id, number, flags);
        m->open[m->deep++].key = domain;
    }
    t->busy = 0;
}
static void pop(uint32_t id, uint32_t flags, uint64_t domain, uint64_t t1) {
    Moments *m;
    T *t = label_in(&m);
    if (!t) return;
    int i = m->deep - 1;
    if (m->over) m->over--;
    else {
        while (i >= 0 && !(flags & F_NVTX ? m->open[i].flags & F_NVTX && m->open[i].key == domain : m->open[i].id == id && !(m->open[i].flags & F_NVTX))) i--;
        if (i < 0) m->strays++;
        else {
            Region r = m->open[i];
            m->deep--;
            memmove(&m->open[i], &m->open[i + 1], (m->deep - i) * sizeof r);
            region_out(t, m, &r, t1, t->tid);
        }
    }
    t->busy = 0;
}
static uint32_t h_name(const char *name, const char *file, int line) { return label_id(name, file, line, 0); }
static void h_begin(uint32_t id, int64_t number) { push(id, number, 0, 0); }
static void h_end(uint32_t id) { pop(id, 0, 0, now()); }
static void h_frame(uint32_t id, int64_t number) {
    uint64_t t1 = now();
    T *t = quick();
    Moments *m = t ? t->m : 0;
    for (int i = 0; m && i < m->deep; i++) if (m->open[i].id == id && m->open[i].flags & F_FRAME) { pop(id, 0, 0, t1); break; }
    push(id, number, F_FRAME, 0);
}
static void moment(uint32_t id, int type, int64_t number, double v) {
    uint64_t at = now();
    Moments *m;
    T *t = label_in(&m);
    if (!t) return;
    Sum *s = sum_of(t, m, type == G_EVENT ? S_GAP : S_VALUE, id, 0);
    uint64_t w[3] = {at, id | (uint64_t)type << 32, (uint64_t)number};
    if (type == G_EVENT) {
        uint64_t was = atomic_exchange(&labels[id & (LABELS - 1)].last, at);
        if (was && was < at) sum_add(s, ns(at - was));
    } else {
        if (!s->n || v < s->d[1]) s->d[1] = v;
        if (!s->n || v > s->d[2]) s->d[2] = v;
        s->d[0] += v;
        memcpy(&w[2], &v, 8);
    }
    if (chosen_one(m, ++s->n)) put(t, R_MOMENT, w, 3, 0, 0);
    if (m->deep) lately(m, at, 0, type, 0, id, w[2]);
    t->busy = 0;
}
static void h_event(uint32_t id, int64_t number) { moment(id, G_EVENT, number, 0); }
static void h_value(uint32_t id, double v) { moment(id, G_VALUE, 0, v); }

// Regions with a key: begun and ended anywhere, several of one name at once.
static void key_in(uint32_t id, uint64_t k, int64_t number, uint32_t flags) {
    Moments *m;
    T *t = label_in(&m);
    if (!t) return;
    uint32_t i, at = (uint32_t)(k >> 40);
    for (i = 0; i < 16; i++) {
        uint64_t none = 0;
        if (atomic_compare_exchange_strong(&keyed[(at + i) & (KEYED - 1)].key, &none, 2)) break;
    }
    if (i == 16) atomic_fetch_add(&no_room, 1);
    else {
        uint32_t x = (at + i) & (KEYED - 1);
        keyed[x].tid = t->tid;
        memcpy(keyed[x].waits, m->waits, sizeof m->waits);
        region_in(t, m, &keyed[x].r, id, number, flags | F_KEYED);
        atomic_store(&keyed[x].key, k);
    }
    t->busy = 0;
}
static void key_out(uint64_t k) {
    uint64_t t1 = now();
    Moments *m;
    T *t = label_in(&m);
    if (!t) return;
    uint32_t i, at = (uint32_t)(k >> 40);
    for (i = 0; i < 16; i++) {
        uint32_t x = (at + i) & (KEYED - 1);
        uint64_t want = k;
        if (keyed[x].key != k || !atomic_compare_exchange_strong(&keyed[x].key, &want, 2)) continue;
        Region r = keyed[x].r;
        uint64_t tid = keyed[x].tid;
        if (tid != t->tid) r.flags |= F_CROSSED;
        else {
            Sum *s = sum_of(t, m, S_REGION, r.id, 0);
            for (int j = 0; j < 64; j++) s->waited[j] += m->waits[j] - keyed[x].waits[j];
        }
        atomic_store(&keyed[x].key, 0);
        region_out(t, m, &r, t1, tid);
        break;
    }
    if (i == 16) m->strays++;
    t->busy = 0;
}
static uint64_t key_for(uint64_t who, uint64_t key_) { return mix(mix(0x9E3779B97F4A7C15ull, who), key_) | 4; }
static void h_begin_key(uint32_t id, uint64_t k, int64_t number) { key_in(id, key_for(id, k), number, 0); }
static void h_end_key(uint32_t id, uint64_t k) { key_out(key_for(id, k)); }
static void h_lock_name(const void *p, const char *name) {
    T *t = on ? me() : 0;
    if (t && !t->forking && name) PUTS(t, R_LOCK_NAME, name, strnlen(name, 200), (uint64_t)p);
}
static const struct perf_hooks hooks = {1, h_name, h_begin, h_end, h_frame, h_event, h_value, h_begin_key, h_end_key, h_lock_name};
__attribute__((visibility("default"))) const struct perf_hooks *perf_label_hooks(void) { return on && labelled ? &hooks : 0; }
// For the Python file that reads PyTorch's record_function: the text is made anew each time, with the step's number in it.
__attribute__((visibility("default"))) uint32_t perf_label_text(const char *text) { int64_t n; uint32_t id = label_split(text, 4, &n); push(id, n, 0, 0); return id; }

// What a call that waited adds to the regions around it. Called by out().
static inline void waited_in(T *t, int kind, uint64_t t0, uint64_t dt, uint64_t a, uint64_t bytes, void *frame) {
    int lock = kind == K_mutex || kind == K_rwlock || kind == K_unfair_lock || kind == K_cond || kind == K_semaphore;
    Moments *m = lock ? moments(t) : t->m;                      // a thread's first act can be to wait for a lock
    if (!m) return;
    m->waits[kind & 63] += dt;
    if (m->deep) {
        for (int i = 0; i < m->deep; i++) {
            int again = 0;
            for (int j = 0; j < i; j++) again |= m->open[j].id == m->open[i].id;
            if (!again) sum_of(t, m, S_REGION, m->open[i].id, 0)->waited[kind & 63] += dt;
        }
        lately(m, t0, dt, G_CALL, kind, a, bytes);
    }
    if (lock) {
        Sum *s = sum_of(t, m, S_WAIT, m->epoch > MANY_LOCKS ? 0 : a, place_key(t, frame));
        if (!s->stack) { s->stack = stack_of(t, frame); s->inner = kind; }
        sum_add(s, ns(dt));
    }
}

// --- locks that are held ---

static void order_out(T *t, Moments *m, Held *h) {
    int fresh = 0;
    for (int i = 0; i < m->held_n - 1; i++) {
        uint32_t k = (uint32_t)(mix(m->held[i].p, h->p) >> 32) | 1, *at = &m->pairs[k >> 22];
        if (m->held[i].p != h->p && *at != k) { *at = k; fresh = 1; }
    }
    if (!fresh || m->orders++ > 4000) return;
    uint64_t w[4 + HELD * 3];
    int n = 4;
    w[0] = now(); w[1] = h->p; w[2] = h->stack; w[3] = h->mode;
    atomic_store(&ordered[bucket((void *)h->p)], 1);
    for (int i = 0; i < m->held_n - 1; i++) {
        w[n++] = m->held[i].p; w[n++] = m->held[i].stack; w[n++] = m->held[i].mode;
        atomic_store(&ordered[bucket((void *)m->held[i].p)], 1);
    }
    put(t, R_ORDER, w, n, 0, 0);
}
enum { H_ALONE, H_READ, H_WRITE, H_TRIED = 4 };         // how a lock is held; TRIED: it wouldn't have waited, so taking it can't be part of a deadlock
static void lock_in(const void *p, uint32_t mode, void *frame) {
    T *t = quick();
    Moments *m = t ? moments(t) : 0;
    if (!m) return;
    if (m->held_n == HELD) { m->held_over++; return; }
    Held *h = &m->held[m->held_n++];
    int e = errno, again = 0;
    for (int i = 0; i < m->held_n - 1; i++) again |= m->held[i].p == (uint64_t)p;
    h->p = (uint64_t)p; h->mode = mode | (again ? F_AGAIN : 0); h->sum = 0; h->stack = 0;
    if (!again) {
        h->site = place_key(t, frame);
        Sum *s = sum_of(t, m, S_HELD, m->epoch > MANY_LOCKS ? 0 : h->p, h->site);
        if (!s->stack) { t->busy = 1; s->stack = stack_of(t, frame); s->inner = mode & 3; t->busy = 0; }
        h->sum = s; h->epoch = m->epoch; h->stack = s->stack;
        if (m->held_n > 1 && !(mode & H_TRIED)) order_out(t, m, h);
    }
    h->t0 = now();
    errno = e;
}
static void lock_out(const void *p) {
    T *t = quick();
    Moments *m = t ? t->m : 0;
    if (!m || (!m->held_n && !m->held_over)) return;
    int i = m->held_n - 1;
    while (i >= 0 && m->held[i].p != (uint64_t)p) i--;
    if (i < 0) { if (m->held_over) m->held_over--; return; }
    Held h = m->held[i];
    m->held_n--;
    if (i < m->held_n) memmove(&m->held[i], &m->held[i + 1], (m->held_n - i) * sizeof h);
    if (h.mode & F_AGAIN) return;
    uint64_t t1 = now(), d = t1 - h.t0;
    Sum *s = h.epoch == m->epoch ? h.sum : sum_of(t, m, S_HELD, m->epoch > MANY_LOCKS ? 0 : h.p, h.site);
    if (!s->stack) { s->stack = h.stack; s->inner = h.mode & 3; }
    sum_add(s, ns(d));
    if (atomic_load_explicit(&waiting_on[bucket(p)], memory_order_relaxed)) PUT(t, R_HOLD, h.t0, t1, h.p, h.stack, h.mode);
    if (m->deep && d > 120) lately(m, h.t0, d, G_HOLD, 0, h.p, h.stack);
}
static void lock_gone(const void *p) {
    if (!on || !ordered[bucket(p)]) return;
    T *t = quick();
    if (t) PUT(t, R_GONE, now(), (uint64_t)p);
}

// --- NVTX. Its header looks for the library in NVTX_INJECTION64_PATH and asks it to fill in a table of functions ---

typedef struct { uint16_t version, size; uint32_t category; int32_t color_type; uint32_t color; int32_t payload_type, reserved; uint64_t payload; int32_t message_type; const void *message; } NvtxEvent;
typedef struct { size_t size; int (*functions)(int module, void (***table[])(void), unsigned *n); } NvtxTable;
#define NVTX_STRING 0x4e56545800000000ull
static _Atomic uint64_t nvtx_next;
static const char *narrow(const wchar_t *w, char *to, size_t n) {
    size_t i = 0;
    for (; w && w[i] && i < n - 1; i++) to[i] = w[i] < 128 ? (char)w[i] : '?';
    to[i] = 0;
    return to;
}
static int is_ours(uint64_t handle) { return (handle & ~0xFFFFFFFFull) == NVTX_STRING && (uint32_t)handle; }
static uint32_t nvtx_label(uint64_t domain, const char *text, int64_t *number) {
    char s[256];
    if (!is_ours(domain)) return label_split(text, 1, number);
    snprintf(s, sizeof s, "%s: %s", labels[domain & (LABELS - 1)].name, text ? text : "(no name)");
    return label_split(s, 1, number);
}
static uint32_t nvtx_event(uint64_t domain, const NvtxEvent *e, int64_t *number) {
    char s[128];
    const char *text = 0;
    if (e && e->message_type == 1) text = e->message;
    if (e && e->message_type == 2) text = narrow(e->message, s, sizeof s);
    if (e && e->message_type == 3 && is_ours((uint64_t)e->message)) text = labels[(uint64_t)e->message & (LABELS - 1)].name;
    uint32_t id = nvtx_label(domain, text, number);
    if (e && *number == PERF_NONE && (e->payload_type == 1 || e->payload_type == 2)) *number = (int64_t)e->payload;
    return id;
}
static uint64_t n_text(const char *s) { return NVTX_STRING | label_id(s, 0, 0, 2); }
static uint64_t n_wide(const wchar_t *w) { char s[128]; return n_text(narrow(w, s, sizeof s)); }
static void n_mark(uint64_t d, const NvtxEvent *e) { int64_t n; uint32_t id = nvtx_event(d, e, &n); h_event(id, n); }
static uint64_t n_start(uint64_t d, const NvtxEvent *e) {
    int64_t n;
    uint32_t id = nvtx_event(d, e, &n);
    uint64_t k = atomic_fetch_add(&nvtx_next, 1) + 1;
    key_in(id, key_for(NVTX_STRING, k), n, F_NVTX);
    return k;
}
static void n_stop(uint64_t d, uint64_t k) { (void)d; key_out(key_for(NVTX_STRING, k)); }
static int n_push(uint64_t d, const NvtxEvent *e) { int64_t n; uint32_t id = nvtx_event(d, e, &n); push(id, n, F_NVTX, d); return 0; }
static int n_pop(uint64_t d) { pop(0, F_NVTX, d, now()); return 0; }
#define PLAIN_TEXT(type, text) NvtxEvent e = {.message_type = type, .message = text}
static void n0_mark(const NvtxEvent *e) { n_mark(0, e); }
static void n0_mark_a(const char *s) { PLAIN_TEXT(1, s); n_mark(0, &e); }
static void n0_mark_w(const wchar_t *s) { PLAIN_TEXT(2, s); n_mark(0, &e); }
static uint64_t n0_start(const NvtxEvent *e) { return n_start(0, e); }
static uint64_t n0_start_a(const char *s) { PLAIN_TEXT(1, s); return n_start(0, &e); }
static uint64_t n0_start_w(const wchar_t *s) { PLAIN_TEXT(2, s); return n_start(0, &e); }
static void n0_stop(uint64_t k) { n_stop(0, k); }
static int n0_push(const NvtxEvent *e) { return n_push(0, e); }
static int n0_push_a(const char *s) { PLAIN_TEXT(1, s); return n_push(0, &e); }
static int n0_push_w(const wchar_t *s) { PLAIN_TEXT(2, s); return n_push(0, &e); }
static int n0_pop(void) { return n_pop(0); }
static uint64_t n_string(uint64_t d, const char *s) { (void)d; return n_text(s); }
static uint64_t n_string_w(uint64_t d, const wchar_t *s) { (void)d; return n_wide(s); }
__attribute__((visibility("default"))) int InitializeInjectionNvtx2(const void *(*table)(uint32_t)) {
    if (!on || !labelled) return 0;
    const NvtxTable *t = table(1);
    if (!t || t->size < sizeof *t) return 0;
    void *core[] = {0, n0_mark, n0_mark_a, n0_mark_w, n0_start, n0_start_a, n0_start_w, n0_stop, n0_push, n0_push_a, n0_push_w, n0_pop};
    void *core2[] = {0, n_mark, n_start, n_stop, n_push, n_pop, 0, 0, 0, 0, n_string, n_string_w, n_text, n_wide};
    void (***to)(void);
    unsigned n = 0;
    if (t->functions(1, (void *)&to, &n)) for (unsigned i = 1; i < n && i < sizeof core / 8; i++) if (core[i] && to[i]) *to[i] = (void (*)(void))core[i];
    if (t->functions(5, (void *)&to, &n)) for (unsigned i = 1; i < n && i < sizeof core2 / 8; i++) if (core2[i] && to[i]) *to[i] = (void (*)(void))core2[i];
    return 1;
}

// --- Apple's signposts. Only the program's own: the system's libraries have thousands ---

extern const void *_dyld_get_shared_cache_range(size_t *n);
static int from_the_system(const void *p) {
    static uintptr_t low, high;
    if (!high) {
        size_t n = 0;
        low = (uintptr_t)_dyld_get_shared_cache_range(&n);
        high = low + n + 1;
    }
    return (uintptr_t)p >= low && (uintptr_t)p < high;
}
static bool w_os_signpost_enabled(os_log_t log) { return os_signpost_enabled(log) || (on && labelled && log != OS_LOG_DISABLED); }
extern void _os_signpost_emit_with_name_impl(void *, os_log_t, os_signpost_type_t, os_signpost_id_t, const char *, const char *, uint8_t *, uint32_t);
static void w__os_signpost_emit_with_name_impl(void *dso, os_log_t log, os_signpost_type_t type, os_signpost_id_t spid, const char *name, const char *format, uint8_t *buf, uint32_t n) {
    if (on && labelled && name && !from_the_system(dso)) {
        uint32_t id = label_id(name, 0, 0, 3);
        uint64_t k = key_for((uint64_t)log ^ id, spid);
        if (type == OS_SIGNPOST_EVENT) h_event(id, PERF_NONE);
        if (type == OS_SIGNPOST_INTERVAL_BEGIN) key_in(id, k, PERF_NONE, 0);
        if (type == OS_SIGNPOST_INTERVAL_END) key_out(k);
    }
    if (os_signpost_enabled(log)) _os_signpost_emit_with_name_impl(dso, log, type, spid, name, format, buf, n);
}

// --- the end of a thread, of the program, and a fork ---

static void moments_out(T *t, T *of) {
    Moments *m = of->m;
    if (!m) return;
    sums_out(t, of->tid, m);
    for (int i = 0; i < m->deep; i++) if (!(m->open[i].flags & F_FRAME)) PUT(t, R_OPEN, m->open[i].t0, m->open[i].id, of->tid, (uint64_t)m->open[i].number);
    if (m->over || m->strays) PUT(t, R_FULL, 0, m->over, m->strays);
}
static void moments_reset(T *t) {               // the slot has a new thread, or the process is a new one
    Moments *m = t->m;
    if (!m) return;
    if (m->used) sums_clear(m);
    m->deep = m->over = m->held_n = m->held_over = 0;
    m->orders = m->rings = m->epoch = 0;
    m->strays = m->turn = 0;
    memset(m->waits, 0, sizeof m->waits);
    memset(m->pairs, 0, sizeof m->pairs);
}
static void moments_end(T *t) {
    for (int i = 0; i < KEYED; i++) if (keyed[i].key > 2) PUT(t, R_OPEN, keyed[i].r.t0, keyed[i].r.id, keyed[i].tid, (uint64_t)keyed[i].r.number);
    if (no_room) PUT(t, R_FULL, no_room, 0, 0);
}
static void moments_fork(void) {
    memset((void *)keyed, 0, sizeof keyed);
    memset((void *)ordered, 0, sizeof ordered);
    no_room = 0;
    T *t = me();
    for (uint32_t i = 1; t && i < LABELS; i++) {
        labels[i].last = 0;
        if (labels[i].ready) label_out(t, i);
    }
}
static void moments_start(void) {
    const char *no = getenv("PERF_WHOLE_MOMENTS");
    labelled = !(no && *no == '0');
}
