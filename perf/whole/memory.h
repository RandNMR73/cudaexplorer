// Memory for perf/whole: who asked for the bytes that are held, at every moment. Part of watch.c, whose rules hold here too: no malloc, no lock.
//
// libmalloc and the kernel's stubs call a hook after every allocation and before every free, outside their locks. (Apple's own MallocStackLogging uses the same one.) Bytes are
// sampled: each thread writes down the allocation in which its next chosen byte falls, and the gaps between chosen bytes are random with a known mean. So an allocation of n bytes
// is written with the chance 1 - exp(-n / mean), which memory.py divides by. A free is written only for an allocation that was. mmap and munmap are all written.
// Python hands out small blocks from arenas of its own, so its allocator gets a hook too.
#include <math.h>
#include <mach/mach_vm.h>
#include <mach/vm_statistics.h>
#include <malloc/malloc.h>

typedef void(Hook)(uint32_t type, uintptr_t a, uintptr_t b, uintptr_t c, uintptr_t r, uint32_t skip);
extern Hook *malloc_logger, *__syscall_logger;

enum { R_ALLOC = 32, R_FREE, R_MAP, R_UNMAP, R_HELD, R_REGIONS, R_HEAP, R_GOHEAP };
enum { M_MALLOC, M_PYTHON };
#define MEAN (16u << 10)                // the first mean gap, in bytes. It doubles each time EACH more were written, so a program that allocates much is not slowed much
#define EACH 24576
#define LIVE (1u << 18)                 // places for sampled allocations that are held
#define FEW (1u << 17)
#define OUR_TAG 240                     // our own memory's name in the list of regions

static int memory;                      // 0 when PERF_WHOLE_MEMORY is 0, to measure what this costs
static _Atomic uint64_t *live;          // 8 places for each value of a hash; an address can be there twice for a moment, when a free is seen late
static _Atomic uint16_t *few;           // how many of `live` fall on a smaller hash: 0 answers nearly every free
static _Atomic uint64_t mean;
static _Atomic uint32_t taken;
static _Atomic int walking;
static int forked;

static inline uint64_t scatter(uintptr_t a) { uint64_t h = (a >> 4) * 0x9E3779B97F4A7C15ull; return h ^ h >> 29; }
static int live_add(uintptr_t a) {
    uint64_t h = scatter(a);
    for (uint32_t i = 0, at = (uint32_t)(h >> 20) * 8; i < 32; i++) {
        uint64_t none = 0;
        _Atomic uint64_t *p = &live[(at + i) & (LIVE - 1)];
        if (!*p && atomic_compare_exchange_strong(p, &none, a)) { atomic_fetch_add(&few[h & (FEW - 1)], 1); return 1; }
    }
    return 0;
}
static int live_take(uintptr_t a) {
    uint64_t h = scatter(a);
    if (!few[h & (FEW - 1)]) return 0;
    for (uint32_t i = 0, at = (uint32_t)(h >> 20) * 8; i < 32; i++) {
        uint64_t was = a;
        _Atomic uint64_t *p = &live[(at + i) & (LIVE - 1)];
        if (*p == a && atomic_compare_exchange_strong(p, &was, 0)) { atomic_fetch_sub(&few[h & (FEW - 1)], 1); return 1; }
    }
    return 0;
}

static void next_gap(T *t) {
    uint64_t x = t->dice;
    if (!x) x = mix(now(), t->tid) | 1;
    x ^= x << 13; x ^= x >> 7; x ^= x << 17;
    t->dice = x;
    t->mean = mean;
    t->until += (int64_t)(-log(((x >> 11) + 1) * 0x1p-53) * t->mean) + 1;
}
static __attribute__((noinline)) void chosen(T *t, int kind, uintptr_t a, uint64_t n, void *frame) {
    uint64_t at = now(), of = t->mean;
    int e = errno, b = t->busy;
    t->busy = 1;
    t->until = 0;                       // the gaps have no memory, so the next one can start here
    next_gap(t);
    if (of) {                           // the thread's first allocation only starts the count
        if ((atomic_fetch_add(&taken, 1) + 1) % EACH == 0) atomic_fetch_add(&mean, mean);
        int kept = live_add(a);
        PUT(t, R_ALLOC, at, a, n, of, kind | kept << 8, here(t, frame));
    }
    t->busy = b;
    errno = e;
}
static inline void took(T *t, int kind, uintptr_t a, uint64_t n, void *frame) {
    t->took[kind]++;
    t->bytes[kind] += n;
    if (!t->mean) { chosen(t, kind, a, n, frame); }
    if ((t->until -= (int64_t)n) <= 0) chosen(t, kind, a, n, frame);
}
static inline void gave(uintptr_t a) {
    uint64_t at = now();
    if (!live_take(a)) return;
    T *t = me();
    if (!t) return;
    int b = t->busy;
    t->busy = 1;
    PUT(t, R_FREE, at, a);
    t->busy = b;
}
static inline T *mem_me(void) {
    T *t = pthread_getspecific(key);
    return t && t->generation == generation ? t : me();
}
// type: 2 allocated, 4 freed, 6 both (realloc: the old address in b, the new size in c); 8 says that a is the zone
static void on_malloc(uint32_t type, uintptr_t zone, uintptr_t b, uintptr_t c, uintptr_t r, uint32_t skip) {
    (void)zone; (void)skip;
    if (!on) return;
    T *t = mem_me();
    if (!t || t->inside || t->forking) return;
    if (type & 4 && b && (r || !(type & 2)) && few[scatter(b) & (FEW - 1)]) gave(b);
    if (type & 2 && r) took(t, M_MALLOC, r, type & 4 ? c : b, FRAME);
}
// type: 16 mapped, 32 unmapped, 128 a file or shared; the top byte is the name the memory was given
static void on_map(uint32_t type, uintptr_t task, uintptr_t b, uintptr_t c, uintptr_t r, uint32_t skip) {
    (void)task; (void)skip;
    uint32_t tag = type >> 24;
    if (!on || (tag >= 1 && tag <= 13) || tag == OUR_TAG) return;       // malloc's own regions: what is in them is counted one by one
    T *t = mem_me();
    if (!t || t->tid == looks || t->forking) return;
    int e = errno, was = t->busy;
    t->busy = 1;
    if (type & 32) PUT(t, R_UNMAP, now(), b, c);
    if (type & 16 && r) PUT(t, R_MAP, now(), r, b, tag | (type & 128 ? 256 : 0) | (t->inside ? 512 : 0), here(t, FRAME));
    t->busy = was;
    errno = e;
}

// --- Python's allocator ---

typedef struct { void *ctx; void *(*malloc)(void *, size_t); void *(*calloc)(void *, size_t, size_t); void *(*realloc)(void *, void *, size_t); void (*free)(void *, void *); } PyAlloc;
static PyAlloc py_had[2];
#define INSIDE T *t = on ? mem_me() : 0; PyAlloc *a = ctx; if (t && t->inside) t = 0; if (t) t->inside = 1;
static void *py_malloc(void *ctx, size_t n) {
    INSIDE void *r = a->malloc(a->ctx, n);
    if (t) { if (r) took(t, M_PYTHON, (uintptr_t)r, n, FRAME); t->inside = 0; }
    return r;
}
static void *py_calloc(void *ctx, size_t m, size_t n) {
    INSIDE void *r = a->calloc(a->ctx, m, n);
    if (t) { if (r) took(t, M_PYTHON, (uintptr_t)r, m * n, FRAME); t->inside = 0; }
    return r;
}
static void *py_realloc(void *ctx, void *p, size_t n) {
    INSIDE void *r = a->realloc(a->ctx, p, n);
    if (t) { if (r) { if (p) gave((uintptr_t)p); took(t, M_PYTHON, (uintptr_t)r, n, FRAME); } t->inside = 0; }
    return r;
}
static void py_free(void *ctx, void *p) {        // a block is 16 bytes at least, and a freed object still says of what type it was
    if (p && py_code_type && ((void **)p)[1] == py_code_type) atomic_fetch_add_explicit(&codes_gone, 1, memory_order_relaxed);
    INSIDE
    if (t && p) gave((uintptr_t)p);
    a->free(a->ctx, p);
    if (t) t->inside = 0;
}
static void python_memory(void) {               // before Python has started, or while one thread loads it
    void (*get)(int, PyAlloc *) = dlsym(RTLD_DEFAULT, "PyMem_GetAllocator"), (*set)(int, PyAlloc *) = dlsym(RTLD_DEFAULT, "PyMem_SetAllocator");
    if (!memory || !py || !get || !set || py_had[0].malloc) return;
    for (int i = 0; i < 2; i++) {
        get(i + 1, &py_had[i]);                 // 1 is PyMem_Malloc's, 2 is PyObject_Malloc's; 0 goes to malloc by itself
        PyAlloc mine = {&py_had[i], py_malloc, py_calloc, py_realloc, py_free};
        if (py_had[i].malloc) set(i + 1, &mine);
    }
}

// --- Go's heap. Its runtime can sample its own allocations, as runtime/pprof shows them, but the linker turns that off in a program that doesn't ask for it ---

static void go_memory(void) {                   // before the runtime starts
    if (!memory || !go_buckets || !go_rate || *(int64_t *)go_rate != 512 << 10) return;
    if (go_off) *(volatile uint8_t *)go_off = 0;
    *(volatile int64_t *)go_rate = 64 << 10;
}
static void go_heap(T *t, uint64_t at) {        // the runtime's list of places that allocated, each with its stack and counts. Python reads the counts: their layout has changed
    uintptr_t b = 0;
    if (!go_buckets || !peek(go_buckets, &b, 8)) return;
    for (int i = 0; b && i < 20000; i++) {
        uintptr_t h[6];                         // next, the next of all, kind, hash, size, how many calls
        uint64_t pcs[NATIVE], w[19];
        if (b & 7 || !peek(b, h, sizeof h) || h[2] != 1 || h[5] > 1024) return;
        int n = h[5] < NATIVE ? (int)h[5] : NATIVE;
        if (!peek(b + 48, pcs, n * 8) || !peek(b + 48 + h[5] * 8, w + 3, 128)) return;
        for (int k = 0; k < n; k++) pcs[k] -= 1;                  // Go writes one entry for each inlined call: an odd address tells memory.py so
        w[0] = at; w[1] = stack_out(t, pcs, n, 0); w[2] = h[4];
        if (w[3] | w[5] | w[7] | w[9] | w[11]) put(t, R_GOHEAP, w, 19, 0, 0);
        b = h[1];
    }
}

// --- what the kernel counts ---

#define ROWS 200
// Every region with memory of its own in it. The footprint is what is dirty or compressed.
static void regions(T *t, uint64_t foot, int last, int all_of_it) {
    for (int no = 0, i = 0; !atomic_compare_exchange_strong(&walking, &no, 1); no = 0) {
        if (!last || ++i > 50) return;
        usleep(1000);
    }
    uint64_t w[2 + ROWS * 4], at = now();
    int n = 0;
    mach_vm_address_t a = 0;
    for (;;) {
        // The short question is quick. The long one counts pages, and for the 250 MB of data that all of Apple's libraries share it takes 2 ms: memory.py takes those from the first walk.
        mach_vm_size_t size = 0;
        natural_t depth = 0;
        vm_region_submap_short_info_data_64_t s;
        mach_msg_type_number_t k = VM_REGION_SUBMAP_SHORT_INFO_COUNT_64;
        if (mach_vm_region_recurse(mach_task_self(), &a, &size, &depth, (vm_region_recurse_info_t)&s, &k)) break;
        if (s.is_submap || (!all_of_it && s.external_pager && size > 8u << 20)) { a += size; continue; }        // a submap is code, which nobody writes
        depth = 0;
        vm_region_submap_info_data_64_t i;
        mach_msg_type_number_t c = VM_REGION_SUBMAP_INFO_COUNT_64;
        if (mach_vm_region_recurse(mach_task_self(), &a, &size, &depth, (vm_region_recurse_info_t)&i, &c)) break;
        uint64_t own = (uint64_t)i.pages_dirtied + i.pages_swapped_out;            // pages given back for reuse aren't in pages_dirtied
        // After a fork both sides show the pages they share. They are the parent's; the child's own are what it wrote since.
        if (forked && i.share_mode == SM_COW) own = i.shadow_depth && own > i.pages_shared_now_private ? own - i.pages_shared_now_private : 0;
        uint64_t seen = i.pages_resident;
        if (own || (i.external_pager && seen)) {
            w[2 + n * 4] = a; w[3 + n * 4] = size;
            w[4 + n * 4] = i.user_tag | (uint64_t)i.external_pager << 8 | (uint64_t)i.share_mode << 16 | (uint64_t)depth << 24;
            w[5 + n * 4] = own | seen << 32;
            if (++n == ROWS) { w[0] = at; w[1] = foot | (uint64_t)last << 63; put(t, R_REGIONS, w, 2 + n * 4, 0, 0); n = 0; }
        }
        a += size;
    }
    w[0] = at; w[1] = foot | (uint64_t)last << 63;
    put(t, R_REGIONS, w, 2 + n * 4, 0, 0);
    go_heap(t, at);
    atomic_store(&walking, 0);
}
static struct { uint64_t wrote, at, walked, high, ended, cost, begun; } held;
static void memory_look(T *t, int last) {
    if (!memory) return;
    task_vm_info_data_t v;
    mach_msg_type_number_t m = TASK_VM_INFO_COUNT;
    if (task_info(mach_task_self(), TASK_VM_INFO, (task_info_t)&v, &m)) return;
    uint64_t f = v.phys_footprint, d = f > held.wrote ? f - held.wrote : held.wrote - f, n = now();
    if (last || d > 65536 || n - held.at > 480000) {        // a change, or 20 ms
        PUT(t, R_HELD, n, f, v.resident_size, v.internal, v.external, v.compressed, v.ledger_phys_footprint_peak, held.cost);
        held.wrote = f;
        held.at = n;
    }
    // a walk at each new height, as long as walks take under a twentieth of the time
    if (!held.begun) held.begun = n;
    int higher = f > held.high + held.high / 20 + 262144 || (f > held.high + held.high / 500 && n - held.ended > 96000);
    if (last || (higher && held.cost * 20 <= n - held.begun + 2400000)) {
        uint64_t used = cpu();
        regions(t, f, last, !held.high);
        used = (cpu() - used) * 3 / 125;            // in ticks, and without the time it waited for a core
        if (f > held.high) held.high = f;
        held.ended = now();
        if (held.cost || last) held.cost += used; else held.cost = 1;            // the first is before the program does anything
    }
}
static void heap_out(T *t, T *of) {
    if (of->took[0] | of->took[1]) PUT(t, R_HEAP, of->took[0], of->bytes[0], of->took[1], of->bytes[1]);
    of->took[0] = of->took[1] = of->bytes[0] = of->bytes[1] = 0;
}
static void *ours(size_t n, void *at) {
    void *p = mmap(at, n, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE | (at ? MAP_FIXED : 0), VM_MAKE_TAG(OUR_TAG), 0);
    return p == MAP_FAILED ? 0 : p;
}
static void memory_start(int again) {           // `again` in the child of a fork: what it holds from before is its parent's
    const char *no = getenv("PERF_WHOLE_MEMORY");
    if (!again) {
        if (no && *no == '0') return;
        live = ours(LIVE * sizeof *live, 0);
        few = ours(FEW * sizeof *few, 0);
        if (!live || !few) return;
        memory = 1;
    } else if (!memory) return;
    else { ours(LIVE * sizeof *live, (void *)live); ours(FEW * sizeof *few, (void *)few); }
    forked = again;
    memset(&held, 0, sizeof held);
    mean = MEAN;
    taken = 0;
    walking = 0;
}
static void memory_on(void) {
    T *t = me();
    if (!memory || !t) return;
    malloc_statistics_t was = {0};
    malloc_zone_statistics(0, &was);                            // nothing else runs yet, so nobody holds malloc's lock
    PUT(t, R_HEAP, 0, 0, 0, 0, was.size_in_use);
    if (!malloc_logger) malloc_logger = on_malloc;              // somebody else's hook, such as MallocStackLogging's, is left alone
    if (!__syscall_logger) __syscall_logger = on_map;
}
