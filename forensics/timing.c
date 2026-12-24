// Two measurements that ask no question of the system about its cores, except which one a thread is on.
//   timing pairs SECONDS     two threads pass one cache line back and forth; prints "core core nanoseconds" for a round trip
//   timing sizes fast|slow   follow a chain through 16 KB to 128 MB (32 MB on the slow cores); prints "bytes nanoseconds" for one load
// macOS can't pin a thread to a core. It does say which core a thread is on (pthread_cpu_number_np), so a batch counts only
// when neither thread moved during it, and threads are started again and again until chance has covered the pairs.
#include <pthread.h>
#include <pthread/qos.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { TRIPS = 400, BATCHES = 24, CORES = 64, KEEP = 512 };
static _Alignas(256) _Atomic uint32_t line;
static _Alignas(256) _Atomic int ready;
static float seen[CORES][CORES][KEEP];
static int count[CORES][CORES];

static uint64_t now(void) { return clock_gettime_nsec_np(CLOCK_UPTIME_RAW); }
static int core(void) { size_t n = 0; pthread_cpu_number_np(&n); return (int)n; }

typedef struct { int side; qos_class_t qos; int at[BATCHES][2]; double ns[BATCHES]; } Side;

static void *play(void *p) {
    Side *s = p;
    pthread_set_qos_class_self_np(s->qos, 0);
    atomic_fetch_add(&ready, 1);
    uint64_t start = now();
    while (atomic_load(&ready) < 2) if (now() - start > 200000000) return NULL;
    uint32_t turn = (uint32_t)s->side;
    for (int b = 0; b < BATCHES; b++) {
        s->at[b][0] = core();
        uint64_t t = now();
        for (int i = 0; i < TRIPS; i++, turn += 2) {
            while (atomic_load_explicit(&line, memory_order_acquire) != turn) {}
            atomic_store_explicit(&line, turn + 1, memory_order_release);
        }
        s->ns[b] = (double)(now() - t) / TRIPS;
        s->at[b][1] = core();
    }
    return NULL;
}

static int pairs(double seconds) {
    qos_class_t kinds[3][2] = {{QOS_CLASS_USER_INTERACTIVE, QOS_CLASS_USER_INTERACTIVE}, {QOS_CLASS_USER_INTERACTIVE, QOS_CLASS_BACKGROUND}, {QOS_CLASS_BACKGROUND, QOS_CLASS_BACKGROUND}};
    uint64_t end = now() + (uint64_t)(seconds * 1e9);
    for (int k = 0; now() < end; k = (k + 1) % 3) {
        static Side a, b;
        a.side = 0, b.side = 1, a.qos = kinds[k][0], b.qos = kinds[k][1];
        atomic_store(&line, 0), atomic_store(&ready, 0);
        pthread_t x, y;
        pthread_create(&x, NULL, play, &a), pthread_create(&y, NULL, play, &b);
        pthread_join(x, NULL), pthread_join(y, NULL);
        for (int i = 1; i < BATCHES; i++) {                         // the first batch waits for the other thread to start
            int p = a.at[i][0], q = b.at[i][0];
            if (p != a.at[i][1] || q != b.at[i][1] || p == q || p >= CORES || q >= CORES) continue;
            if (p > q) { int t = p; p = q, q = t; }
            if (count[p][q] < KEEP) seen[p][q][count[p][q]++] = (float)a.ns[i];
        }
        struct timespec rest = {0, 2000000};
        nanosleep(&rest, NULL);
    }
    for (int p = 0; p < CORES; p++) for (int q = p + 1; q < CORES; q++) for (int i = 0; i < count[p][q]; i++) printf("%d %d %.1f\n", p, q, seen[p][q][i]);
    return 0;
}

static uint64_t seed = 88172645463325252ull;
static size_t below(size_t n) { seed ^= seed << 13, seed ^= seed >> 7, seed ^= seed << 17; return seed % n; }

// One chain through every line once: pages in a random order, lines within a page in a random order. So nearly every load misses
// a cache that is too small, while the address translation is missed once a page and not once a load.
static void **chain(char *mem, size_t bytes, size_t step) {
    size_t page = 16384 < bytes ? 16384 : bytes, pages = bytes / page, per = page / step, *po = malloc(pages * sizeof *po), *lo = malloc(per * sizeof *lo);
    for (size_t i = 0; i < pages; i++) po[i] = i;
    for (size_t i = pages - 1; i > 0; i--) { size_t j = below(i + 1), t = po[i]; po[i] = po[j], po[j] = t; }
    void **first = NULL, **last = NULL;
    for (size_t p = 0; p < pages; p++) {
        for (size_t i = 0; i < per; i++) lo[i] = i;
        for (size_t i = per - 1; i > 0; i--) { size_t j = below(i + 1), t = lo[i]; lo[i] = lo[j], lo[j] = t; }
        for (size_t i = 0; i < per; i++) {
            void **at = (void **)(mem + po[p] * page + lo[i] * step);
            if (last) *last = at; else first = at;
            last = at;
        }
    }
    *last = first;
    free(po), free(lo);
    return first;
}

static int sizes(int fast) {
    pthread_set_qos_class_self_np(fast ? QOS_CLASS_USER_INTERACTIVE : QOS_CLASS_BACKGROUND, 0);
    size_t most = fast ? 128u << 20 : 32u << 20;
    char *mem = aligned_alloc(16384, most);
    if (!mem) return 1;
    memset(mem, 1, most);
    for (int e = 14, last = fast ? 27 : 25; e <= last; e++) for (int part = 4; part < (e < last ? 8 : 5); part++) {    // four sizes for every doubling
        size_t bytes = ((size_t)part << (e - 2)) / 16384 * 16384, lines = bytes / 128;
        if (part > 4 && bytes == ((size_t)(part - 1) << (e - 2)) / 16384 * 16384) continue;
        void **p = chain(mem, bytes, 128);
        size_t loads = 200000;
        for (size_t i = 0; i < lines; i++) p = *p;                                          // once round first, so the caches hold what they can
        double best = 1e9;
        for (int r = 0; r < (bytes > 1u << 20 ? 8 : 40); r++) {                                 // the best of many: another program can only make it slower
            uint64_t t = now();
            for (size_t i = 0; i < loads; i++) p = *p;
            double ns = (double)(now() - t) / (double)loads;
            if (ns < best) best = ns;
        }
        printf("%zu %.3f\n", bytes, best + (p == NULL));
        fflush(stdout);
    }
    free(mem);
    return 0;
}

int main(int n, char **a) {
    if (n == 3 && !strcmp(a[1], "pairs")) return pairs(atof(a[2]));
    if (n == 3 && !strcmp(a[1], "sizes")) return sizes(!strcmp(a[2], "fast"));
    return 2;
}
