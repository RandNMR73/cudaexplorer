// Loaded into the person's program by perf/whole (DYLD_INSERT_LIBRARIES). It times the calls that can wait and the small ones that add up,
// looks every 2 ms at what each running thread is doing, and writes to one file for each process. perf/whole/records.py reads it.
//
// Rules: never call malloc, never take a lock the program could hold, keep errno, and pass straight through when anything is unsure.
#include <mach-o/getsect.h>
#include <mach-o/loader.h>
#include <mach-o/nlist.h>
#include <arpa/inet.h>
#include <dirent.h>
#include <dispatch/dispatch.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <libproc.h>
#include <mach-o/dyld.h>
#include <mach-o/dyld_images.h>
#include <mach/mach.h>
#include <mach/mach_time.h>
#include <netdb.h>
#include <os/lock.h>
#include <poll.h>
#include <pthread.h>
#include <sched.h>
#include <semaphore.h>
#include <signal.h>
#include <spawn.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/event.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/sys_domain.h>
#include <sys/sysctl.h>
#include <sys/uio.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define KINDS(X) X(read) X(write) X(pread) X(pwrite) X(readv) X(writev) X(recv) X(send) X(connect) X(accept) X(poll) X(select) X(kevent) \
    X(getaddrinfo) X(open) X(close) X(stat) X(access) X(lseek) X(unlink) X(rename) X(mkdir) X(readdir) X(truncate) X(fsync) X(fullfsync) \
    X(barrierfsync) X(fcntl) X(ioctl) X(mmap) X(munmap) X(madvise) X(mprotect) X(msync) X(sleep) X(yield) X(mutex) X(cond) X(join) X(rwlock) \
    X(semaphore) X(group) X(unfair_lock) X(address_wait) X(spawn) X(fork) X(exec) X(waitpid) X(thread_create) X(malloc) X(free) X(os_log) \
    X(sendfile) X(socket) X(pipe) X(sigwait) X(flock) X(syscall) X(copy)
#define X(n) K_##n,
enum kind { K_none, KINDS(X) K_last };
#undef X
#define X(n) #n,
static const char *kind_name[] = {"none", KINDS(X)};
#undef X

enum rec { R_CALL = 1, R_MANY, R_STACK, R_CODE, R_FD, R_SAMPLE, R_TASK, R_THREAD, R_NAME, R_WAKE, R_IMAGE, R_INFO, R_CHILD, R_GO };
enum why { W_READY, W_TIMEOUT, W_TIMER, W_USER, W_CHILD, W_PORT, W_OTHER };

#define LONG 480            // ticks of 41.67 ns: calls of 20 us and more are written one by one
#define WINDOW 24000        // small calls are summed over at most 1 ms
#define FILE_SIZE (1ull << 30)
#define CHUNK (64u << 10)
#define LOG_AT 60000              // not the name of a kind of call but where this record is in memory, to know its page faults by
#define THREADS 16384
#define SEEN 1024
#define NATIVE 48
#define PYTHON 48
#define ALLOC_EVERY 61

typedef struct { uint64_t key, a, bytes, spent, first, last, stack; uint32_t n, failed; uint16_t kind; } Many;
typedef struct {
    _Atomic uint32_t used;
    uint32_t generation;
    uint64_t tid;
    uintptr_t low, high;
    uint8_t *at, *end;
    void *python;
    int busy;
    uint32_t left;              // allocations until the next timed one
    uint64_t allocs, frees, locks, named;
    struct { uint64_t key, stack; } last[32];       // paths of calls that were written lately, by place_key
    uint64_t instead;           // the stack of whoever a call waited for, when that isn't this thread
    uint32_t live;
    int64_t until;              // memory.h: bytes until the next allocation that is written down, and what they were drawn with
    uint64_t mean, dice, took[2], bytes[2];
    int inside;                 // in Python's allocator, whose own calls to malloc don't count again
    int forking;
    Many many[16];
    uint64_t seen[SEEN], code[256];     // whole numbers: of half of one, two pieces of code now and then had the same, and the second was never written
    struct { uintptr_t code, file; uint64_t id, gone; } known[64];      // code whose identity this thread worked out, and wrote, when `gone` codes had been freed
} T;

static T *all;
static _Atomic uint32_t made, dropped, next_fd, next_thread;
static uint8_t *base;
static _Atomic uint64_t head;
static _Atomic uint32_t generation;
static pthread_key_t key;
static volatile int on;
static char folder[1024];
static _Atomic uint32_t waiting_on[4096];       // how many threads wait at an address, so that a wake is written only when it matters
static _Atomic uint32_t fds[8192];              // our number for what a descriptor is now; 0 is not known yet
static uint8_t fd_kind[8192];
static uint64_t born, looks;                    // when we were loaded; the thread that looks at the others

static inline uint64_t now(void) { return mach_absolute_time(); }
static inline uint64_t cpu(void) { return clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID); }
static inline uint32_t bucket(const void *p) { return (uint32_t)(((uintptr_t)p >> 3) * 2654435761u >> 20) & 4095; }
static inline uint64_t mix(uint64_t h, uint64_t v) { return (h ^ v) * 0x9E3779B97F4A7C15ull ^ (h >> 29); }

// --- writing ---

static uint8_t *space(T *t, size_t n) {
    n = (n + 7) & ~7ull;
    if (n > CHUNK - 16 || !base) return 0;
    if (!t->at || t->at + n > t->end) {
        uint64_t o = atomic_fetch_add(&head, CHUNK);
        if (o + CHUNK > FILE_SIZE) { atomic_fetch_add(&dropped, 1); return 0; }
        uint8_t *c = base + o;
        ((uint64_t *)c)[1] = t->tid;
        *(_Atomic uint64_t *)c = 0x4b4e554843ull;
        t->at = c + 16;
        t->end = c + CHUNK;
    }
    uint8_t *p = t->at;
    t->at += n;
    return p;
}
// A record is {type, words, 0} and then 8-byte words. The type is stored last, so a reader never takes half a record.
static void put(T *t, int type, const uint64_t *w, int n, const void *more, size_t extra) {
    size_t size = 8 + n * 8 + ((extra + 7) & ~7ull);
    uint8_t *p = space(t, size);
    if (!p) return;
    memcpy(p + 8, w, n * 8);
    if (extra) memcpy(p + 8 + n * 8, more, extra);
    atomic_store_explicit((_Atomic uint64_t *)p, (uint64_t)type | (uint64_t)(size / 8) << 16 | (uint64_t)extra << 32, memory_order_release);
}
#define PUT(t, type, ...) do { uint64_t w_[] = {__VA_ARGS__}; put(t, type, w_, sizeof w_ / 8, 0, 0); } while (0)
#define PUTS(t, type, s, n, ...) do { uint64_t w_[] = {__VA_ARGS__}; put(t, type, w_, sizeof w_ / 8, s, n); } while (0)

// --- threads ---

static T *me(void) {
    T *t = pthread_getspecific(key);
    if (t && t->generation == generation) return t;
    if (!t) {
        uint32_t n = atomic_load(&made);
        for (uint32_t i = 0; i < n && i < 256; i++) {           // a slot whose thread has ended
            uint32_t no = 0;
            if (atomic_compare_exchange_strong(&all[i].used, &no, 1)) { t = &all[i]; break; }
        }
        while (!t) {                                            // a new one, which another thread that starts now can have taken first, by the lines above
            uint32_t no = 0;
            if ((n = atomic_fetch_add(&made, 1)) >= THREADS) return 0;
            if (atomic_compare_exchange_strong(&all[n].used, &no, 1)) t = &all[n];
        }
    }
    uint32_t g = generation;
    if (t->generation != g) { memset(t->seen, 0, sizeof t->seen); memset(t->code, 0, sizeof t->code); memset(t->known, 0, sizeof t->known); t->allocs = t->frees = t->locks = t->named = 0; }
    t->generation = g;
    t->at = t->end = 0;
    t->busy = 0;
    t->live = 0;
    t->python = 0;
    memset(t->last, 0, sizeof t->last);
    t->left = ALLOC_EVERY;
    t->until = t->mean = t->inside = t->forking = 0;
    t->took[0] = t->took[1] = t->bytes[0] = t->bytes[1] = 0;
    pthread_threadid_np(0, &t->tid);
    t->high = (uintptr_t)pthread_get_stackaddr_np(pthread_self());
    t->low = t->high - pthread_get_stacksize_np(pthread_self());
    pthread_setspecific(key, t);
    return t;
}

// --- Python's own stack ---

static void *(*py_this)(void);
static uint8_t *py_runtime;
static void *py_code_type;
#define CODE_HEAD 192               // the part of a code object that is read to tell which it is
static _Atomic uint64_t codes_gone; // how many code objects memory.h's py_free has seen freed
static int py;                      // 0 none, 9, 11, 12, 13...
static uint64_t po_frame, po_prev, po_exec, po_instr, po_file, po_name, po_table, po_first, po_code, po_bytes_size, po_bytes, po_ascii, po_length;

static void python_look(void) {
    if (py) return;
    void *(*f)(void) = dlsym(RTLD_DEFAULT, "PyGILState_GetThisThreadState");
    const char *(*version)(void) = dlsym(RTLD_DEFAULT, "Py_GetVersion");
    void *type = dlsym(RTLD_DEFAULT, "PyCode_Type");
    if (!f || !version || !type) return;
    const char *v = version();
    int minor = v[0] == '3' && v[1] == '.' ? atoi(v + 2) : 0;
    py_runtime = dlsym(RTLD_DEFAULT, "_PyRuntime");
    po_bytes_size = 16; po_bytes = 32; po_ascii = 48; po_length = 16;
    if (minor >= 13 && minor <= 15 && py_runtime && !memcmp(py_runtime, "xdebugpy", 8)) {     // Python says itself where its fields are
        uint64_t *o = (uint64_t *)py_runtime;
        static const uint8_t at[3][12] = {{23, 29, 30, 31, 35, 37, 38, 39, 43, 66, 70, 69}, {26, 32, 33, 34, 40, 42, 43, 44, 48, 76, 80, 79},
                                          {26, 40, 41, 42, 48, 50, 51, 52, 56, 88, 92, 91}};
        const uint8_t *k = at[minor - 13];
        if (o[2]) return;           // no interpreter lock: another layout
        po_frame = o[k[0]]; po_prev = o[k[1]]; po_exec = o[k[2]]; po_instr = o[k[3]]; po_file = o[k[4]]; po_name = o[k[5]]; po_table = o[k[6]];
        po_first = o[k[7]]; po_code = o[k[8]]; po_bytes = o[k[9]]; po_ascii = o[k[10]]; po_length = o[k[11]];
        if (po_frame > 4096 || po_exec > 256 || po_instr > 256 || po_code > 4096 || po_file > 1024) return;
    } else if (minor == 11) {
        po_frame = 56; po_prev = 48; po_exec = 32; po_instr = 56; po_file = 112; po_name = 128; po_table = 136; po_first = 72; po_code = 184;
    } else if (minor == 9) {
        po_frame = 24; po_prev = 24; po_exec = 32; po_instr = 104; po_file = 104; po_name = 112; po_table = 120; po_first = 40; po_code = 0;
    } else return;
    if (po_file > CODE_HEAD - 8 || po_name > CODE_HEAD - 8 || po_table > CODE_HEAD - 8 || po_first > CODE_HEAD - 8) return;
    py_code_type = type;
    py_this = f;
    __sync_synchronize();
    py = minor;
}

static int peek(uintptr_t a, void *to, size_t n) {
    vm_size_t got = 0;
    return a > 4096 && vm_read_overwrite(mach_task_self(), a, n, (vm_address_t)to, &got) == 0 && got == n;
}
static inline uintptr_t word(uintptr_t a) { return *(uintptr_t *)a; }

static void code_out(T *t, uint64_t id, uintptr_t code) {
    uint32_t h = (uint32_t)(id >> 7);
    for (int i = 0; i < 8; i++) {
        uint64_t *s = &t->code[(h + i) & 255];
        if (*s == id) return;
        if (!*s || i == 7) { *s = id; break; }
    }
    uint8_t buf[CHUNK / 2];
    size_t n = 0;
    uint64_t len[3];
    uintptr_t part[3] = {word(code + po_file), word(code + po_name), word(code + po_table)};
    for (int i = 0; i < 3; i++) {
        len[i] = 0;
        if (!part[i]) continue;
        uint64_t l = word(part[i] + (i < 2 ? po_length : po_bytes_size));
        const uint8_t *s = (uint8_t *)part[i] + (i < 2 ? po_ascii : po_bytes);
        if (l > sizeof buf - n) l = i < 2 ? 0 : sizeof buf - n;
        memcpy(buf + n, s, l);
        len[i] = l;
        n += l;
    }
    PUTS(t, R_CODE, buf, n, id, *(int32_t *)(code + po_first), len[0], len[1], len[2], py);
}

// Which code this is. Its address isn't enough: when a module has been imported its code is freed, and the next one can lie in the same place and begin at line 1
// too, with its file's name and its tables where the last ones were. So the name's text counts as well, and what the code is made of. Neither changes while it lives.
static uint64_t code_id(uintptr_t code, uintptr_t head, int safe) {
    uint64_t id = mix(code, *(int32_t *)(head + po_first)), n = 0, text[64];
    for (int at = 16; at < 48; at += 8) id = mix(id, word(head + at));
    id = mix(mix(id, word(head + po_name)), word(head + po_table));
    uintptr_t file = word(head + po_file);
    if (!file || (safe ? !peek(file + po_length, &n, 8) : (n = word(file + po_length), 0))) return id;
    size_t most = n < sizeof text ? n : sizeof text;            // of a long path the end, which is what differs
    text[most / 8 < 64 ? most / 8 : 63] = 0;
    if (safe ? !peek(file + po_ascii + n - most, text, most) : (memcpy(text, (void *)(file + po_ascii + n - most), most), 0)) return id;
    for (size_t i = 0; i < (most + 7) / 8; i++) id = mix(id, text[i]);
    return mix(id, n);
}

// The innermost Python frames of a thread as pairs (code, place in it). `safe` reads another thread's memory through the kernel.
static int python_frames(T *t, T *owner, uint64_t *out, int safe) {
    if (!py) return 0;
    uintptr_t ts = (uintptr_t)(safe ? owner->python : (owner->python = py_this()));
    if (!ts) return 0;
    uintptr_t f = 0;
    int n = 0;
    if (safe ? !peek(ts + po_frame, &f, 8) : (f = word(ts + po_frame), 0)) return 0;
    if (py == 11 && f && (safe ? !peek(f + 8, &f, 8) : (f = word(f + 8), 0))) return 0;
    for (int i = 0; f && i < 48 && n < PYTHON; i++) {
        uint8_t copy[128];
        uintptr_t at = f;
        if (safe) { if (!peek(f, copy, sizeof copy)) break; at = (uintptr_t)copy; }
        uintptr_t code = word(at + po_exec) & ~3ull, head = code;
        uint8_t copied[CODE_HEAD];
        if (code && safe) head = peek(code, copied, sizeof copied) ? (uintptr_t)copied : 0;
        if (head && word(head + 8) == (uintptr_t)py_code_type) {
            // Finding out which code this is reads its file's name, so a thread remembers it for as long as no code is freed: until then nothing can take its place.
            // That rests on py_free seeing such a free, so nothing is remembered before it has seen one in this process.
            uint64_t gone = safe ? 0 : atomic_load_explicit(&codes_gone, memory_order_relaxed);
            __typeof__(&t->known[0]) k = &t->known[(code >> 4 ^ code >> 10) & 63];
            int same = gone && k->code == code && k->gone == gone && k->file == word(head + po_file);
            uint64_t id = same ? k->id : code_id(code, head, safe), off = py == 9 ? *(uint32_t *)(at + po_instr) : word(at + po_instr) - (code + po_code);
            out[n * 2] = id;
            out[n * 2 + 1] = off;
            if (!same) code_out(t, id, code);
            if (gone && !same) { k->code = code; k->file = word(head + po_file); k->id = id; k->gone = gone; }
            n++;
        }
        f = word(at + po_prev);
    }
    return n;
}

// --- where a call came from ---

static uint64_t stack_out(T *t, const uint64_t *w, int native, int python) {
    uint64_t h = 1469598103934665603ull;
    for (int i = 0; i < native + python * 2; i++) h = mix(h, w[i]);
    uint32_t s = (uint32_t)(h >> 32);
    for (int i = 0; i < 16; i++) {
        uint64_t *p = &t->seen[(s + i) & (SEEN - 1)];
        if (*p == h) return h;
        if (!*p || i == 15) { *p = h; break; }
    }
    uint64_t head_[] = {h, native | (uint64_t)python << 32};
    put(t, R_STACK, head_, 2, w, (native + python * 2) * 8);
    return h;
}
static uint64_t here(T *t, void *frame) {
    uint64_t w[NATIVE + PYTHON * 2];
    int n = 0;
    for (uintptr_t f = (uintptr_t)frame; f > t->low && f + 16 <= t->high && !(f & 7) && n < NATIVE;) {
        uintptr_t up = word(f), pc = word(f + 8) & 0x7fffffffffull;
        if (!pc) break;
        w[n++] = pc - 4;                // the call, not the place it returns to
        if (up <= f) break;
        f = up;
    }
    int p = python_frames(t, t, w + n, 0);
    return stack_out(t, w, n, p);
}
// The same for calls by the same path, and quicker to find than the path is to write. It takes the whole path: a function that two lines call is two places.
static uint64_t place_key(T *t, void *frame) {
    uint64_t k = 1469598103934665603ull;
    int n = 0;
    for (uintptr_t f = (uintptr_t)frame; f > t->low && f + 16 <= t->high && !(f & 7) && n < NATIVE; n++) {
        uintptr_t up = word(f), pc = word(f + 8) & 0x7fffffffffull;
        if (!pc) break;
        k = mix(k, pc);
        if (up <= f) break;
        f = up;
    }
    uintptr_t ts = py ? (uintptr_t)py_this() : 0, x = ts ? word(ts + po_frame) : 0;
    if (x && py == 11) x = word(x + 8);
    uint64_t gone = atomic_load_explicit(&codes_gone, memory_order_relaxed);
    if (x) k = mix(k, gone);
    for (int i = 0; x && i < 48; i++, x = word(x + po_prev)) {
        uintptr_t code = word(x + po_exec) & ~3ull;
        k = py == 9 ? mix(mix(k, code), *(uint32_t *)(x + po_instr)) : mix(k, word(x + po_instr));       // from 3.11 on this points into the code
        if (!gone && code && word(code + 8) == (uintptr_t)py_code_type) k = mix(k, code_id(code, code, 0));     // see python_frames: other code may have taken its place
    }
    return k;
}
static uint64_t stack_of(T *t, void *frame) {
    uint64_t k = place_key(t, frame);
    __typeof__(&t->last[0]) l = &t->last[k >> 59];
    if (k != l->key) { l->stack = here(t, frame); l->key = k; }
    return l->stack;
}

// --- Go. Its threads wait for all goroutines together, so the thread's own stack says nothing about who waited ---

static uintptr_t go_all, go_count, go_sleep, go_sleep_end;      // runtime.allgptr, runtime.allglen, time.Sleep
static uintptr_t go_buckets, go_rate, go_off;                   // for memory.h: runtime.mbuckets, runtime.MemProfileRate, runtime.disableMemoryProfiling

static void go_look(const struct mach_header *h, intptr_t slide) {
    if (go_all || h->magic != MH_MAGIC_64 || h->filetype != MH_EXECUTE) return;
    unsigned long n;
    if (!getsectiondata((const struct mach_header_64 *)h, "__TEXT", "__gopclntab", &n) && !getsectiondata((const struct mach_header_64 *)h, "__DATA_CONST", "__gopclntab", &n)) return;
    const struct segment_command_64 *link = 0;
    const struct symtab_command *tab = 0;
    const struct load_command *c = (void *)((const struct mach_header_64 *)h + 1);
    for (uint32_t i = 0; i < h->ncmds; i++, c = (void *)((const char *)c + c->cmdsize)) {
        if (c->cmd == LC_SEGMENT_64 && !strcmp(((const struct segment_command_64 *)c)->segname, "__LINKEDIT")) link = (void *)c;
        if (c->cmd == LC_SYMTAB) tab = (void *)c;
    }
    if (!link || !tab) return;
    const char *at = (const char *)(link->vmaddr + slide - link->fileoff), *names = at + tab->stroff;
    const struct nlist_64 *s = (const void *)(at + tab->symoff);
    uintptr_t all_ = 0, count_ = 0, sleep_ = 0, end = ~0ull;
    for (uint32_t i = 0; i < tab->nsyms; i++) {
        const char *x = names + s[i].n_un.n_strx;
        if (s[i].n_type & N_STAB) continue;
        x += *x == '_';
        if (!strcmp(x, "runtime.allgptr")) all_ = s[i].n_value + slide;
        else if (!strcmp(x, "runtime.allglen")) count_ = s[i].n_value + slide;
        else if (!strcmp(x, "time.Sleep")) sleep_ = s[i].n_value + slide;
        else if (!strcmp(x, "runtime.mbuckets")) go_buckets = s[i].n_value + slide;
        else if (!strcmp(x, "runtime.MemProfileRate")) go_rate = s[i].n_value + slide;
        else if (!strcmp(x, "runtime.disableMemoryProfiling")) go_off = s[i].n_value + slide;
    }
    for (uint32_t i = 0; i < tab->nsyms && sleep_; i++) if (!(s[i].n_type & N_STAB) && s[i].n_value + slide > sleep_ && s[i].n_value + slide < end) end = s[i].n_value + slide;
    go_sleep = sleep_; go_sleep_end = end; go_count = count_;
    __sync_synchronize();
    go_all = all_;
}
// The stack of a goroutine that is parked. The start of runtime.g has kept its layout: stack.lo, stack.hi, ..., sched.sp at 56, sched.pc at 64. The place
// of sched.bp has moved, so it is looked for, and everything is checked against the stack's own limits.
static int go_frames(uintptr_t g, uint64_t *w) {
    uintptr_t f[15], bp = 0;
    int n = 0;
    if (g & 7 || !peek(g, f, sizeof f) || f[1] <= f[0] || f[1] - f[0] > 1ull << 31 || f[7] <= f[0] || f[7] >= f[1] || !f[8]) return 0;
    for (int i = 10; i < 15 && !bp; i++) if (f[i] + 16 >= f[7] && f[i] + 16 < f[1] && !(f[i] & 7)) bp = f[i];
    w[n++] = f[8] - 4;
    while (bp && n < NATIVE) {
        uintptr_t two[2];
        if (!peek(bp, two, 16) || !two[1]) break;
        w[n++] = two[1] - 4;
        if (two[0] <= bp || two[0] >= f[1]) break;
        bp = two[0];
    }
    return n;
}
#define GOROUTINES 256
static uint64_t go_waited(T *t, const struct kevent *e, int r, uint64_t t0) {
    uint64_t w[NATIVE], pairs[GOROUTINES * 2];
    uintptr_t list = 0, many = 0, g;
    int slow = now() - t0 > WINDOW && peek(go_count, &many, 8) && many <= GOROUTINES && peek(go_all, &list, 8), found = 0;
    if (r > 0) {                        // the event holds a runtime.pollDesc, packed in ways that changed: the right one names this descriptor
        uint64_t u = (uint64_t)e->udata, as[4] = {u >> 24 << 9, u >> 19 << 3, u >> 25 << 9, u};
        for (int i = 0; i < 4; i++) {
            uintptr_t d[6];
            if (!u || as[i] & 7 || !peek(as[i], d, sizeof d) || d[1] != e->ident) continue;
            // A library may read for the goroutine that asked. So keep what every parked one was doing before this answer is handed out
            for (uintptr_t k = 0; slow && k < many && peek(list + k * 8, &g, 8); k++) {
                int m = go_frames(g, w);
                if (m > 1) { pairs[found++] = g; pairs[found++] = stack_out(t, w, m, 0); }
            }
            if (found) PUTS(t, R_GO, pairs, found * 8, t0);
            int n = go_frames(d[e->filter == EVFILT_WRITE ? 5 : 4], w);
            return n > 1 ? stack_out(t, w, n, 0) : 0;
        }
        return 0;
    }
    if (!go_sleep || !slow) return 0;   // a timer: named only when every goroutine that sleeps does so at the same place
    uint64_t one = 0;
    for (uintptr_t i = 0; i < many; i++) {
        if (!peek(list + i * 8, &g, 8)) return 0;
        int n = go_frames(g, w), sleeps = 0;
        for (int k = 0; k < n && k < 4; k++) sleeps |= w[k] >= go_sleep && w[k] < go_sleep_end;
        if (!sleeps) continue;
        uint64_t s = stack_out(t, w, n, 0);
        if (one && one != s) return 0;
        one = s;
    }
    return one;
}

// --- calls ---

static void flush_one(T *t, Many *m) {
    if (m->n) PUT(t, R_MANY, m->first, m->last, m->kind | (uint64_t)m->n << 16, m->spent, m->a, m->bytes, m->stack, m->failed);
    m->n = 0;
}
static void flush(T *t) {
    for (uint32_t b = t->live; b; b &= b - 1) flush_one(t, &t->many[__builtin_ctz(b)]);
    t->live = 0;
}
static void small(T *t, int kind, uint64_t t0, uint64_t t1, uint64_t a, uint64_t bytes, int failed, void *frame, uint32_t times) {
    uint64_t k = mix(mix(place_key(t, frame), kind), a);
    int i = (int)(k >> 60);
    Many *m = &t->many[i];
    if (m->n && (m->key != k || t1 - m->first > WINDOW)) {
        uint64_t s = m->key == k ? m->stack : 0;
        flush_one(t, m);
        if (s) { *m = (Many){k, a, 0, 0, t0, t1, s, 0, 0, kind}; t->live |= 1u << i; }
    }
    if (!m->n && m->first != t0) { *m = (Many){k, a, 0, 0, t0, t1, stack_of(t, frame), 0, 0, kind}; t->live |= 1u << i; }
    m->n += times;
    m->failed += failed;
    m->bytes += bytes;
    m->spent += (t1 - t0) * times;
    m->last = t1;
}
static inline T *in(void) {
    if (!on) return 0;
    T *t = me();
    if (!t || t->busy) return 0;
    t->busy = 1;
    return t;
}
static void out(T *t, int kind, uint64_t t0, uint64_t a, uint64_t b, uint64_t bytes, int failed, int why, int each, void *frame) {
    int e = errno;
    uint64_t t1 = now();
    t->named++;
    if (t1 - t0 < LONG && !each) small(t, kind, t0, t1, a, bytes, failed, frame, 1);
    else {
        uint64_t s = t->instead ? t->instead : stack_of(t, frame);
        flush(t);
        t->instead = 0;
        PUT(t, R_CALL, t0, t1, kind | (uint64_t)why << 16 | (uint64_t)(failed ? (e ? e : 255) : 0) << 32, a, b, bytes, cpu(), s);
    }
    t->busy = 0;
    errno = e;
}
#define FRAME __builtin_frame_address(0)

#include "memory.h"

// --- descriptors ---

static uint32_t what_fd(T *t, int fd) {
    if (fd < 0 || fd >= 8192) return 0;
    uint32_t id = fds[fd];
    if (id) return id;
    int e = errno;
    char s[1200] = "";
    uint64_t kind = 'o', x = 0, y = 0;
    struct stat st;
    if (fstat(fd, &st)) { errno = e; return 0; }
    if (S_ISREG(st.st_mode) || S_ISDIR(st.st_mode) || S_ISCHR(st.st_mode) || S_ISBLK(st.st_mode)) {
        kind = isatty(fd) ? 't' : S_ISCHR(st.st_mode) ? 'c' : 'f';
        if (fcntl(fd, F_GETPATH, s)) s[0] = 0;
    } else if (S_ISSOCK(st.st_mode)) {
        struct sockaddr_storage a = {0};
        socklen_t n = sizeof a;
        kind = 's';
        if (!getpeername(fd, (struct sockaddr *)&a, &n) || (n = sizeof a, !getsockname(fd, (struct sockaddr *)&a, &n))) {
            if (a.ss_family == AF_INET) {
                struct sockaddr_in *q = (void *)&a;
                uint32_t ip = ntohl(q->sin_addr.s_addr);
                snprintf(s, sizeof s, "%u.%u.%u.%u:%u", ip >> 24, ip >> 16 & 255, ip >> 8 & 255, ip & 255, ntohs(q->sin_port));
            } else if (a.ss_family == AF_INET6) {
                struct sockaddr_in6 *q = (void *)&a;
                char b[64];
                inet_ntop(AF_INET6, &q->sin6_addr, b, sizeof b);
                snprintf(s, sizeof s, "[%s]:%u", b, ntohs(q->sin6_port));
            } else {
                kind = 'u';
                struct socket_fdinfo si;
                if (proc_pidfdinfo(getpid(), fd, PROC_PIDFDSOCKETINFO, &si, sizeof si) == sizeof si && si.psi.soi_kind == SOCKINFO_UN) {
                    x = si.psi.soi_so;
                    y = si.psi.soi_proto.pri_un.unsi_conn_so;
                    memcpy(s, si.psi.soi_proto.pri_un.unsi_caddr.ua_sun.sun_path, 100);
                }
            }
        }
    } else if (S_ISFIFO(st.st_mode)) {
        struct pipe_fdinfo pi;
        kind = 'p';
        if (proc_pidfdinfo(getpid(), fd, PROC_PIDFDPIPEINFO, &pi, sizeof pi) == sizeof pi) { x = pi.pipeinfo.pipe_handle; y = pi.pipeinfo.pipe_peerhandle; }
    }
    id = atomic_fetch_add(&next_fd, 1) + 1;
    PUTS(t, R_FD, s, strlen(s), now(), id | (uint64_t)fd << 32, kind, x, y);
    fd_kind[fd] = (uint8_t)kind;
    fds[fd] = id;
    errno = e;
    return id;
}
static inline void forget_fd(int fd) { if (fd >= 0 && fd < 8192) fds[fd] = 0; }
static inline int talks(int fd) { return fd >= 0 && fd < 8192 && (fd_kind[fd] == 'p' || fd_kind[fd] == 'u'); }

#define IO(kind, ret, name, params, fd, args) \
    static ret w_##name params { T *t = in(); if (!t) return name args; uint32_t id_ = what_fd(t, fd); uint64_t t0 = now(); ret r = name args; \
        out(t, kind, t0, id_, 0, r > 0 ? r : 0, r < 0, 0, talks(fd), FRAME); return r; }
#define PLAIN(kind, ret, name, params, bad, args) \
    static ret w_##name params { T *t = in(); if (!t) return name args; uint64_t t0 = now(); ret r = name args; out(t, kind, t0, 0, 0, 0, r == bad, 0, 0, FRAME); return r; }

extern ssize_t __read_nocancel(int, void *, size_t), __write_nocancel(int, const void *, size_t), __pread_nocancel(int, void *, size_t, off_t),
    __recvfrom_nocancel(int, void *, size_t, int, struct sockaddr *, socklen_t *), __sendto_nocancel(int, const void *, size_t, int, const struct sockaddr *, socklen_t);
extern int __close_nocancel(int), __open_nocancel(const char *, int, mode_t);
IO(K_read, ssize_t, read, (int d, void *p, size_t n), d, (d, p, n))
IO(K_read, ssize_t, __read_nocancel, (int d, void *p, size_t n), d, (d, p, n))
IO(K_write, ssize_t, write, (int d, const void *p, size_t n), d, (d, p, n))
IO(K_write, ssize_t, __write_nocancel, (int d, const void *p, size_t n), d, (d, p, n))
IO(K_pread, ssize_t, pread, (int d, void *p, size_t n, off_t o), d, (d, p, n, o))
IO(K_pread, ssize_t, __pread_nocancel, (int d, void *p, size_t n, off_t o), d, (d, p, n, o))
IO(K_pwrite, ssize_t, pwrite, (int d, const void *p, size_t n, off_t o), d, (d, p, n, o))
IO(K_readv, ssize_t, readv, (int d, const struct iovec *v, int n), d, (d, v, n))
IO(K_writev, ssize_t, writev, (int d, const struct iovec *v, int n), d, (d, v, n))
IO(K_recv, ssize_t, recv, (int d, void *p, size_t n, int g), d, (d, p, n, g))
IO(K_recv, ssize_t, recvfrom, (int d, void *p, size_t n, int g, struct sockaddr *a, socklen_t *l), d, (d, p, n, g, a, l))
IO(K_recv, ssize_t, recvmsg, (int d, struct msghdr *m, int g), d, (d, m, g))
IO(K_send, ssize_t, send, (int d, const void *p, size_t n, int g), d, (d, p, n, g))
IO(K_send, ssize_t, sendto, (int d, const void *p, size_t n, int g, const struct sockaddr *a, socklen_t l), d, (d, p, n, g, a, l))
IO(K_send, ssize_t, sendmsg, (int d, const struct msghdr *m, int g), d, (d, m, g))
IO(K_lseek, off_t, lseek, (int d, off_t o, int w), d, (d, o, w))
IO(K_fsync, int, fsync, (int d), d, (d))
IO(K_truncate, int, ftruncate, (int d, off_t o), d, (d, o))
IO(K_flock, int, flock, (int d, int op), d, (d, op))
IO(K_stat, int, fstat, (int d, struct stat *s), d, (d, s))
extern int flock(int, int);
extern int sendfile(int, int, off_t, off_t *, struct sf_hdtr *, int);
IO(K_sendfile, int, sendfile, (int f, int d, off_t o, off_t *l, struct sf_hdtr *h, int g), d, (f, d, o, l, h, g))

static int w_connect(int d, const struct sockaddr *a, socklen_t n) {
    T *t = in();
    if (!t) return connect(d, a, n);
    uint64_t t0 = now();
    int r = connect(d, a, n), e = errno;
    forget_fd(d);
    uint32_t f = what_fd(t, d);
    errno = e;
    out(t, K_connect, t0, f, 0, 0, r < 0 && e != EINPROGRESS, 0, 0, FRAME);
    return r;
}
static int w_accept(int d, struct sockaddr *a, socklen_t *n) {
    T *t = in();
    if (!t) return accept(d, a, n);
    uint32_t f = what_fd(t, d);
    uint64_t t0 = now();
    int r = accept(d, a, n);
    forget_fd(r);
    out(t, K_accept, t0, f, 0, 0, r < 0, 0, 0, FRAME);
    return r;
}
static int w_close(int d) {
    T *t = in();
    if (!t) { forget_fd(d); return close(d); }
    uint32_t f = d >= 0 && d < 8192 ? fds[d] : 0;
    int speaks = f && talks(d);
    forget_fd(d);
    uint64_t t0 = now();
    int r = close(d);
    out(t, K_close, t0, f, 0, 0, r < 0, 0, speaks, FRAME);
    return r;
}
static int w___close_nocancel(int d) { forget_fd(d); return __close_nocancel(d); }
static int w_dup2(int a, int b) { forget_fd(b); return dup2(a, b); }
static int w_socket(int a, int b, int c) {
    T *t = in();
    if (!t) return socket(a, b, c);
    uint64_t t0 = now();
    int r = socket(a, b, c);
    forget_fd(r);
    out(t, K_socket, t0, 0, 0, 0, r < 0, 0, 0, FRAME);
    return r;
}
static int w_open(const char *p, int g, ...) {
    va_list v;
    va_start(v, g);
    int m = g & O_CREAT ? va_arg(v, int) : 0;
    va_end(v);
    T *t = in();
    if (!t) { int r = open(p, g, m); forget_fd(r); return r; }
    uint64_t t0 = now();
    int r = open(p, g, m);
    forget_fd(r);
    out(t, K_open, t0, 0, 0, 0, r < 0, 0, 0, FRAME);
    return r;
}
static int w___open_nocancel(const char *p, int g, mode_t m) { int r = __open_nocancel(p, g, m); forget_fd(r); return r; }
static int w_openat(int d, const char *p, int g, ...) {
    va_list v;
    va_start(v, g);
    int m = g & O_CREAT ? va_arg(v, int) : 0;
    va_end(v);
    T *t = in();
    if (!t) { int r = openat(d, p, g, m); forget_fd(r); return r; }
    uint64_t t0 = now();
    int r = openat(d, p, g, m);
    forget_fd(r);
    out(t, K_open, t0, 0, 0, 0, r < 0, 0, 0, FRAME);
    return r;
}
static int w_fcntl(int d, int cmd, ...) {
    va_list v;
    va_start(v, cmd);
    long x = va_arg(v, long);
    va_end(v);
    T *t = in();
    if (!t) return fcntl(d, cmd, x);
    uint32_t f = what_fd(t, d);
    uint64_t t0 = now();
    int r = fcntl(d, cmd, x);
    if (cmd == F_DUPFD || cmd == F_DUPFD_CLOEXEC) forget_fd(r);
    out(t, cmd == F_FULLFSYNC ? K_fullfsync : cmd == F_BARRIERFSYNC ? K_barrierfsync : K_fcntl, t0, f, 0, 0, r < 0, 0, 0, FRAME);
    return r;
}
static int w_ioctl(int d, unsigned long q, ...) {
    va_list v;
    va_start(v, q);
    void *x = va_arg(v, void *);
    va_end(v);
    T *t = in();
    if (!t) return ioctl(d, q, x);
    uint32_t f = what_fd(t, d);
    uint64_t t0 = now();
    int r = ioctl(d, q, x);
    out(t, K_ioctl, t0, f, 0, 0, r < 0, 0, 0, FRAME);
    return r;
}
PLAIN(K_stat, int, stat, (const char *p, struct stat *s), -1, (p, s))
PLAIN(K_stat, int, lstat, (const char *p, struct stat *s), -1, (p, s))
PLAIN(K_stat, int, fstatat, (int d, const char *p, struct stat *s, int g), -1, (d, p, s, g))
PLAIN(K_access, int, access, (const char *p, int m), -1, (p, m))
PLAIN(K_unlink, int, unlink, (const char *p), -1, (p))
PLAIN(K_unlink, int, rmdir, (const char *p), -1, (p))
PLAIN(K_rename, int, rename, (const char *a, const char *b), -1, (a, b))
PLAIN(K_mkdir, int, mkdir, (const char *a, mode_t m), -1, (a, m))
PLAIN(K_munmap, int, munmap, (void *p, size_t n), -1, (p, n))
PLAIN(K_madvise, int, madvise, (void *p, size_t n, int a), -1, (p, n, a))
PLAIN(K_mprotect, int, mprotect, (void *p, size_t n, int a), -1, (p, n, a))
PLAIN(K_msync, int, msync, (void *p, size_t n, int a), -1, (p, n, a))
PLAIN(K_yield, int, sched_yield, (void), -1, ())
PLAIN(K_sigwait, int, sigwait, (const sigset_t *s, int *g), -1, (s, g))
static void *w_mmap(void *p, size_t n, int a, int b, int d, off_t o) {
    T *t = in();
    if (!t) return mmap(p, n, a, b, d, o);
    uint64_t t0 = now();
    void *r = mmap(p, n, a, b, d, o);
    out(t, K_mmap, t0, 0, 0, n, r == MAP_FAILED, 0, 0, FRAME);
    return r;
}
static int w_getaddrinfo(const char *n, const char *s, const struct addrinfo *h, struct addrinfo **o) {
    T *t = in();
    if (!t) return getaddrinfo(n, s, h, o);
    uint64_t t0 = now();
    int r = getaddrinfo(n, s, h, o);
    out(t, K_getaddrinfo, t0, 0, 0, 0, r != 0, 0, 0, FRAME);
    return r;
}

// --- waiting for one of several things ---

static int w_poll(struct pollfd *p, nfds_t n, int ms) {
    T *t = in();
    if (!t) return poll(p, n, ms);
    uint64_t t0 = now();
    int r = poll(p, n, ms), first = -1;
    int e = errno;
    for (nfds_t i = 0; r > 0 && i < n; i++) if (p[i].revents) { first = p[i].fd; break; }
    uint32_t f = first >= 0 ? what_fd(t, first) : n == 1 ? what_fd(t, p[0].fd) : 0;
    errno = e;
    out(t, n || ms < 0 ? K_poll : K_sleep, t0, f, ms > 0 ? ms * 1000000ull : 0, 0, r < 0, r == 0 ? W_TIMEOUT : W_READY, talks(first), FRAME);
    return r;
}
static int any_fd(int n, const fd_set *a, const fd_set *b) {
    for (int i = 0; i < n && i < 8192; i++)
        if ((a && ((const int32_t *)a)[i / 32] >> (i % 32) & 1) || (b && ((const int32_t *)b)[i / 32] >> (i % 32) & 1)) return i;
    return -1;
}
extern int select_ext(int, fd_set *, fd_set *, fd_set *, struct timeval *) __asm("_select$DARWIN_EXTSN");
extern int select_1050(int, fd_set *, fd_set *, fd_set *, struct timeval *) __asm("_select");
#define SELECT(name) \
    static int w_##name(int n, fd_set *a, fd_set *b, fd_set *c, struct timeval *v) { \
        T *t = in(); if (!t) return name(n, a, b, c, v); \
        uint64_t ask = v ? v->tv_sec * 1000000000ull + v->tv_usec * 1000ull : 0, t0 = now(); \
        int first = n ? any_fd(n, a, b) : -1, r = name(n, a, b, c, v), e = errno; \
        if (r > 0) first = any_fd(n, a, b); \
        uint32_t f = first >= 0 ? what_fd(t, first) : 0; errno = e; \
        out(t, n ? K_select : K_sleep, t0, f, ask, 0, r < 0, r == 0 ? W_TIMEOUT : W_READY, r > 0 && talks(first), FRAME); return r; }
SELECT(select_ext)
SELECT(select_1050)
extern int pselect_ext(int, fd_set *, fd_set *, fd_set *, const struct timespec *, const sigset_t *) __asm("_pselect$DARWIN_EXTSN");
extern int pselect_ext_nc(int, fd_set *, fd_set *, fd_set *, const struct timespec *, const sigset_t *) __asm("_pselect$DARWIN_EXTSN$NOCANCEL");
extern int pselect_1050(int, fd_set *, fd_set *, fd_set *, const struct timespec *, const sigset_t *) __asm("_pselect");
extern int pselect_nc(int, fd_set *, fd_set *, fd_set *, const struct timespec *, const sigset_t *) __asm("_pselect$NOCANCEL");
#define PSELECT(name) \
    static int w_##name(int n, fd_set *a, fd_set *b, fd_set *c, const struct timespec *v, const sigset_t *s) { \
        T *t = in(); if (!t) return name(n, a, b, c, v, s); \
        uint64_t ask = v ? v->tv_sec * 1000000000ull + v->tv_nsec : 0, t0 = now(); \
        int first = n ? any_fd(n, a, b) : -1, r = name(n, a, b, c, v, s), e = errno; \
        if (r > 0) first = any_fd(n, a, b); \
        uint32_t f = first >= 0 ? what_fd(t, first) : 0; errno = e; \
        out(t, n ? K_select : K_sleep, t0, f, ask, 0, r < 0, r == 0 ? W_TIMEOUT : W_READY, r > 0 && talks(first), FRAME); return r; }
PSELECT(pselect_ext)
PSELECT(pselect_ext_nc)
PSELECT(pselect_1050)
PSELECT(pselect_nc)

static uint64_t event_out(T *t, int kq, const struct kevent *e, int *why, int *each) {
    switch (e->filter) {
    case EVFILT_READ: case EVFILT_WRITE: *why = W_READY; *each = talks((int)e->ident); return what_fd(t, (int)e->ident);
    case EVFILT_TIMER: *why = W_TIMER; return 0;
    case EVFILT_USER: *why = W_USER; *each = 1; return (uint64_t)kq << 32 | (uint32_t)e->ident;
    case EVFILT_PROC: *why = W_CHILD; return e->ident;
    case EVFILT_MACHPORT: *why = W_PORT; return e->ident;
    default: *why = W_OTHER; return 0;
    }
}
static int w_kevent(int kq, const struct kevent *c, int nc, struct kevent *e, int ne, const struct timespec *v) {
    T *t = in();
    if (!t) return kevent(kq, c, nc, e, ne, v);
    uint64_t t0 = now();
    for (int i = 0; i < nc; i++) if (c[i].filter == EVFILT_USER && c[i].fflags & NOTE_TRIGGER) PUT(t, R_WAKE, t0, (uint64_t)kq << 32 | (uint32_t)c[i].ident, 1);
    int r = kevent(kq, c, nc, e, ne, v), er = errno, why = W_TIMEOUT, each = 0;
    uint64_t a = r > 0 && ne > 0 ? event_out(t, kq, e, &why, &each) : 0;
    if (go_all && r >= 0 && now() - t0 > LONG) t->instead = go_waited(t, e, r, t0);
    errno = er;
    out(t, K_kevent, t0, a, v ? v->tv_sec * 1000000000ull + v->tv_nsec : 0, 0, r < 0, why, each && now() - t0 > 100, FRAME);
    return r;
}

// --- sleeping. The time asked for goes along, so that what the timer adds can be told ---

static int w_nanosleep(const struct timespec *a, struct timespec *b) {
    T *t = in();
    if (!t) return nanosleep(a, b);
    uint64_t ask = a ? a->tv_sec * 1000000000ull + a->tv_nsec : 0, t0 = now();
    int r = nanosleep(a, b);
    out(t, K_sleep, t0, 0, ask, 0, r < 0, W_TIMEOUT, 1, FRAME);
    return r;
}
static int w_usleep(useconds_t u) {
    T *t = in();
    if (!t) return usleep(u);
    uint64_t t0 = now();
    int r = usleep(u);
    out(t, K_sleep, t0, 0, u * 1000ull, 0, r < 0, W_TIMEOUT, 1, FRAME);
    return r;
}
static unsigned w_sleep(unsigned s) {
    T *t = in();
    if (!t) return sleep(s);
    uint64_t t0 = now();
    unsigned r = sleep(s);
    out(t, K_sleep, t0, 0, s * 1000000000ull, 0, r > 0, W_TIMEOUT, 1, FRAME);
    return r;
}
static kern_return_t w_mach_wait_until(uint64_t until) {
    T *t = in();
    if (!t) return mach_wait_until(until);
    uint64_t t0 = now();
    kern_return_t r = mach_wait_until(until);
    out(t, K_sleep, t0, 0, until > t0 ? (until - t0) * 125 / 3 : 0, 0, r != 0, W_TIMEOUT, 1, FRAME);
    return r;
}

// --- locks. A lock that is free costs a count; only one that isn't is timed ---

#define WAIT_ON(p) atomic_fetch_add(&waiting_on[bucket(p)], 1)
#define DONE_ON(p) atomic_fetch_sub(&waiting_on[bucket(p)], 1)
static void wake(const void *p, int what) {
    if (!on || !atomic_load_explicit(&waiting_on[bucket(p)], memory_order_relaxed)) return;
    T *t = me();
    if (!t || t->busy) return;
    PUT(t, R_WAKE, now(), (uint64_t)p, what);
}
static int w_pthread_mutex_lock(pthread_mutex_t *m) {
    if (!on) return pthread_mutex_lock(m);
    int r = pthread_mutex_trylock(m);
    if (r != EBUSY) return r == 0 ? 0 : pthread_mutex_lock(m);
    T *t = in();
    if (!t) return pthread_mutex_lock(m);
    WAIT_ON(m);
    uint64_t t0 = now();
    r = pthread_mutex_lock(m);
    DONE_ON(m);
    out(t, K_mutex, t0, (uint64_t)m, 0, 0, r != 0, 0, 1, FRAME);
    return r;
}
static int w_pthread_mutex_unlock(pthread_mutex_t *m) { wake(m, 2); return pthread_mutex_unlock(m); }
#define COND(name, params, args, asked) \
    static int w_##name params { T *t = in(); if (!t) { wake(m, 2); return name args; } \
        if (atomic_load(&waiting_on[bucket(m)])) PUT(t, R_WAKE, now(), (uint64_t)m, 2); \
        WAIT_ON(c); WAIT_ON(m); uint64_t t0 = now(); int r = name args; DONE_ON(c); DONE_ON(m); \
        out(t, K_cond, t0, (uint64_t)c, (uint64_t)m, asked, 0, r == ETIMEDOUT ? W_TIMEOUT : W_READY, 1, FRAME); return r; }
COND(pthread_cond_wait, (pthread_cond_t *c, pthread_mutex_t *m), (c, m), 0)
COND(pthread_cond_timedwait, (pthread_cond_t *c, pthread_mutex_t *m, const struct timespec *v), (c, m, v), 1)
COND(pthread_cond_timedwait_relative_np, (pthread_cond_t *c, pthread_mutex_t *m, const struct timespec *v), (c, m, v), 1)
static int w_pthread_cond_signal(pthread_cond_t *c) { wake(c, 3); return pthread_cond_signal(c); }
static int w_pthread_cond_broadcast(pthread_cond_t *c) { wake(c, 3); return pthread_cond_broadcast(c); }
static int w_pthread_rwlock_rdlock(pthread_rwlock_t *m) {
    if (!on || pthread_rwlock_tryrdlock(m) == 0) return on ? 0 : pthread_rwlock_rdlock(m);
    T *t = in();
    if (!t) return pthread_rwlock_rdlock(m);
    WAIT_ON(m);
    uint64_t t0 = now();
    int r = pthread_rwlock_rdlock(m);
    DONE_ON(m);
    out(t, K_rwlock, t0, (uint64_t)m, 0, 0, r != 0, 0, 1, FRAME);
    return r;
}
static int w_pthread_rwlock_wrlock(pthread_rwlock_t *m) {
    if (!on || pthread_rwlock_trywrlock(m) == 0) return on ? 0 : pthread_rwlock_wrlock(m);
    T *t = in();
    if (!t) return pthread_rwlock_wrlock(m);
    WAIT_ON(m);
    uint64_t t0 = now();
    int r = pthread_rwlock_wrlock(m);
    DONE_ON(m);
    out(t, K_rwlock, t0, (uint64_t)m, 0, 0, r != 0, 0, 1, FRAME);
    return r;
}
static int w_pthread_rwlock_unlock(pthread_rwlock_t *m) { wake(m, 2); return pthread_rwlock_unlock(m); }
static int w_pthread_join(pthread_t p, void **v) {
    T *t = in();
    if (!t) return pthread_join(p, v);
    uint64_t t0 = now();
    int r = pthread_join(p, v);
    out(t, K_join, t0, (uint64_t)p, 0, 0, r != 0, 0, 1, FRAME);
    return r;
}
static int w_sem_wait(sem_t *s) {
    T *t = in();
    if (!t) return sem_wait(s);
    WAIT_ON(s);
    uint64_t t0 = now();
    int r = sem_wait(s);
    DONE_ON(s);
    out(t, K_semaphore, t0, (uint64_t)s, 0, 0, r != 0, 0, 1, FRAME);
    return r;
}
static int w_sem_post(sem_t *s) { wake(s, 3); return sem_post(s); }
static long w_dispatch_semaphore_wait(dispatch_semaphore_t s, dispatch_time_t until) {
    if (!on || until == DISPATCH_TIME_NOW) return dispatch_semaphore_wait(s, until);
    if (dispatch_semaphore_wait(s, DISPATCH_TIME_NOW) == 0) return 0;
    T *t = in();
    if (!t) return dispatch_semaphore_wait(s, until);
    WAIT_ON(s);
    uint64_t t0 = now();
    long r = dispatch_semaphore_wait(s, until);
    DONE_ON(s);
    out(t, K_semaphore, t0, (uint64_t)s, 0, 0, 0, r ? W_TIMEOUT : W_READY, 1, FRAME);
    return r;
}
static long w_dispatch_semaphore_signal(dispatch_semaphore_t s) { wake(s, 3); return dispatch_semaphore_signal(s); }
static long w_dispatch_group_wait(dispatch_group_t g, dispatch_time_t until) {
    T *t = in();
    if (!t) return dispatch_group_wait(g, until);
    WAIT_ON(g);
    uint64_t t0 = now();
    long r = dispatch_group_wait(g, until);
    DONE_ON(g);
    out(t, K_group, t0, (uint64_t)g, 0, 0, 0, r ? W_TIMEOUT : W_READY, 1, FRAME);
    return r;
}
static void w_dispatch_group_leave(dispatch_group_t g) { wake(g, 3); dispatch_group_leave(g); }
static void w_os_unfair_lock_lock(os_unfair_lock_t m) {
    if (!on) return os_unfair_lock_lock(m);
    if (os_unfair_lock_trylock(m)) return;
    T *t = in();
    if (!t) return os_unfair_lock_lock(m);
    WAIT_ON(m);
    uint64_t t0 = now();
    os_unfair_lock_lock(m);
    DONE_ON(m);
    out(t, K_unfair_lock, t0, (uint64_t)m, 0, 0, 0, 0, 1, FRAME);
}
static void w_os_unfair_lock_unlock(os_unfair_lock_t m) { wake(m, 2); os_unfair_lock_unlock(m); }
extern int __ulock_wait(uint32_t, void *, uint64_t, uint32_t), __ulock_wake(uint32_t, void *, uint64_t);
static int w___ulock_wait(uint32_t op, void *p, uint64_t v, uint32_t us) {
    T *t = in();
    if (!t) return __ulock_wait(op, p, v, us);
    WAIT_ON(p);
    uint64_t t0 = now();
    int r = __ulock_wait(op, p, v, us);
    DONE_ON(p);
    out(t, K_address_wait, t0, (uint64_t)p, us * 1000ull, 0, 0, r == -ETIMEDOUT ? W_TIMEOUT : W_READY, 1, FRAME);
    return r;
}
static int w___ulock_wake(uint32_t op, void *p, uint64_t v) { wake(p, 3); return __ulock_wake(op, p, v); }

// --- threads and processes ---

typedef struct { void *(*f)(void *); void *arg; uint64_t id; } Start;
static void *thread_main(void *p) {
    Start s = *(Start *)p;
    free(p);
    T *t = on ? me() : 0;
    if (t) PUT(t, R_THREAD, now(), 1, s.id, (uint64_t)pthread_self(), cpu());
    return s.f(s.arg);
}
static void thread_gone(void *p) {
    T *t = p;
    if (!on || t->generation != generation) return;
    t->busy = 1;
    flush(t);
    PUT(t, R_THREAD, now(), 2, 0, (uint64_t)pthread_self(), cpu(), t->allocs, t->frees, t->named);
    heap_out(t, t);
    t->python = 0;
    t->tid = 0;
    t->allocs = t->frees = t->named = 0;
    t->at = t->end = 0;
    atomic_store(&t->used, 0);
}
static int w_pthread_create(pthread_t *p, const pthread_attr_t *a, void *(*f)(void *), void *arg) {
    T *t = in();
    if (!t) return pthread_create(p, a, f, arg);
    Start *s = malloc(sizeof *s);
    if (!s) { t->busy = 0; return pthread_create(p, a, f, arg); }
    *s = (Start){f, arg, atomic_fetch_add(&next_thread, 1) + 1};
    uint64_t id = s->id, t0 = now();
    int r = pthread_create(p, a, thread_main, s);
    if (r) free(s);
    out(t, K_thread_create, t0, id, 0, 0, r != 0, 0, 1, FRAME);
    return r;
}
static void child_out(T *t, uint64_t t0, pid_t pid, int how, const char *name) {
    char s[200];
    const char *b = name ? strrchr(name, '/') : 0;
    strlcpy(s, b ? b + 1 : name ? name : "", sizeof s);
    PUTS(t, R_CHILD, s, strlen(s), t0, now(), (uint64_t)pid, how);
}
static int w_posix_spawn(pid_t *p, const char *f, const posix_spawn_file_actions_t *a, const posix_spawnattr_t *b, char *const c[], char *const e[]) {
    T *t = in();
    pid_t mine = 0;
    if (!t) return posix_spawn(p, f, a, b, c, e);
    uint64_t t0 = now();
    int r = posix_spawn(&mine, f, a, b, c, e);
    if (!r) child_out(t, t0, mine, 1, f);
    out(t, K_spawn, t0, mine, 0, 0, r != 0, 0, 1, FRAME);
    if (p && !r) *p = mine;
    return r;
}
static int w_posix_spawnp(pid_t *p, const char *f, const posix_spawn_file_actions_t *a, const posix_spawnattr_t *b, char *const c[], char *const e[]) {
    T *t = in();
    pid_t mine = 0;
    if (!t) return posix_spawnp(p, f, a, b, c, e);
    uint64_t t0 = now();
    int r = posix_spawnp(&mine, f, a, b, c, e);
    if (!r) child_out(t, t0, mine, 1, f);
    out(t, K_spawn, t0, mine, 0, 0, r != 0, 0, 1, FRAME);
    if (p && !r) *p = mine;
    return r;
}
static pid_t w_fork(void) {
    T *t = in();
    if (!t) return fork();
    uint64_t t0 = now();
    pid_t r = fork();
    if (r == 0) return 0;           // the child has a file of its own by now
    if (r > 0) child_out(t, t0, r, 2, 0);
    out(t, K_fork, t0, r > 0 ? r : 0, 0, 0, r < 0, 0, 1, FRAME);
    return r;
}
static void ending(void);
static int w_execve(const char *f, char *const a[], char *const e[]) {
    if (on) { T *t = me(); if (t) child_out(t, now(), getpid(), 3, f); ending(); }
    int r = execve(f, a, e);
    return r;
}
static int w_execv(const char *f, char *const a[]) { extern char **environ; return w_execve(f, a, environ); }
static pid_t waited(pid_t p, int *st, int opt, struct rusage *u, void *frame) {
    struct rusage own;
    if (!u) u = &own;
    T *t = in();
    if (!t) return wait4(p, st, opt, u);
    uint64_t t0 = now();
    pid_t r = wait4(p, st, opt, u);
    uint64_t c = r > 0 ? u->ru_utime.tv_sec * 1000000ull + u->ru_utime.tv_usec + u->ru_stime.tv_sec * 1000000ull + u->ru_stime.tv_usec : 0;
    out(t, K_waitpid, t0, r > 0 ? r : p > 0 ? p : 0, c, 0, r < 0, r == 0 ? W_TIMEOUT : W_READY, r > 0, frame);
    return r;
}
static pid_t w_wait4(pid_t p, int *st, int opt, struct rusage *u) { return waited(p, st, opt, u, FRAME); }
static pid_t w_waitpid(pid_t p, int *st, int opt) { return waited(p, st, opt, 0, FRAME); }
static pid_t w_wait(int *st) { return waited(-1, st, 0, 0, FRAME); }

// --- memory. Every call is counted and one in 61 is timed; the summed time is 61 times what those took ---

static inline T *allocating(void) {
    T *t;
    if (!on || !(t = pthread_getspecific(key)) || t->generation != generation || t->busy) return 0;
    return t;
}
#define TIMED(kind, count, call, before, after) \
    t->count++; \
    if (--t->left) return call; \
    t->left = ALLOC_EVERY; \
    t->busy = 1; \
    uint64_t t0 = now(); \
    before call; \
    uint64_t t1 = now(); \
    int e = errno; \
    small(t, kind, t0, t1, 0, 0, 0, FRAME, ALLOC_EVERY); \
    errno = e; \
    t->busy = 0; \
    after;
static void *w_malloc(size_t n) { T *t = allocating(); if (!t) return malloc(n); TIMED(K_malloc, allocs, malloc(n), void *r =, return r) }
static void *w_calloc(size_t a, size_t b) { T *t = allocating(); if (!t) return calloc(a, b); TIMED(K_malloc, allocs, calloc(a, b), void *r =, return r) }
static void *w_realloc(void *p, size_t n) { T *t = allocating(); if (!t) return realloc(p, n); TIMED(K_malloc, allocs, realloc(p, n), void *r =, return r) }
static int w_posix_memalign(void **p, size_t a, size_t n) {
    T *t = allocating();
    if (!t) return posix_memalign(p, a, n);
    TIMED(K_malloc, allocs, posix_memalign(p, a, n), int r =, return r)
}
static void w_free(void *p) { T *t = allocating(); if (!t || !p) return free(p); TIMED(K_free, frees, free(p), , return) }

// --- copies from memory to memory. A small one costs one comparison more; the others are timed and summed by place ---

#define COPY_LEAST 4096
#define COPY(n, call) \
    T *t; \
    if (n < COPY_LEAST || !(t = allocating())) return call; \
    t->busy = 1; \
    uint64_t t0 = now(); \
    void *r = call; \
    uint64_t t1 = now(); \
    int e = errno; \
    small(t, K_copy, t0, t1, 0, n, 0, FRAME, 1); \
    errno = e; \
    t->busy = 0; \
    return r;
extern void *__memcpy_chk(void *, const void *, size_t, size_t), *__memmove_chk(void *, const void *, size_t, size_t);
static void *w_memcpy(void *to, const void *from, size_t n) { COPY(n, memcpy(to, from, n)) }
static void *w_memmove(void *to, const void *from, size_t n) { COPY(n, memmove(to, from, n)) }
static void *w___memcpy_chk(void *to, const void *from, size_t n, size_t room) { COPY(n, __memcpy_chk(to, from, n, room)) }
static void *w___memmove_chk(void *to, const void *from, size_t n, size_t room) { COPY(n, __memmove_chk(to, from, n, room)) }

extern void _os_log_impl(void *, void *, uint8_t, const char *, uint8_t *, uint32_t);
static void w__os_log_impl(void *a, void *b, uint8_t c, const char *d, uint8_t *e, uint32_t f) {
    T *t = in();
    if (!t) return _os_log_impl(a, b, c, d, e, f);
    uint64_t t0 = now();
    _os_log_impl(a, b, c, d, e, f);
    out(t, K_os_log, t0, 0, 0, 0, 0, 0, 0, FRAME);
}

// --- looking at every thread ---

#define KNOWN 1024
static struct { mach_port_t port; uint64_t tid, used; int state; T *t; } known[KNOWN];
static int count;
static mach_port_t looker;

static T *of(uint64_t tid) {
    uint32_t n = made;
    for (uint32_t i = 0; i < n && i < THREADS; i++) if (all[i].used && all[i].tid == tid && all[i].generation == generation) return &all[i];
    return 0;
}
static void refresh(void) {
    thread_act_array_t list;
    mach_msg_type_number_t n;
    if (task_threads(mach_task_self(), &list, &n)) return;
    for (mach_msg_type_number_t i = 0; i < n; i++) {
        int have = list[i] == looker;
        for (int k = 0; k < count && !have; k++) have = known[k].port == list[i];
        if (have || count >= KNOWN) { mach_port_deallocate(mach_task_self(), list[i]); continue; }
        thread_identifier_info_data_t id;
        mach_msg_type_number_t c = THREAD_IDENTIFIER_INFO_COUNT;
        if (thread_info(list[i], THREAD_IDENTIFIER_INFO, (thread_info_t)&id, &c)) continue;
        known[count].port = list[i];
        known[count].tid = id.thread_id;
        known[count].used = ~0ull;
        known[count].state = -1;
        known[count].t = 0;
        count++;
    }
    vm_deallocate(mach_task_self(), (vm_address_t)list, n * sizeof *list);
}
/* a thread's energy so far in nJ, by macOS's own count: all of it, and on performance cores. libproc's PROC_PIDTHREADCOUNTS isn't in the public headers
   (xnu's proc_info_private.h): where it's missing both stay 0, and the answer has no energy by line. A running thread's count is fresh once it was stopped. */
static void energy_of(uint64_t tid, uint64_t out[2]) {
    struct { uint16_t n, a; uint32_t b; struct { uint64_t instructions, cycles, user, system, nj; } of[2]; } c;
    memset(&c, 0, sizeof c);
    out[0] = out[1] = 0;
    int e = errno;
    if (proc_pidinfo(getpid(), 34, tid, &c, sizeof c) == (int)sizeof c && c.n == 2) { out[0] = c.of[0].nj + c.of[1].nj; out[1] = c.of[0].nj; }
    errno = e;
}
static uint64_t looker_tid;
static void task_out(T *t) {
    task_events_info_data_t e;
    mach_msg_type_number_t n = TASK_EVENTS_INFO_COUNT;
    if (task_info(mach_task_self(), TASK_EVENTS_INFO, (task_info_t)&e, &n)) return;
    struct rusage_info_v6 r;
    memset(&r, 0, sizeof r);
    uint64_t ours[2] = {0, 0};
    if (looker_tid) energy_of(looker_tid, ours);
    proc_pid_rusage(getpid(), RUSAGE_INFO_V6, (rusage_info_t *)&r);
    task_vm_info_data_t v;
    mach_msg_type_number_t m = TASK_VM_INFO_COUNT;
    memset(&v, 0, sizeof v);
    task_info(mach_task_self(), TASK_VM_INFO, (task_info_t)&v, &m);
    PUT(t, R_TASK, now(), e.faults, e.pageins, e.cow_faults, e.syscalls_unix, e.syscalls_mach, e.csw, r.ri_runnable_time, r.ri_user_time, r.ri_system_time,
        v.decompressions, r.ri_user_ptime + r.ri_system_ptime, r.ri_cycles, r.ri_pcycles, r.ri_diskio_bytesread, r.ri_diskio_byteswritten,
        r.ri_energy_nj, r.ri_penergy_nj, ours[0]);
}
static void look_at(T *t, int k) {
    thread_extended_info_data_t x;
    mach_msg_type_number_t n = THREAD_EXTENDED_INFO_COUNT;
    if (thread_info(known[k].port, THREAD_EXTENDED_INFO, (thread_info_t)&x, &n)) {
        mach_port_deallocate(mach_task_self(), known[k].port);
        known[k] = known[--count];
        return;
    }
    uint64_t used = x.pth_user_time + x.pth_system_time;
    if (used == known[k].used && x.pth_run_state == known[k].state) return;
    known[k].used = used;
    known[k].state = x.pth_run_state;
    uint64_t w[NATIVE + PYTHON * 2], at = now();
    int native = 0, python = 0;
    T *o = known[k].t;
    if (!o || o->tid != known[k].tid) o = known[k].t = of(known[k].tid);
    if (thread_suspend(known[k].port)) return;
    arm_thread_state64_t s;
    n = ARM_THREAD_STATE64_COUNT;
    if (!thread_get_state(known[k].port, ARM_THREAD_STATE64, (thread_state_t)&s, &n)) {
        w[native++] = arm_thread_state64_get_pc(s) & 0x7fffffffffull;
        uintptr_t f = arm_thread_state64_get_fp(s), lr = arm_thread_state64_get_lr(s) & 0x7fffffffffull;
        if (lr) w[native++] = lr - 4;
        while (f && !(f & 7) && native < NATIVE) {
            uintptr_t two[2];
            if (!peek(f, two, 16) || !(two[1] & 0x7fffffffffull)) break;
            uint64_t pc = (two[1] & 0x7fffffffffull) - 4;
            if (pc != w[native - 1]) w[native++] = pc;
            if (two[0] <= f) break;
            f = two[0];
        }
        if (o) python = python_frames(t, o, w + native, 1);
    }
    uint64_t nj[2];
    energy_of(known[k].tid, nj);
    thread_resume(known[k].port);
    uint64_t h = stack_out(t, w, native, python);
    PUT(t, R_SAMPLE, at, known[k].tid, x.pth_user_time, x.pth_system_time, x.pth_run_state | (uint64_t)(uint32_t)x.pth_curpri << 32, h, nj[0], nj[1]);
}
static void *look(void *arg) {
    (void)arg;
    pthread_setname_np("perf-whole");
    pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);
    looker = pthread_mach_thread_np(pthread_self());
    pthread_threadid_np(0, &looker_tid);
    T *t = me();
    if (!t) return 0;
    t->busy = 1;
    looks = t->tid;
    PUT(t, R_THREAD, now(), 3, 0, (uint64_t)pthread_self(), 0);
    count = 0;
    uint64_t next = now();
    for (uint32_t i = 0; on; i++) {
        if (i % 8 == 0) refresh();
        for (int k = count - 1; k >= 0; k--) look_at(t, k);
        if (i % 4 == 0) task_out(t);
        memory_look(t, 0);
        next += 48000;              // 2 ms
        uint64_t n = now();
        if (next < n) next = n + 24000;
        mach_wait_until(next);
    }
    return 0;
}

// --- start and end ---

static void image(const struct mach_header *h, intptr_t slide) {
    Dl_info d;
    T *t = on ? me() : 0;
    if (!t || !dladdr(h, &d) || !d.dli_fname) return;
    int b = t->busy;
    t->busy = 1;
    PUTS(t, R_IMAGE, d.dli_fname, strlen(d.dli_fname), now(), (uint64_t)h, slide);
    go_look(h, slide);
    go_memory();
    if (!py && strstr(d.dli_fname, "ython")) { python_look(); python_memory(); }
    t->busy = b;
}
static int open_file(void) {
    char path[1200];
    snprintf(path, sizeof path, "%s/%d-%llx.w", folder, getpid(), now());
    int f = open(path, O_RDWR | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (f < 0) return 0;
    uint8_t *p = ftruncate(f, FILE_SIZE) ? MAP_FAILED : mmap(0, FILE_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED, f, 0);
    close(f);
    if (p == MAP_FAILED) return 0;
    base = p;
    atomic_store(&head, 0);
    return 1;
}
static void hello(int how) {
    T *t = me();
    if (!t) return;
    t->busy = 1;
    struct rusage_info_v6 r;
    memset(&r, 0, sizeof r);
    proc_pid_rusage(getpid(), RUSAGE_INFO_V6, (rusage_info_t *)&r);
    char name[1200] = "";
    proc_pidpath(getpid(), name, sizeof name);
    PUTS(t, R_INFO, name, strlen(name), born, r.ri_proc_start_abstime, getpid(), getppid(), how, t->tid, cpu(), now());
    snprintf(name, sizeof name, "%llx", (unsigned long long)base);
    PUTS(t, R_NAME, name, strlen(name), LOG_AT);
    if (how != 2) for (int i = 1; i < K_last; i++) PUTS(t, R_NAME, kind_name[i], strlen(kind_name[i]), i);
    task_out(t);
    t->busy = 0;
}
static void loader(void) {                       // it isn't in its own list of images
    task_dyld_info_data_t d;
    mach_msg_type_number_t n = TASK_DYLD_INFO_COUNT;
    if (!task_info(mach_task_self(), TASK_DYLD_INFO, (task_info_t)&d, &n) && me()) {
        uint64_t at = (uint64_t)((const struct dyld_all_image_infos *)d.all_image_info_addr)->dyldImageLoadAddress;
        PUTS(me(), R_IMAGE, "/usr/lib/dyld", 13, now(), at, 0);
    }
}
static void start_looking(void) {
    sigset_t most, had;
    sigfillset(&most);
    pthread_sigmask(SIG_SETMASK, &most, &had);
    pthread_t p;
    pthread_attr_t a;
    pthread_attr_init(&a);
    pthread_attr_setdetachstate(&a, PTHREAD_CREATE_DETACHED);
    pthread_create(&p, &a, look, 0);
    pthread_attr_destroy(&a);
    pthread_sigmask(SIG_SETMASK, &had, 0);
}
// Until after_fork the child's log is still the parent's, in the same place: what it wrote would land on the parent's records.
static void before_fork(void) { T *t = on ? me() : 0; if (t) t->forking = 1; }
static void fork_done(void) { T *t = on ? me() : 0; if (t) t->forking = 0; }
static void after_fork(void) {
    if (!on) return;
    on = 0;
    born = now();
    atomic_fetch_add(&generation, 1);
    base = 0;
    looker_tid = 0;
    memset((void *)fds, 0, sizeof fds);
    memset((void *)waiting_on, 0, sizeof waiting_on);
    T *mine = pthread_getspecific(key);
    for (uint32_t i = 0; i < made && i < THREADS; i++) if (&all[i] != mine) all[i].used = 0;
    if (!open_file()) return;
    memory_start(1);
    on = 1;
    hello(2);
    loader();
    for (uint32_t i = 0; i < _dyld_image_count(); i++) image(_dyld_get_image_header(i), _dyld_get_image_vmaddr_slide(i));
    start_looking();
}
static void ending(void) {
    if (!on) return;
    T *t = me();
    if (!t) return;
    t->busy = 1;
    uint64_t at = now(), a = 0, f = 0, n = 0;
    uint32_t m = made;
    for (uint32_t i = 0; i < m && i < THREADS; i++)
        if (all[i].used && all[i].generation == generation) { a += all[i].allocs; f += all[i].frees; n += all[i].named; if (&all[i] != t) flush(&all[i]); heap_out(t, &all[i]); }
    flush(t);
    task_out(t);
    memory_look(t, 1);
    PUT(t, R_THREAD, at, 4, dropped, now(), cpu(), a, f, n);
    t->busy = 0;
}
static void w__exit(int s) __attribute__((noreturn));
static void w__exit(int s) { ending(); on = 0; _exit(s); }
__attribute__((destructor)) static void last(void) { ending(); on = 0; }

__attribute__((constructor)) static void first(void) {
    born = now();
    const char *f = getenv("PERF_WHOLE_DIR");
    if (!f || strlen(f) > 1000) return;
    strlcpy(folder, f, sizeof folder);
    all = ours(sizeof(T) * THREADS, 0);
    if (!all || pthread_key_create(&key, thread_gone) || !open_file()) return;
    generation = 1;
    memory_start(0);
    on = 1;
    hello(1);
    loader();
    _dyld_register_func_for_add_image(image);
    python_look();
    python_memory();
    memory_on();
    pthread_atfork(before_fork, fork_done, after_fork);
    start_looking();
}

#define SWAP(a, b) __attribute__((used, section("__DATA,__interpose"))) static const struct { const void *n, *o; } s_##a = {(const void *)&a, (const void *)&b};
#define S(name) SWAP(w_##name, name)
S(read) S(__read_nocancel) S(write) S(__write_nocancel) S(pread) S(__pread_nocancel) S(pwrite) S(readv) S(writev) S(recv) S(recvfrom) S(recvmsg)
S(send) S(sendto) S(sendmsg) S(lseek) S(fsync) S(ftruncate) S(flock) S(fstat) S(sendfile) S(connect) S(accept) S(close) S(__close_nocancel) S(dup2)
S(socket) S(open) S(__open_nocancel) S(openat) S(fcntl) S(ioctl) S(stat) S(lstat) S(fstatat) S(access) S(unlink) S(rmdir) S(rename) S(mkdir)
S(mmap) S(munmap) S(madvise) S(mprotect) S(msync) S(sched_yield) S(sigwait) S(getaddrinfo) S(poll) S(select_ext) S(select_1050) S(pselect_ext) S(pselect_ext_nc)
S(pselect_1050) S(pselect_nc) S(kevent)
S(nanosleep) S(usleep) S(sleep) S(mach_wait_until) S(pthread_mutex_lock) S(pthread_mutex_unlock) S(pthread_cond_wait) S(pthread_cond_timedwait)
S(pthread_cond_timedwait_relative_np) S(pthread_cond_signal) S(pthread_cond_broadcast) S(pthread_rwlock_rdlock) S(pthread_rwlock_wrlock)
S(pthread_rwlock_unlock) S(pthread_join) S(sem_wait) S(sem_post) S(dispatch_semaphore_wait) S(dispatch_semaphore_signal) S(dispatch_group_wait)
S(dispatch_group_leave) S(os_unfair_lock_lock) S(os_unfair_lock_unlock) S(__ulock_wait) S(__ulock_wake) S(pthread_create) S(posix_spawn)
S(posix_spawnp) S(fork) S(execve) S(execv) S(wait4) S(waitpid) S(wait) S(malloc) S(calloc) S(realloc) S(posix_memalign) S(free) S(_exit) S(_os_log_impl)
S(memcpy) S(memmove) S(__memcpy_chk) S(__memmove_chk)
