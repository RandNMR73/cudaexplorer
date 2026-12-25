// Loaded into the person's program by perf/whole/causal.py (DYLD_INSERT_LIBRARIES), never together with watch.c.
//
// Causal profiling, as in Coz (Curtsinger and Berger, "Coz: Finding Code that Counts with Causal Profiling", SOSP 2015; github.com/plasma-umass/coz, BSD).
// To learn what a faster line would do to the whole program, every other thread is made to wait whenever that line runs. A wait of 40% of the time the
// line took leaves the others where they would be if the line had been 40% faster; the waits are then taken off the clock. The idea, the counters
// (one for the program, one for each thread), the rules for blocked threads and the names of the _coz_ functions are Coz's. The code is ours, and does
// four things in another way:
//   - no signals: one thread of ours looks at the others and holds them with thread_suspend, so no call of the program is interrupted;
//   - a look counts for the time since the look before, without what the thread was held, so a late look on a busy Mac doesn't make the delays too small;
//   - a thread that was woken takes over the clock of the one that woke it, also what that one waited too long;
//   - a wait that every running thread owes is taken off the program's clock at once and never made.
//
// The clock: `global` is how much longer the program has been made than it would have been. A thread that has served all its waits has local == global;
// global - local is what it still owes, and less than zero is what it waited too long. Time without us = real time - global.
//
// Rules: never call malloc from our own thread, never take a lock the program could hold, keep errno, and pass straight through when anything is unsure.
#include <dispatch/dispatch.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <mach/mach.h>
#include <mach/mach_time.h>
#include <mach/thread_policy.h>
#include <os/lock.h>
#include <pthread.h>
#include <semaphore.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define EXPORT __attribute__((visibility("default")))
#define FRAMES 28
#define SLOTS 16384
#define KNOWN 2048
#define POINTS 128
#define IMAGES 64
#define LINES 65536
#define LEAST 480               // 20 us, in ticks of 41.67 ns: less than this isn't worth holding a thread for, and stays owed
#define SPIN 2400               // a wait below 100 us is spun: the timer isn't that exact
#define MAGIC 0x4c5355414331ull
#define LOG_SIZE (1ull << 29)

enum rec { R_IMAGE = 1, R_SAMPLE, R_WAIT, R_TICK, R_GONE, R_EXPERIMENT, R_POINT, R_END };
enum class { C_RUN, C_LOCK, C_THREAD, C_OTHER };           // running; waiting for a lock; for another thread; for a clock, a disk or another program
enum { ST_RUN, ST_BLOCKED };

typedef struct {
    _Alignas(128) _Atomic uint64_t tid;
    _Atomic int64_t local;
    _Atomic uint64_t paying;        // since when it serves a wait by itself, or 0
    _Atomic int state;
    _Atomic uint64_t blocked;       // when it began to wait for another thread
    _Atomic int joining;            // in pthread_join, which waits in the kernel just as an unfair lock does
} T;

// What causal.py asks for: this, then `images` paths of 1024 bytes, then `rows` rows sorted by image and start.
typedef struct {
    uint64_t magic, mode, period, line, speed, length, seed, visits, nlines, nspeeds, images, rows;
    uint32_t lines[256], speeds[32];
} Ask;
enum { OBSERVE, TOTAL, MANY };
typedef struct { uint32_t image, start, end, line; } Row;

static T *all;
static _Atomic int64_t global;
static _Atomic int on, live, stopped_looking;
static _Atomic uint32_t births;
static pthread_key_t key;
static const Ask *ask;
static const Row *rows;
static const char *paths;
static struct { _Atomic uint64_t base; uint64_t size; const Row *from, *to; } images[IMAGES];
static uint64_t *out_base;
static _Atomic uint64_t out_head, dropped;
static uint64_t began;
static _Atomic uint32_t waiting_on[4096];
static struct { _Atomic uint64_t what, when; _Atomic int64_t local; } handed[4096];
static _Atomic uint32_t line_now, speed_now;        // the line of this experiment, and how much faster it is made, in thousandths
static uint64_t line_ticks[LINES], all_ticks;       // written by our thread only

typedef struct { size_t count, backoff; } Counter;
static Counter points[POINTS] __attribute__((aligned(128)));
static struct { _Atomic int used; int type, other; char name[96]; } point[POINTS];       // `other`: for a begin, the end of the same name, once it is known

static inline uint64_t now(void) { return mach_absolute_time(); }
static inline uint32_t bucket(const void *p) { return (uint32_t)(((uintptr_t)p >> 3) * 2654435761u >> 20) & 4095; }

// --- writing ---

static void put(int type, const uint64_t *w, int n, const void *more, size_t bytes) {
    if (!out_base) return;
    uint64_t words = 1 + n + (bytes + 7) / 8, at = atomic_fetch_add(&out_head, words);
    if ((at + words) * 8 > LOG_SIZE) { atomic_fetch_add(&dropped, 1); return; }
    memcpy(out_base + at + 1, w, n * 8);
    if (bytes) memcpy(out_base + at + 1 + n, more, bytes);
    atomic_store_explicit((_Atomic uint64_t *)(out_base + at), (uint64_t)type | words << 16 | (uint64_t)bytes << 40, memory_order_release);
}
#define PUT(type, more, bytes, ...) do { uint64_t w_[] = {__VA_ARGS__}; put(type, w_, sizeof w_ / 8, more, bytes); } while (0)

// --- threads ---

static T *slot(uint64_t tid, int make) {
    uint32_t h = (uint32_t)(tid * 2654435761u) % SLOTS;
    T *dead = 0;
    for (int i = 0; i < 512; i++) {
        T *t = &all[(h + i) % SLOTS];
        uint64_t had = t->tid;
        if (had == tid) return t;
        if (had == 1 && !dead) dead = t;
        if (had && i < 511) continue;
        if (!make) return 0;
        T *mine = dead ? dead : t;
        uint64_t want = dead ? 1 : 0;
        if (!dead && had) return 0;                             // full
        if (atomic_compare_exchange_strong(&mine->tid, &want, tid)) {
            mine->local = global;
            mine->paying = 0;
            mine->state = ST_RUN; mine->joining = 0;
            return mine;
        }
        return want == tid ? mine : slot(tid, make);
    }
    return 0;
}
static T *me(void) {
    if (!on) return 0;
    T *t = pthread_getspecific(key);
    if (t) return t;
    uint64_t tid;
    pthread_threadid_np(0, &tid);
    t = slot(tid, 1);
    if (t) pthread_setspecific(key, t);
    return t;
}

// Serve what this thread owes before it does anything another thread may see. (Coz: catch_up.)
static void pay(T *t) {
    if (!t || !live) return;
    int64_t owed;
    while (live && (owed = global - t->local) > LEAST) {
        uint64_t t0 = now();
        t->paying = t0;
        if (owed > SPIN) mach_wait_until(t0 + owed);
        else while ((int64_t)(now() - t0) < owed) __asm__ volatile("isb");
        uint64_t t1 = now();
        atomic_fetch_add(&t->local, (int64_t)(t1 - t0));
        t->paying = 0;
    }
}
static void hand(T *t, const void *what) {              // whoever waits for `what` goes on with our clock
    uint32_t b = bucket(what);
    handed[b].what = 0;
    handed[b].local = t->local;
    handed[b].when = now();
    handed[b].what = (uint64_t)what;
}
static void wake(const void *what) {
    if (!live) return;
    int e = errno;
    T *t = me();
    if (t) {
        pay(t);
        if (atomic_load_explicit(&waiting_on[bucket(what)], memory_order_relaxed)) hand(t, what);
    }
    errno = e;
}
static T *before(const void *what) {
    T *t = me();
    if (!t) return 0;
    int e = errno;
    pay(t);
    atomic_fetch_add(&waiting_on[bucket(what)], 1);
    t->blocked = now();
    t->state = ST_BLOCKED;
    errno = e;
    return t;
}
static void after(T *t, const void *what, int by_thread) {      // not by a thread: the time was up, so what others waited meanwhile is still owed
    if (!t) return;
    uint32_t b = bucket(what);
    atomic_fetch_sub(&waiting_on[b], 1);
    if (by_thread) t->local = handed[b].what == (uint64_t)what && handed[b].when >= t->blocked ? (int64_t)handed[b].local : (int64_t)global;
    t->state = ST_RUN;
}

// --- the calls that can wait, and those that end a wait ---

static int w_pthread_mutex_lock(pthread_mutex_t *m) {
    if (!on) return pthread_mutex_lock(m);
    int r = pthread_mutex_trylock(m);
    if (r != EBUSY) return r == 0 ? 0 : pthread_mutex_lock(m);
    T *t = before(m);
    r = pthread_mutex_lock(m);
    after(t, m, 1);
    return r;
}
static int w_pthread_mutex_unlock(pthread_mutex_t *m) { wake(m); return pthread_mutex_unlock(m); }
#define COND(name, params, args) static int w_##name params { wake(m); T *t = before(c); int r = name args; after(t, c, r != ETIMEDOUT); return r; }
COND(pthread_cond_wait, (pthread_cond_t *c, pthread_mutex_t *m), (c, m))
COND(pthread_cond_timedwait, (pthread_cond_t *c, pthread_mutex_t *m, const struct timespec *v), (c, m, v))
COND(pthread_cond_timedwait_relative_np, (pthread_cond_t *c, pthread_mutex_t *m, const struct timespec *v), (c, m, v))
static int w_pthread_cond_signal(pthread_cond_t *c) { wake(c); return pthread_cond_signal(c); }
static int w_pthread_cond_broadcast(pthread_cond_t *c) { wake(c); return pthread_cond_broadcast(c); }
static int w_pthread_rwlock_rdlock(pthread_rwlock_t *m) {
    if (!on) return pthread_rwlock_rdlock(m);
    if (pthread_rwlock_tryrdlock(m) == 0) return 0;
    T *t = before(m);
    int r = pthread_rwlock_rdlock(m);
    after(t, m, 1);
    return r;
}
static int w_pthread_rwlock_wrlock(pthread_rwlock_t *m) {
    if (!on) return pthread_rwlock_wrlock(m);
    if (pthread_rwlock_trywrlock(m) == 0) return 0;
    T *t = before(m);
    int r = pthread_rwlock_wrlock(m);
    after(t, m, 1);
    return r;
}
static int w_pthread_rwlock_unlock(pthread_rwlock_t *m) { wake(m); return pthread_rwlock_unlock(m); }
static int w_pthread_join(pthread_t p, void **v) {
    T *t = before(p);
    if (t) t->joining = 1;
    int r = pthread_join(p, v);
    if (t) t->joining = 0;
    after(t, p, 1);
    return r;
}
static int w_sem_wait(sem_t *s) {
    if (!on) return sem_wait(s);
    if (sem_trywait(s) == 0) return 0;
    T *t = before(s);
    int r = sem_wait(s);
    after(t, s, 1);
    return r;
}
static int w_sem_post(sem_t *s) { wake(s); return sem_post(s); }
static long w_dispatch_semaphore_wait(dispatch_semaphore_t s, dispatch_time_t until) {
    if (!on || until == DISPATCH_TIME_NOW) return dispatch_semaphore_wait(s, until);
    if (dispatch_semaphore_wait(s, DISPATCH_TIME_NOW) == 0) return 0;
    T *t = before(s);
    long r = dispatch_semaphore_wait(s, until);
    after(t, s, r == 0);
    return r;
}
static long w_dispatch_semaphore_signal(dispatch_semaphore_t s) { wake(s); return dispatch_semaphore_signal(s); }
static long w_dispatch_group_wait(dispatch_group_t g, dispatch_time_t until) {
    T *t = before(g);
    long r = dispatch_group_wait(g, until);
    after(t, g, r == 0);
    return r;
}
static void w_dispatch_group_leave(dispatch_group_t g) { wake(g); dispatch_group_leave(g); }
static kern_return_t w_semaphore_wait(semaphore_t s) {
    const void *p = (void *)(uintptr_t)((uint64_t)s << 3);
    T *t = before(p);
    kern_return_t r = semaphore_wait(s);
    after(t, p, 1);
    return r;
}
static kern_return_t w_semaphore_signal(semaphore_t s) { wake((void *)(uintptr_t)((uint64_t)s << 3)); return semaphore_signal(s); }
static void w_os_unfair_lock_lock(os_unfair_lock_t m) {
    if (!on) return os_unfair_lock_lock(m);
    if (os_unfair_lock_trylock(m)) return;
    T *t = before(m);
    os_unfair_lock_lock(m);
    after(t, m, 1);
}
static void w_os_unfair_lock_unlock(os_unfair_lock_t m) { wake(m); os_unfair_lock_unlock(m); }
extern int __ulock_wait(uint32_t, void *, uint64_t, uint32_t), __ulock_wake(uint32_t, void *, uint64_t);
static int w___ulock_wait(uint32_t op, void *p, uint64_t v, uint32_t us) {
    T *t = on ? pthread_getspecific(key) : 0;
    if (!on || (t && t->state == ST_BLOCKED)) return __ulock_wait(op, p, v, us);      // inside one of the calls above
    t = before(p);
    int r = __ulock_wait(op, p, v, us);
    after(t, p, r != -ETIMEDOUT);
    return r;
}
static int w___ulock_wake(uint32_t op, void *p, uint64_t v) { wake(p); return __ulock_wake(op, p, v); }

// Work given to a queue begins with the clock of whoever gave it, and serves its waits before others see that it is done.
static void begin_work(int64_t local) { T *t = me(); if (t && live) t->local = local; }
static void end_work(void) { T *t = me(); if (t) pay(t); }
static int64_t give(void) { T *t = me(); if (!t) return 0; pay(t); return t->local; }
#define ASYNC(name, params, call) static void w_##name params { \
        if (!on) { dispatch_block_t work = b; call; return; } \
        int64_t l = give(); dispatch_block_t work = ^{ begin_work(l); b(); end_work(); }; call; }
ASYNC(dispatch_async, (dispatch_queue_t q, dispatch_block_t b), dispatch_async(q, work))
ASYNC(dispatch_barrier_async, (dispatch_queue_t q, dispatch_block_t b), dispatch_barrier_async(q, work))
ASYNC(dispatch_group_async, (dispatch_group_t g, dispatch_queue_t q, dispatch_block_t b), dispatch_group_async(g, q, work))
ASYNC(dispatch_group_notify, (dispatch_group_t g, dispatch_queue_t q, dispatch_block_t b), dispatch_group_notify(g, q, work))
#define ASYNC_F(name, plain, params, call) static void w_##name params { \
        if (!on) { name plain; return; } \
        int64_t l = give(); dispatch_block_t work = ^{ begin_work(l); f(x); end_work(); }; call; }
ASYNC_F(dispatch_async_f, (q, x, f), (dispatch_queue_t q, void *x, dispatch_function_t f), dispatch_async(q, work))
ASYNC_F(dispatch_group_async_f, (g, q, x, f), (dispatch_group_t g, dispatch_queue_t q, void *x, dispatch_function_t f), dispatch_group_async(g, q, work))
static void w_dispatch_sync(dispatch_queue_t q, dispatch_block_t b) {
    if (!on) { dispatch_sync(q, b); return; }
    give();
    dispatch_sync(q, ^{ b(); end_work(); });
}
static void w_dispatch_apply(size_t n, dispatch_queue_t q, void (^b)(size_t)) {
    if (!on) { dispatch_apply(n, q, b); return; }
    int64_t l = give();
    pthread_t mine = pthread_self();
    _Atomic uint64_t seen[64];                  // dispatch_apply returns only when every step is done, so this can live here
    for (int i = 0; i < 64; i++) seen[i] = 0;
    _Atomic uint64_t *had = seen;
    dispatch_apply(n, q, ^(size_t i) {          // each thread that helps begins with the caller's clock once; from then on it has its own
        uint64_t id = (uint64_t)pthread_self();
        int have = pthread_self() == mine;
        for (int k = 0; k < 64 && !have; k++) {
            uint64_t none = 0;
            if (had[k] == id) have = 1;
            else if (atomic_compare_exchange_strong(&had[k], &none, id)) break;
        }
        if (!have) begin_work(l);
        b(i);
        end_work();
    });
}

typedef struct { void *(*f)(void *); void *arg; int64_t local; } Start;
static void *thread_main(void *p) {
    Start s = *(Start *)p;
    free(p);
    T *t = me();
    if (t) t->local = s.local;
    atomic_fetch_add(&births, 1);
    return s.f(s.arg);
}
static void thread_gone(void *p) {
    T *t = p;
    if (!on) return;
    pay(t);
    hand(t, pthread_self());
    t->tid = 1;
}
static int w_pthread_create(pthread_t *p, const pthread_attr_t *a, void *(*f)(void *), void *arg) {
    if (!on) return pthread_create(p, a, f, arg);
    Start *s = malloc(sizeof *s);
    if (!s) return pthread_create(p, a, f, arg);
    T *t = me();
    pay(t);
    *s = (Start){f, arg, t ? (int64_t)t->local : (int64_t)global};
    int r = pthread_create(p, a, thread_main, s);
    if (r) free(s);
    return r;
}

// --- marks in the program: Coz's own coz.h and its Rust crate look for these names ---

EXPORT void *_coz_get_counter(int type, const char *name) {
    if (!on || !name) return 0;
    for (int i = 0; i < POINTS; i++) {
        int none = 0;
        if (atomic_compare_exchange_strong(&point[i].used, &none, 1)) {
            strlcpy(point[i].name, name, sizeof point[i].name);
            point[i].type = type;
            point[i].other = -1;
            for (int j = 0; j < i; j++) {
                if (type == 3 && point[j].type == 2 && !strcmp(point[j].name, point[i].name)) point[j].other = i;
                if (type == 2 && point[j].type == 3 && !strcmp(point[j].name, point[i].name)) point[i].other = j;
            }
            PUT(R_POINT, point[i].name, strlen(point[i].name), (uint64_t)i, (uint64_t)type);
            point[i].used = 2;
            return &points[i];
        }
        while (point[i].used == 1) sched_yield();
        if (point[i].type == type && !strncmp(point[i].name, name, sizeof point[i].name - 1)) return &points[i];
    }
    return 0;
}
// The labels of perf/labels: perf_label.h finds this one function and calls through the table it gives. An event, a frame and the end of a region are progress.
static struct { _Atomic int used; char name[96]; _Atomic(Counter *) counter[4]; } label[POINTS];
static uint32_t l_name(const char *name, const char *file, int line) {
    (void)file; (void)line;
    for (int i = 0; i < POINTS; i++) {
        int none = 0;
        if (atomic_compare_exchange_strong(&label[i].used, &none, 1)) {
            strlcpy(label[i].name, name ? name : "?", sizeof label[i].name);
            label[i].used = 2;
            return (uint32_t)i + 1;
        }
        while (label[i].used == 1) sched_yield();
        if (name && !strncmp(label[i].name, name, sizeof label[i].name - 1)) return (uint32_t)i + 1;
    }
    return POINTS + 1;                          // one too many: it isn't counted
}
static void l_count(uint32_t id, int type) {
    if (!on || !id || id > POINTS) return;
    int e = errno;
    Counter *c = label[id - 1].counter[type];
    if (!c && (c = _coz_get_counter(type, label[id - 1].name))) label[id - 1].counter[type] = c;
    if (c) __atomic_add_fetch(&c->count, 1, __ATOMIC_RELAXED);
    pay(me());
    errno = e;
}
static void l_begin(uint32_t id, int64_t n) { (void)n; l_count(id, 2); }
static void l_end(uint32_t id) { l_count(id, 3); }
static void l_event(uint32_t id, int64_t n) { (void)n; l_count(id, 1); }
static void l_value(uint32_t id, double v) { (void)id; (void)v; }
static void l_begin_key(uint32_t id, uint64_t k, int64_t n) { (void)k; (void)n; l_count(id, 2); }
static void l_end_key(uint32_t id, uint64_t k) { (void)k; l_count(id, 3); }
static void l_lock(const void *p, const char *name) { (void)p; (void)name; }
struct perf_hooks {
    uint32_t version;
    uint32_t (*name)(const char *, const char *, int);
    void (*begin)(uint32_t, int64_t), (*end)(uint32_t), (*frame)(uint32_t, int64_t), (*event)(uint32_t, int64_t), (*value)(uint32_t, double);
    void (*begin_key)(uint32_t, uint64_t, int64_t), (*end_key)(uint32_t, uint64_t), (*lock_name)(const void *, const char *);
};
EXPORT const struct perf_hooks *perf_label_hooks(void) {
    static const struct perf_hooks table = {1, l_name, l_begin, l_end, l_event, l_event, l_value, l_begin_key, l_end_key, l_lock};
    return on ? &table : 0;
}

EXPORT void _coz_add_delays(void) { int e = errno; pay(me()); errno = e; }
static char own_wait;
EXPORT void _coz_pre_block(void) { before(&own_wait); }
EXPORT void _coz_post_block(int by_thread) { T *t = me(); if (t && t->state == ST_BLOCKED) after(t, &own_wait, by_thread); }

// --- which line an address belongs to ---

static uint32_t line_of(uint64_t pc) {
    for (int i = 0; i < (int)ask->images; i++) {
        uint64_t base = images[i].base;
        if (!base || pc < base || pc >= base + images[i].size) continue;
        uint32_t at = (uint32_t)(pc - base);
        const Row *a = images[i].from, *b = images[i].to;
        while (a < b) {
            const Row *m = a + (b - a) / 2;
            if (m->end <= at) a = m + 1; else b = m;
        }
        return a < images[i].to && a->start <= at ? a->line : 0;
    }
    return 0;
}
static void image(const struct mach_header *h, intptr_t slide) {
    Dl_info d;
    (void)slide;
    if (!on || !dladdr(h, &d) || !d.dli_fname) return;
    uint64_t size = 0;
    const struct load_command *c = (void *)((const struct mach_header_64 *)h + 1);
    for (uint32_t i = 0; i < h->ncmds; i++, c = (void *)((const char *)c + c->cmdsize))
        if (c->cmd == LC_SEGMENT_64 && !strcmp(((const struct segment_command_64 *)c)->segname, "__TEXT")) size = ((const struct segment_command_64 *)c)->vmsize;
    PUT(R_IMAGE, d.dli_fname, strlen(d.dli_fname), (uint64_t)h, size);
    for (int i = 0; i < (int)ask->images; i++)
        if (!strncmp(paths + i * 1024, d.dli_fname, 1023)) { images[i].size = size; images[i].base = (uint64_t)h; }
}

// --- our own thread: look, hold, let go ---

static struct { mach_port_t port; T *t; uint64_t used, held, lost, tid; int cls, runs, idle; } known[KNOWN];
static int count;
static mach_port_t looker;
static struct { uint64_t at; int cls, ulock; } wait_in[16];
static int waits;

static void find_waits(void) {
    static const struct { const char *name; int cls; } calls[] = {{"__psynch_mutexwait", C_LOCK}, {"__psynch_rw_rdlock", C_LOCK}, {"__psynch_rw_wrlock", C_LOCK}, {"__psynch_cvwait", C_THREAD},
        {"__ulock_wait", C_THREAD}, {"__ulock_wait2", C_THREAD}, {"semaphore_wait_trap", C_THREAD}, {"semaphore_timedwait_trap", C_THREAD}, {"__workq_kernreturn", C_THREAD}, {"semaphore_wait_signal_trap", C_THREAD}};
    for (int i = 0; i < (int)(sizeof calls / sizeof *calls); i++) {
        void *p = strcmp(calls[i].name, "__ulock_wait") ? dlsym(RTLD_DEFAULT, calls[i].name) : (void *)__ulock_wait;       // for a call we replace, dlsym gives ours
        if (!p) continue;
        wait_in[waits].at = (uint64_t)p & 0x7fffffffffull;
        wait_in[waits].cls = calls[i].cls;
        wait_in[waits++].ulock = !strncmp(calls[i].name, "__ulock", 7);
    }
}
static int class_of(uint64_t pc, uint64_t x0) {
    for (int i = 0; i < waits; i++)
        if (pc - wait_in[i].at < 32) return wait_in[i].ulock && (x0 & 0xff) == 2 ? C_LOCK : wait_in[i].cls;       // 2 is UL_UNFAIR_LOCK
    return C_OTHER;
}
static int peek(uintptr_t a, void *to, size_t n) {
    vm_size_t got = 0;
    return a > 4096 && vm_read_overwrite(mach_task_self(), a, n, (vm_address_t)to, &got) == 0 && got == n;
}
static void let_go(int k) {
    if (!known[k].held) return;
    uint64_t t = now() - known[k].held;
    atomic_fetch_add(&known[k].t->local, (int64_t)t);
    known[k].lost += t;
    known[k].held = 0;
    thread_resume(known[k].port);
}
static void forget(int k) {
    PUT(R_GONE, 0, 0, known[k].tid);
    mach_port_deallocate(mach_task_self(), known[k].port);
    known[k] = known[--count];
}
static void refresh(void) {
    thread_act_array_t list;
    mach_msg_type_number_t n;
    if (task_threads(mach_task_self(), &list, &n)) return;
    for (mach_msg_type_number_t i = 0; i < n; i++) {
        int have = list[i] == looker;
        for (int k = 0; k < count && !have; k++) have = known[k].port == list[i];
        thread_identifier_info_data_t id;
        mach_msg_type_number_t c = THREAD_IDENTIFIER_INFO_COUNT;
        T *t = 0;
        if (!have && count < KNOWN && !thread_info(list[i], THREAD_IDENTIFIER_INFO, (thread_info_t)&id, &c)) t = slot(id.thread_id, 1);
        if (!t) { mach_port_deallocate(mach_task_self(), list[i]); continue; }
        memset(&known[count], 0, sizeof known[count]);
        known[count].port = list[i];
        known[count].t = t;
        known[count].tid = id.thread_id;
        known[count].used = ~0ull;
        count++;
    }
    vm_deallocate(mach_task_self(), (vm_address_t)list, n * sizeof *list);
}
// The stack of a thread that stands still. With a table it stops at the first line of the person's own code; without one it keeps every frame.
static int walk(int k, uint64_t *w, uint32_t *line, uint64_t *x0) {
    arm_thread_state64_t s;
    mach_msg_type_number_t n = ARM_THREAD_STATE64_COUNT;
    if (thread_get_state(known[k].port, ARM_THREAD_STATE64, (thread_state_t)&s, &n)) return 0;
    int got = 0;
    uint64_t f = arm_thread_state64_get_fp(s), lr = arm_thread_state64_get_lr(s) & 0x7fffffffffull;
    *x0 = s.__x[0];
    w[got++] = arm_thread_state64_get_pc(s) & 0x7fffffffffull;
    if (ask->rows && (*line = line_of(w[0]))) return got;
    if (lr) { w[got++] = lr - 4; if (ask->rows && (*line = line_of(lr - 4))) return got; }
    while (f && !(f & 7) && got < FRAMES) {
        uintptr_t two[2];
        if (!peek(f, two, 16) || !(two[1] & 0x7fffffffffull)) break;
        uint64_t pc = (two[1] & 0x7fffffffffull) - 4;
        if (pc != w[got - 1]) { w[got++] = pc; if (ask->rows && (*line = line_of(pc))) return got; }
        if (two[0] <= f) break;
        f = two[0];
    }
    return got;
}
static void look_at(int k, uint64_t dt, uint64_t n[4]) {
    T *t = known[k].t;
    thread_extended_info_data_t x;
    mach_msg_type_number_t c = THREAD_EXTENDED_INFO_COUNT;
    if (known[k].held) { n[C_RUN]++; return; }
    if (t->tid != known[k].tid || thread_info(known[k].port, THREAD_EXTENDED_INFO, (thread_info_t)&x, &c)) { forget(k); return; }
    uint64_t used = x.pth_user_time + x.pth_system_time, w[FRAMES + 1], x0 = 0;
    uint64_t weight = known[k].lost < dt ? dt - known[k].lost : 0;
    uint32_t line = 0;
    known[k].lost = 0;
    if (x.pth_run_state != TH_STATE_RUNNING) {
        if (used != known[k].used || known[k].runs) {           // it waits somewhere new
            int got = walk(k, w, &line, &x0);
            known[k].cls = got ? class_of(w[0], x0) : C_OTHER;
            if (known[k].cls == C_LOCK && t->joining) known[k].cls = C_THREAD;
            if (ask->mode == OBSERVE) PUT(R_WAIT, w, got * 8, known[k].tid, known[k].cls);
        }
        known[k].used = used;
        known[k].runs = 0;
        // A wait that no call of ours saw. Ended by a thread: nothing is owed for it. By a clock or a disk: all of it is
        known[k].idle = known[k].cls != C_OTHER && t->state == ST_RUN;
        n[known[k].cls]++;
        return;
    }
    if (known[k].idle && t->state == ST_RUN) t->local = global;
    known[k].idle = 0;
    known[k].used = used;
    known[k].runs = 1;
    n[C_RUN]++;
    if (thread_suspend(known[k].port)) return;
    int got = walk(k, w, &line, &x0);
    thread_resume(known[k].port);
    if (!got) return;
    if (ask->mode == OBSERVE) PUT(R_SAMPLE, w, got * 8, known[k].tid, weight, used);
    all_ticks += weight;
    line_ticks[line < LINES ? line : 0] += weight;
    uint32_t speed = speed_now;
    if (live && line && line == line_now && speed) {
        int64_t d = (int64_t)(weight * speed / 1000);
        atomic_fetch_add(&t->local, d);
        atomic_fetch_add(&global, d);
    }
}
static int64_t debt(int k, uint64_t at) {
    T *t = known[k].t;
    uint64_t p = t->paying;
    return global - t->local - (known[k].held ? (int64_t)(at - known[k].held) : p && at > p ? (int64_t)(at - p) : 0);
}
static void settle(void) {
    uint64_t at = now();
    int64_t least = INT64_MAX;
    for (int k = 0; k < count; k++)
        if ((known[k].runs || known[k].held) && known[k].t->state == ST_RUN) { int64_t d = debt(k, at); if (d < least) least = d; }
    // What every running thread owes needs no wait: the program's clock goes back by it. What all of them waited too long is time the program lost: forward
    if (least != INT64_MAX && least) atomic_fetch_sub(&global, least);
    for (int k = 0; k < count; k++) {
        T *t = known[k].t;
        if (known[k].held || !known[k].runs || t->state != ST_RUN || t->paying || debt(k, at) <= LEAST) continue;
        if (thread_suspend(known[k].port)) continue;
        // It may have begun to serve its wait or to block just before it stopped. Asking for its state waits until it stands still
        arm_thread_state64_t s;
        mach_msg_type_number_t n = ARM_THREAD_STATE64_COUNT;
        if (thread_get_state(known[k].port, ARM_THREAD_STATE64, (thread_state_t)&s, &n) || t->paying || t->state != ST_RUN || t->tid != known[k].tid) { thread_resume(known[k].port); continue; }
        known[k].held = now();
    }
}

// --- experiments one after another, for programs with marks ---

static struct { int active; uint64_t from, until, ticks, length, rng; int64_t global; size_t counts[POINTS]; int64_t inside[POINTS]; uint64_t line, speed; } ex;

static uint64_t dice(void) { ex.rng ^= ex.rng << 13; ex.rng ^= ex.rng >> 7; ex.rng ^= ex.rng << 17; return ex.rng; }
static size_t visits(int i) { return __atomic_load_n(&points[i].count, __ATOMIC_RELAXED); }
static void clear(void) { for (int k = 0; k < count; k++) { let_go(k); known[k].t->local = global; } }

static void experiment(uint64_t at, uint64_t dt, int64_t dg) {
    if (!ex.active) {
        if (at < ex.until || point[0].used != 2 || !ask->nlines) return;
        clear();
        ex.line = ask->lines[dice() % ask->nlines];
        uint64_t r = dice() % (ask->nspeeds + 1 + ask->nspeeds / 3);        // about one in four without any speed-up: everything is held against those
        ex.speed = r < ask->nspeeds ? ask->speeds[r] : 0;
        line_now = (uint32_t)ex.line;
        speed_now = (uint32_t)ex.speed;
        for (int i = 0; i < POINTS; i++) { ex.counts[i] = visits(i); ex.inside[i] = 0; }
        if (!ex.length) ex.length = ask->length;
        ex.from = now();
        ex.until = ex.from + ex.length;
        ex.global = global;
        ex.ticks = line_ticks[ex.line];
        ex.active = 1;
        live = 1;
        return;
    }
    size_t least = SIZE_MAX;
    for (int i = 0; i < POINTS && point[i].used == 2; i++) {
        size_t n = visits(i) - ex.counts[i];
        if (n < least) least = n;
        if (point[i].type == 2 && point[i].other >= 0) ex.inside[i] += ((int64_t)visits(i) - (int64_t)visits(point[i].other)) * ((int64_t)dt - dg);
    }
    if (at < ex.until) return;
    uint64_t w[6 + POINTS * 2];
    int n = 0;
    w[n++] = ex.line; w[n++] = ex.speed; w[n++] = ex.from; w[n++] = now(); w[n++] = (uint64_t)(global - ex.global); w[n++] = line_ticks[ex.line] - ex.ticks;
    for (int i = 0; i < POINTS && point[i].used == 2; i++) { w[n++] = visits(i) - ex.counts[i]; w[n++] = (uint64_t)ex.inside[i]; }
    live = 0;
    put(R_EXPERIMENT, w, n, 0, 0);
    clear();
    if (least < ask->visits && ex.length < 192000000) ex.length *= 2;       // at most 8 s
    else if (least > ask->visits * 4 && ex.length > ask->length) ex.length /= 2;
    ex.active = 0;
    ex.until = now() + 240000;                                              // 10 ms in which what was held runs free
}

static void *look(void *arg) {
    (void)arg;
    pthread_setname_np("perf-causal");
    looker = pthread_mach_thread_np(pthread_self());
    thread_time_constraint_policy_data_t p = {.period = (uint32_t)ask->period, .computation = 4800, .constraint = 12000, .preemptible = 1};
    if (thread_policy_set(looker, THREAD_TIME_CONSTRAINT_POLICY, (thread_policy_t)&p, THREAD_TIME_CONSTRAINT_POLICY_COUNT)) pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);
    uint32_t born = ~0u;
    uint64_t last = began, rng = ask->seed * 0x9E3779B97F4A7C15ull | 1;
    int64_t was = global;
    ex.rng = rng;
    for (uint32_t i = 0; on; i++) {
        if (births != born || i % 8 == 0) { born = births; refresh(); }
        uint64_t at = now(), dt = at - last, n[4] = {0};
        last = at;
        for (int k = count - 1; k >= 0; k--) look_at(k, dt, n);
        if (live) settle();
        if (ask->mode == OBSERVE) PUT(R_TICK, 0, 0, at, dt, n[0], n[1], n[2], n[3]);
        int64_t g = global;
        if (ask->mode == MANY) experiment(at, dt, g - was);
        was = global;
        rng ^= rng << 13; rng ^= rng >> 7; rng ^= rng << 17;
        uint64_t next = at + ask->period / 2 + rng % (ask->period + 1);     // at uneven times, so that nothing in the program can keep step with it
        while (on) {
            uint64_t t = now(), first = next;
            for (int k = 0; k < count; k++) {
                if (!known[k].held) continue;
                int64_t left = debt(k, t);
                if (left <= 0) let_go(k);
                else if (t + left < first) first = t + left;
            }
            if (t >= next) break;
            mach_wait_until(first);
        }
    }
    live = 0;
    for (int k = 0; k < count; k++) let_go(k);
    stopped_looking = 1;
    return 0;
}

// --- start and end ---

static void ending(void) {
    int yes = 1;
    if (!atomic_compare_exchange_strong(&on, &yes, 0)) return;
    uint64_t at = now(), until = at + 4800000, tid;
    pthread_threadid_np(0, &tid);
    T *t = slot(tid, 0);
    int64_t g = global, l = t ? (int64_t)t->local : g;
    while (!stopped_looking && now() < until) usleep(100);      // nobody may stay held: this thread can need a lock that one of them has
    PUT(R_END, 0, 0, began, at, (uint64_t)g, (uint64_t)l, line_ticks[line_now], all_ticks, dropped, stopped_looking);
}
__attribute__((destructor)) static void last(void) { ending(); }
static void w__exit(int s) __attribute__((noreturn));
static void w__exit(int s) { ending(); _exit(s); }
static void in_child(void) { on = live = 0; out_base = 0; }     // a forked child runs as it is, and writes nothing into its parent's file

__attribute__((constructor)) static void first(void) {
    const char *f = getenv("PERF_CAUSAL_ASK"), *o = getenv("PERF_CAUSAL_OUT"), *had = getenv("PERF_CAUSAL_PID");
    if (!f || !o || (had && atoi(had) != getpid())) return;     // a program this one starts runs as it is; one it turns into (exec) is looked at
    char s[1200];
    snprintf(s, sizeof s, "%d", getpid());
    setenv("PERF_CAUSAL_PID", s, 1);
    int d = open(f, O_RDONLY | O_CLOEXEC);
    struct stat st;
    if (d < 0 || fstat(d, &st) || st.st_size < (off_t)sizeof(Ask)) return;
    const uint8_t *in = mmap(0, st.st_size, PROT_READ, MAP_PRIVATE, d, 0);
    close(d);
    if (in == MAP_FAILED) return;
    ask = (const Ask *)in;
    if (ask->magic != MAGIC || ask->images > IMAGES || sizeof(Ask) + ask->images * 1024 + ask->rows * sizeof(Row) > (uint64_t)st.st_size) return;
    paths = (const char *)(in + sizeof(Ask));
    rows = (const Row *)(paths + ask->images * 1024);
    for (uint64_t i = 0, k = 0; k < ask->images; k++) {
        images[k].from = rows + i;
        while (i < ask->rows && rows[i].image == k) i++;
        images[k].to = rows + i;
    }
    snprintf(s, sizeof s, "%s.%d-%llx", o, getpid(), now());
    d = open(s, O_RDWR | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (d < 0) return;
    void *p = ftruncate(d, LOG_SIZE) ? MAP_FAILED : mmap(0, LOG_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED, d, 0);
    close(d);
    all = mmap(0, sizeof(T) * SLOTS, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE, -1, 0);
    if (p == MAP_FAILED || all == MAP_FAILED || pthread_key_create(&key, thread_gone)) return;
    out_base = p;
    find_waits();
    began = now();
    on = 1;
    me();
    _dyld_register_func_for_add_image(image);
    pthread_atfork(0, 0, in_child);
    if (ask->mode == TOTAL) { line_now = (uint32_t)ask->line; speed_now = (uint32_t)ask->speed; live = 1; }
    sigset_t most, was;
    sigfillset(&most);
    pthread_sigmask(SIG_SETMASK, &most, &was);
    pthread_t t;
    pthread_attr_t a;
    pthread_attr_init(&a);
    pthread_attr_setdetachstate(&a, PTHREAD_CREATE_DETACHED);
    if (pthread_create(&t, &a, look, 0)) { live = 0; stopped_looking = 1; }
    pthread_attr_destroy(&a);
    pthread_sigmask(SIG_SETMASK, &was, 0);
}

#define SWAP(a, b) __attribute__((used, section("__DATA,__interpose"))) static const struct { const void *n, *o; } s_##a = {(const void *)&a, (const void *)&b};
#define S(name) SWAP(w_##name, name)
S(pthread_mutex_lock) S(pthread_mutex_unlock) S(pthread_cond_wait) S(pthread_cond_timedwait) S(pthread_cond_timedwait_relative_np) S(pthread_cond_signal)
S(pthread_cond_broadcast) S(pthread_rwlock_rdlock) S(pthread_rwlock_wrlock) S(pthread_rwlock_unlock) S(pthread_join) S(pthread_create) S(sem_wait) S(sem_post)
S(dispatch_semaphore_wait) S(dispatch_semaphore_signal) S(dispatch_group_wait) S(dispatch_group_leave) S(semaphore_wait) S(semaphore_signal)
S(os_unfair_lock_lock) S(os_unfair_lock_unlock) S(__ulock_wait) S(__ulock_wake) S(dispatch_async) S(dispatch_barrier_async) S(dispatch_group_async)
S(dispatch_group_notify) S(dispatch_async_f) S(dispatch_group_async_f) S(dispatch_sync) S(dispatch_apply) S(_exit)
