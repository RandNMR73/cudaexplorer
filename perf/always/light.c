// Light recording: loaded into the person's program by perf/always/recorder.py. It looks now and then at every thread. One that is running stands for the time since the look before; one that
// sleeps stands for nothing, whatever it did a moment ago: its work would be charged to its sleep. windows.py scales the sums to the kernel's count. It keeps the sums in a small file that is replaced every minute. It wraps no function of the program and asks for no rights. recorder.py reads the files.
//
// Rules: never call malloc or take a lock while a thread is stopped, read other threads' memory only through the kernel, and use less of a core than BUDGET says.
#include <errno.h>
#include <fcntl.h>
#include <libproc.h>
#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <mach/mach_time.h>
#include <os/lock.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdio.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>
#include "../whole/python.h"

#define FILE_SIZE (4u << 20)
#define DEEP 48                     // as records.py's NATIVE and PYTHON
#define SLOTS 16384
#define KNOWN 4096
#define IMAGES 8192
#define PAGE 16384ull
#define ADDRESS 0x7fffffffffull
#define MS 24000ull                 // ticks; recorder.py refuses other Macs
#define FRESH 100000                // ns: a thread that has had its core for less than this has only just woken
#define BUDGET 0.004                // of the time the program itself computes, or of the time that goes by when that is less: look less often above it

typedef struct { uint64_t user, system, instructions, cycles, p_instructions, p_cycles, p_time, ready, wakeups, energy; } Counts;
typedef struct {
    uint64_t magic, pid, parent, how, number, tick_num, tick_den;
    uint64_t began, from, to;                       // unix ns: the process as we first saw it, and this window
    Counts first, last, ours_first, ours_last;      // the process, and in it our own thread
    uint64_t looks, samples, lost, stopped, interval, work, ended, threads;
    _Atomic uint64_t used;                          // bytes of the log after this page
    char program[1024];
    uint64_t before[2];                             // ticks the process had used when we were loaded, in its first window: user, system
    uint64_t switches[2];                           // context switches of the process at the two ends of the window
    uint64_t planned;                               // ns: the gaps the looks stand for, all together. The real ones are longer, since macOS wakes us late.
} Head;
enum { E_IMAGE = 1, E_CODE, E_STACK };

static char folder[1024];
static Head *head_;
static uint8_t *base;
static volatile uint64_t *control;                  // [0] stop, [1] when the recorder last looked, unix seconds
static uint64_t window_ns = 60000000000ull, began, number, ours_tid;
static int how = 1;
static volatile int on;
static char live[1200];
static _Atomic uint64_t work;

static struct { uint64_t hash; uint32_t at; } slots[SLOTS];
static struct { uintptr_t code; uint64_t id; } codes[4096];
static struct { uintptr_t file; uint64_t id; } files[8];     // names that this look has read already: most calls of a thread are in few files
static struct { uint64_t base; const char *path; uint32_t seen; } images[IMAGES];
static uint32_t image_count;
static os_unfair_lock image_lock = OS_UNFAIR_LOCK_INIT, file_lock = OS_UNFAIR_LOCK_INIT;
static struct { mach_port_t port; uint64_t tid; uintptr_t self, python; } known[KNOWN];
static int count;
static mach_port_t looker;
static int64_t handle_to_self;
static uintptr_t main_self;

// The program can say how much work it did, so that cost can be given for each piece of it: perf_light_count(1) after each request or item.
__attribute__((visibility("default"))) void perf_light_count(uint64_t n) { atomic_fetch_add_explicit(&work, n, memory_order_relaxed); }

static uint64_t unix_ns(void) { return clock_gettime_nsec_np(CLOCK_REALTIME); }

static void counts(Counts *c) {
    struct rusage_info_v6 r;
    if (proc_pid_rusage(getpid(), RUSAGE_INFO_V6, (rusage_info_t *)&r)) return;
    *c = (Counts){r.ri_user_time, r.ri_system_time, r.ri_instructions, r.ri_cycles, r.ri_pinstructions, r.ri_pcycles, r.ri_user_ptime + r.ri_system_ptime, r.ri_runnable_time,
                  r.ri_interrupt_wkups, r.ri_energy_nj};
}
// Our own thread's part. PROC_PIDTHREADCOUNTS isn't in the public headers (xnu's proc_info_private.h); where it is missing only the time is known.
static void counts_ours(Counts *c) {
    struct { uint16_t n, a; uint32_t b; struct { uint64_t instructions, cycles, user, system, nj; } of[2]; } x;
    memset(&x, 0, sizeof x);
    if (ours_tid && proc_pidinfo(getpid(), 34, ours_tid, &x, sizeof x) == (int)sizeof x && x.n == 2) {
        c->instructions = x.of[0].instructions + x.of[1].instructions;
        c->cycles = x.of[0].cycles + x.of[1].cycles;
        c->p_instructions = x.of[0].instructions;
        c->p_cycles = x.of[0].cycles;
    }
    c->user = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID);       // ns, unlike the kernel's own counts
}

// --- the file ---

static int open_window(void) {
    snprintf(live, sizeof live, "%s/%d-%llx-%llu.live", folder, getpid(), began, number);
    int f = open(live, O_RDWR | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (f < 0) return 0;
    uint8_t *p = ftruncate(f, FILE_SIZE) ? MAP_FAILED : mmap(0, FILE_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED, f, 0);
    close(f);
    if (p == MAP_FAILED) { unlink(live); return 0; }
    Head *h = (Head *)p;
    mach_timebase_info_data_t tb;
    mach_timebase_info(&tb);
    h->pid = getpid(); h->parent = getppid(); h->how = how; h->number = number; h->tick_num = tb.numer; h->tick_den = tb.denom;
    h->began = began;
    h->from = head_ ? head_->to : began;
    if (head_) { h->first = head_->last; h->ours_first = head_->ours_last; h->switches[0] = h->switches[1] = head_->switches[1]; }
    else { Counts c = {0}; counts(&c); h->before[0] = c.user; h->before[1] = c.system; }
    h->last = h->first; h->ours_last = h->ours_first; h->to = h->from;
    proc_pidpath(getpid(), h->program, sizeof h->program);
    if (base) munmap(base, FILE_SIZE);
    memset(slots, 0, sizeof slots);
    memset(codes, 0, sizeof codes);
    for (uint32_t i = 0; i < image_count; i++) images[i].seen = 0;
    base = p;
    head_ = h;
    number++;
    __sync_synchronize();
    h->magic = 0x32544847494cull;                  // "LIGHT2", last: a reader never takes half a header
    return 1;
}
static void close_window(void) {
    char done[1200];
    strlcpy(done, live, sizeof done);
    strlcpy(done + strlen(done) - 4, "win", 4);
    head_->ended = 1;
    rename(live, done);
}
static uint64_t switches(void) {
    task_events_info_data_t e;
    mach_msg_type_number_t n = TASK_EVENTS_INFO_COUNT;
    return task_info(mach_task_self(), TASK_EVENTS_INFO, (task_info_t)&e, &n) ? 0 : (uint32_t)e.csw;
}
static void stamp(void) {
    head_->switches[1] = switches();
    counts(&head_->last);
    counts_ours(&head_->ours_last);
    head_->work = atomic_load(&work);
    head_->to = unix_ns();
}
static uint64_t *entry(int type, size_t words) {
    uint64_t at = head_->used, n = (words + 1) * 8;
    if (PAGE + at + n > FILE_SIZE) return 0;
    uint64_t *e = (uint64_t *)(base + PAGE + at);
    e[0] = type | (uint64_t)words << 32;
    return e + 1;
}
static inline void written(size_t words) { atomic_store(&head_->used, head_->used + (words + 1) * 8); }

// --- what a thread is in ---

// Two pages of another thread's memory, so that a walk through frames that lie together asks the kernel once.
static struct { uintptr_t at; uint8_t of[PAGE]; } near[2];
static int turn;
static int fetch(uintptr_t a, void *to, size_t n) {
    uintptr_t p = a & ~(PAGE - 1);
    if (a < PAGE || (a + n - 1) / PAGE != a / PAGE) return peek(a, to, n);
    int i = near[0].at == p ? 0 : near[1].at == p ? 1 : -1;
    if (i < 0) {
        i = turn ^= 1;
        near[i].at = 0;
        if (!peek(p, near[i].of, PAGE)) return 0;
        near[i].at = p;
    }
    memcpy(to, near[i].of + (a - p), n);
    return 1;
}

static void image_out(uint64_t pc) {
    os_unfair_lock_lock(&image_lock);
    uint32_t lo = 0, hi = image_count;
    while (lo < hi) { uint32_t m = (lo + hi) / 2; if (images[m].base <= pc) lo = m + 1; else hi = m; }
    if (lo && !images[lo - 1].seen) {
        size_t l = strlen(images[lo - 1].path), w = 2 + (l + 7) / 8;
        uint64_t *e = entry(E_IMAGE, w);
        if (e) { e[0] = images[lo - 1].base; e[1] = l; memcpy(e + 2, images[lo - 1].path, l); written(w); images[lo - 1].seen = 1; }
    }
    os_unfair_lock_unlock(&image_lock);
}
// The number of a Python code object, written with its name the first time. 0 when it isn't one.
static uint64_t code_out(uintptr_t code) {
    int k = (code >> 5) * 2654435761u >> 20 & 4095;
    _Alignas(8) uint8_t copy[CODE_HEAD];
    uintptr_t head = (uintptr_t)copy;
    if (!peek(code, copy, sizeof copy) || word(head + 8) != (uintptr_t)py_code_type) return 0;
    uintptr_t file = word(head + po_file);
    int f = (file >> 4 ^ file >> 9) & 7;
    if (files[f].file != file || !file) { files[f].file = file; files[f].id = file_id(file, 0, 1); }
    uint64_t id = mix(made_id(code, head), files[f].id);
    if (codes[k].code == code && codes[k].id == id) return id;
    static uint8_t buf[16384];
    int32_t first = *(int32_t *)(head + po_first);
    uint64_t len[3];
    size_t l = code_text(code, buf, sizeof buf, len), w = 6 + (l + 7) / 8;
    uint64_t *e = entry(E_CODE, w);
    if (!e) return 0;
    e[0] = id; e[1] = (uint64_t)(int64_t)first; e[2] = len[0]; e[3] = len[1]; e[4] = len[2]; e[5] = py;
    memcpy(e + 6, buf, l);
    written(w);
    codes[k].code = code; codes[k].id = id;
    return id;
}
static void add(const uint64_t *w, int native, int python, uint64_t user, uint64_t system, uint64_t fresh) {
    uint64_t h = 1469598103934665603ull;
    int n = native + python * 2;
    for (int i = 0; i < n; i++) h = mix(h, w[i]);
    h |= 1;
    for (uint32_t i = 0, k = h >> 20; i < 32; i++, k++) {
        k &= SLOTS - 1;
        if (slots[k].hash == h) {
            uint64_t *e = (uint64_t *)(base + slots[k].at);
            e[1] += user; e[2] += system; e[3]++; e[5] += fresh;
            return;
        }
        if (slots[k].hash) continue;
        for (int j = 0; j < native; j++) image_out(w[j]);
        uint64_t *e = entry(E_STACK, 6 + n);
        if (!e) break;
        e[0] = h; e[1] = user; e[2] = system; e[3] = 1; e[4] = native | (uint64_t)python << 32; e[5] = fresh;
        memcpy(e + 6, w, n * 8);
        slots[k].hash = h;
        slots[k].at = (uint8_t *)e - base;
        written(6 + n);
        return;
    }
    head_->lost += user + system;
}

static struct { uint64_t user, system; } was[KNOWN];
// since: ns that a look stands for. The gap must not depend on what the program does, or the beginning of each burst of work would be seen too seldom.
static int look_at(int k, uint64_t since) {
    thread_extended_info_data_t x;
    mach_msg_type_number_t n = THREAD_EXTENDED_INFO_COUNT;
    if (thread_info(known[k].port, THREAD_EXTENDED_INFO, (thread_info_t)&x, &n)) {
        mach_port_deallocate(mach_task_self(), known[k].port);
        count--;
        known[k] = known[count];
        was[k] = was[count];
        return 0;
    }
    if (x.pth_run_state != TH_STATE_RUNNING || !since) {
        was[k].user = x.pth_user_time;
        was[k].system = x.pth_system_time;
        return 0;
    }
    static uint64_t w[DEEP * 3], raw[DEEP * 2];
    int native = 0, frames = 0, python = 0;
    near[0].at = near[1].at = 0;
    uint64_t t0 = mach_absolute_time();
    uint64_t lately = FRESH;
    if (thread_suspend(known[k].port)) return 0;
    arm_thread_state64_t s;
    n = ARM_THREAD_STATE64_COUNT;
    if (!thread_get_state(known[k].port, ARM_THREAD_STATE64, (thread_state_t)&s, &n)) {
        w[native++] = arm_thread_state64_get_pc(s) & ADDRESS;
        uintptr_t f = arm_thread_state64_get_fp(s), lr = arm_thread_state64_get_lr(s) & ADDRESS, two[2];
        // lr is the caller only in a function that hasn't saved it. When it has, the walk gives the same address, or lr is left over from a call that ended.
        int first = 1;
        while (f && !(f & 7) && native < DEEP) {
            if (!fetch(f, two, 16) || !(two[1] & ADDRESS)) break;
            uint64_t pc = (two[1] & ADDRESS) - 4;
            if (first && lr && lr - 4 != pc && lr > PAGE) raw[0] = lr - 4; else if (first) raw[0] = 0;
            first = 0;
            w[native++] = pc;
            if (two[0] <= f) break;
            f = two[0];
        }
        if (first) raw[0] = lr > PAGE ? lr - 4 : 0;
        uint64_t link = raw[0];
        if (known[k].python && py) {
            uintptr_t at = 0;
            if (fetch(known[k].python + po_frame, &at, 8) && (py != 11 || !at || fetch(at + 8, &at, 8)))
                for (int i = 0; at && i < DEEP && frames < DEEP; i++) {
                    uint8_t copy[128];
                    if (!fetch(at, copy, sizeof copy)) break;
                    uintptr_t code = word((uintptr_t)copy + po_exec) & ~3ull;
                    if (code) {
                        raw[frames * 2] = code;
                        raw[frames * 2 + 1] = py == 9 ? *(uint32_t *)(copy + po_instr) : word((uintptr_t)copy + po_instr) - (code + po_code);
                        frames++;
                    }
                    at = word((uintptr_t)copy + po_prev);
                }
        }
        // the kernel brings a running thread's times up to date when it is switched or stopped: what this reading adds to the one above is how long it has had its core.
        // An interrupt on its core does the same, so some that ran for long look new. That is as likely in one function as in another.
        lately = x.pth_user_time + x.pth_system_time;
        n = THREAD_EXTENDED_INFO_COUNT;
        thread_info(known[k].port, THREAD_EXTENDED_INFO, (thread_info_t)&x, &n);
        lately = x.pth_user_time + x.pth_system_time - lately;
        thread_resume(known[k].port);
        head_->stopped += mach_absolute_time() - t0;
        // To macOS a thread that waits for a free core runs too. Stopping it adds nothing to its times, as they were brought up to date when it lost its core. It counts for nothing:
        // else what a program does while the Mac is crowded would get more than the time it used.
        if (!lately) return 1;
        // a leaf function's caller is only in lr: without it the function would seem to be called by its caller's caller
        if (link && native < DEEP) {
            Dl_info a, b;
            if (dladdr((void *)w[0], &a) && dladdr((void *)link, &b) && a.dli_saddr != b.dli_saddr && (native < 2 || !dladdr((void *)w[1], &a) || a.dli_saddr != b.dli_saddr)) {
                // a function that saved lr has a frame of its own: fp then points into it, and lr is what its last call left behind, which lies inside the function itself
                memmove(w + 2, w + 1, (native - 1) * 8);
                w[1] = link;
                native++;
            }
        }
    } else thread_resume(known[k].port);
    memset(files, 0, sizeof files);
    for (int i = 0; i < frames; i++) {
        uint64_t id = code_out(raw[i * 2]);
        if (!id) continue;
        w[native + python * 2] = id;
        w[native + python * 2 + 1] = raw[i * 2 + 1];
        python++;
    }
    uint64_t user = x.pth_user_time - was[k].user, system = x.pth_system_time - was[k].system;
    system = system ? (uint64_t)((double)since * system / (user + system)) : 0;
    if (native) add(w, native, python, since - system, system, lately < FRESH ? since : 0);
    was[k].user = x.pth_user_time;
    was[k].system = x.pth_system_time;
    head_->samples++;
    return 1;
}

// --- which threads there are ---

static void python_is(uintptr_t self, uintptr_t state) { for (int k = 0; k < count; k++) if (known[k].self == self) known[k].python = state; }
static void refresh(void) {
    thread_act_array_t list;
    mach_msg_type_number_t n;
    if (task_threads(mach_task_self(), &list, &n)) return;
    if (n - 1 > head_->threads) head_->threads = n - 1;
    int had = count;
    for (mach_msg_type_number_t i = 0; i < n; i++) {
        int have = list[i] == looker;
        if (!have && i < (mach_msg_type_number_t)had && known[i].port == list[i]) have = 1;     // the same place as last time, mostly
        for (int k = 0; k < count && !have; k++) have = known[k].port == list[i];
        thread_identifier_info_data_t id;
        mach_msg_type_number_t c = THREAD_IDENTIFIER_INFO_COUNT;
        if (have || count >= KNOWN || thread_info(list[i], THREAD_IDENTIFIER_INFO, (thread_info_t)&id, &c)) { mach_port_deallocate(mach_task_self(), list[i]); continue; }
        known[count].port = list[i];
        known[count].tid = id.thread_id;
        known[count].self = id.thread_handle ? id.thread_handle + handle_to_self : 0;
        known[count].python = 0;
        was[count].user = was[count].system = 0;
        count++;
    }
    vm_deallocate(mach_task_self(), (vm_address_t)list, n * sizeof *list);
    if (py) python_threads(main_self, python_is);
}

static uint64_t loaded;                         // when the program was about to begin
static void *look(void *arg) {
    (void)arg;
    pthread_setname_np("perf-light");
    pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);       // a thread that is stopped waits for us, so don't be put aside in the middle
    looker = pthread_mach_thread_np(pthread_self());
    pthread_threadid_np(0, &ours_tid);
    thread_identifier_info_data_t id;
    mach_msg_type_number_t c = THREAD_IDENTIFIER_INFO_COUNT;
    if (thread_info(looker, THREAD_IDENTIFIER_INFO, (thread_info_t)&id, &c)) return 0;
    handle_to_self = (int64_t)(uintptr_t)pthread_self() - (int64_t)id.thread_handle;
    count = 0;
    uint64_t slot = 0, was_gap = 0, least = 20 * MS, gap = least, random = 0, stamped = 0, before = 0, checked = mach_absolute_time(), spent = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID);
    arc4random_buf(&random, sizeof random);
    random |= 1;
    const char *e = getenv("PERF_LIGHT_MS");
    if (e && atoi(e) > 0) least = gap = atoi(e) * MS;
    for (uint32_t i = 0; on; i++) {
        os_unfair_lock_lock(&file_lock);
        if (!on) { os_unfair_lock_unlock(&file_lock); break; }
        if (i % 8 == 0) refresh();
        // the first look stands for the time it took this thread to start, or what the program does first would get too little
        uint64_t begun = mach_absolute_time() - loaded, stretch = i ? gap : begun < 5 * least ? begun : 5 * least, since = stretch * 125 / 3;
        for (int k = count - 1; k >= 0; k--) look_at(k, since);
        head_->looks++;
        head_->planned += since;
        head_->interval = gap;
        uint64_t t = mach_absolute_time();
        if (t - stamped > 100 * MS) { stamp(); stamped = t; }
        uint64_t wall = unix_ns();
        int stop = control && control[0];
        if (stop || wall - head_->from >= window_ns || head_->used > FILE_SIZE / 4 * 3) {
            stamp();
            close_window();
            // nobody has read these files for ten windows: the recorder is gone, so stop as well
            if (stop || (control && wall / 1000000000ull > control[1] + 10 * (window_ns / 1000000000ull) + 60) || !open_window()) { on = 0; base = 0; os_unfair_lock_unlock(&file_lock); break; }
        }
        os_unfair_lock_unlock(&file_lock);
        if (t - checked > 1000 * MS) {
            uint64_t s = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID);
            uint64_t own = (head_->last.user + head_->last.system) * 125 / 3;
            double wide = (t - checked) * 125 / 3, busy = own - before;
            double part = (double)(s - spent) / (busy > wide / 10 && busy < wide ? busy : wide);
            before = own;
            if (part > BUDGET && gap < 1000 * MS) gap = gap * 3 / 2;
            else if (part < BUDGET / 2 && gap > least) gap = gap * 3 / 4 > least ? gap * 3 / 4 : least;
            spent = s;
            checked = t;
        }
        random ^= random << 13; random ^= random >> 7; random ^= random << 17;
        // One look in each stretch of a gap's length, at any moment of it. Even gaps keep step with a program that has about the same rhythm, and then see the same part of its work for seconds on end.
        // Gaps of any length don't, but by chance they see much more of one part than of another: in a run of 0.1 s three times as much chance as this.
        slot += slot ? was_gap : t;
        if (t > slot + gap) slot = t;               // woken so late that whole stretches went by
        was_gap = gap;
        mach_wait_until(slot + (uint64_t)((random >> 12) / 4503599627370496.0 * gap));
    }
    return 0;
}

// --- start and end ---

static void image(const struct mach_header *h, intptr_t slide) {
    (void)slide;
    Dl_info d;
    if (!dladdr(h, &d) || !d.dli_fname) return;
    if (!py && strstr(d.dli_fname, "ython")) python_look();
    os_unfair_lock_lock(&image_lock);
    if (image_count < IMAGES) {
        uint32_t i = image_count;
        const char *path = strstr(d.dli_fname, "perf-light") ? "" : strdup(d.dli_fname);
        while (i && images[i - 1].base > (uint64_t)h) { images[i] = images[i - 1]; i--; }
        images[i].base = (uint64_t)h; images[i].path = path ? path : ""; images[i].seen = 0;
        image_count++;
    }
    os_unfair_lock_unlock(&image_lock);
}
static void start_looking(void) {
    sigset_t most, had;
    sigfillset(&most);
    pthread_sigmask(SIG_SETMASK, &most, &had);
    pthread_t p;
    pthread_attr_t a;
    pthread_attr_init(&a);
    pthread_attr_setdetachstate(&a, PTHREAD_CREATE_DETACHED);
    loaded = mach_absolute_time();
    if (pthread_create(&p, &a, look, 0)) on = 0;
    pthread_attr_destroy(&a);
    pthread_sigmask(SIG_SETMASK, &had, 0);
}
static void before_fork(void) { os_unfair_lock_lock(&file_lock); os_unfair_lock_lock(&image_lock); }
static void after_fork_parent(void) { os_unfair_lock_unlock(&image_lock); os_unfair_lock_unlock(&file_lock); }
static void after_fork(void) {
    image_lock = file_lock = OS_UNFAIR_LOCK_INIT;
    if (!on) return;
    main_self = (uintptr_t)pthread_self();
    began = unix_ns();
    number = 0;
    how = 2;
    if (base) munmap(base, FILE_SIZE);              // the parent's file: leave it alone
    base = 0;
    head_ = 0;
    ours_tid = 0;
    atomic_store(&work, 0);
    if (!open_window()) { on = 0; return; }
    start_looking();
}
__attribute__((destructor)) static void last(void) {
    if (!on) return;
    os_unfair_lock_lock(&file_lock);
    if (on && head_) { counts(&head_->last); head_->work = atomic_load(&work); head_->to = unix_ns(); }
    on = 0;
    os_unfair_lock_unlock(&file_lock);
}
__attribute__((constructor)) static void first(void) {
    const char *f = getenv("PERF_LIGHT_DIR"), *w = getenv("PERF_LIGHT_WINDOW");
    if (!f || strlen(f) > 1000) return;
    int had = errno;
    main_self = (uintptr_t)pthread_self();
    strlcpy(folder, f, sizeof folder);
    if (w && atof(w) > 0) window_ns = (uint64_t)(atof(w) * 1e9);
    began = unix_ns();
    char path[1100];
    snprintf(path, sizeof path, "%s/control", folder);
    int c = open(path, O_RDONLY | O_CLOEXEC);
    if (c >= 0) {
        void *p = mmap(0, PAGE, PROT_READ, MAP_SHARED, c, 0);
        if (p != MAP_FAILED) control = p;
        close(c);
    }
    if (control && !control[0] && open_window()) {
        on = 1;
        _dyld_register_func_for_add_image(image);
        python_look();
        pthread_atfork(before_fork, after_fork_parent, after_fork);
        start_looking();
    }
    errno = had;
}
