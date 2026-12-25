// Every call of one function of the program, timed without a label and without building it again. Part of watch.c.
//
// Two hardware breakpoints do it: one where the function begins, and, while a call is under way, one at the address it returns to. Each stops the thread for a message to the thread below.
// A process may set them in itself, with no admin rights. It costs microseconds a call, so it is for a function called up to some thousand times a second, and it ends itself after MOST_CALLS.
// The first of nested calls of itself is timed, the inner ones are inside it. Floor: what it makes of a function that does nothing, measured at the start.

enum { MOST_CALLS = 50000, CATCH = 256 };
#pragma pack(push, 4)
typedef struct { mach_msg_header_t h; mach_msg_body_t b; mach_msg_port_descriptor_t thread, task; NDR_record_t ndr; exception_type_t kind; mach_msg_type_number_t n; int64_t code[2]; char more[96]; } Caught;
typedef struct { mach_msg_header_t h; NDR_record_t ndr; kern_return_t ret; } Answer;
#pragma pack(pop)
static struct { mach_port_t port; uint64_t tid, t0, sp, back, was; int open; } caught[CATCH];
static mach_port_t catch_port;
static _Atomic uint64_t entry;                  // 0: nothing is timed any more
static uint64_t real_entry, floors[64], given_up;
static _Atomic uint32_t floor_n, calls_n;
static uint32_t each_id;

static void breakpoint(thread_t of, uint64_t at) {
    arm_debug_state64_t d;
    memset(&d, 0, sizeof d);
    if (at) { d.__bvr[0] = at; d.__bcr[0] = 0x1e5; }        // on, for the program's own code, all four bytes of the instruction
    if (of) thread_set_state(of, ARM_DEBUG_STATE64, (thread_state_t)&d, ARM_DEBUG_STATE64_COUNT);
    else task_set_state(mach_task_self(), ARM_DEBUG_STATE64, (thread_state_t)&d, ARM_DEBUG_STATE64_COUNT);      // threads yet to be made
}
static int caught_one(T *t, Caught *r, uint64_t t1) {
    arm_thread_state64_t s;
    mach_msg_type_number_t n = ARM_THREAD_STATE64_COUNT;
    thread_t th = r->thread.name;
    if (r->task.name != mach_task_self() || r->kind != EXC_BREAKPOINT || thread_get_state(th, ARM_THREAD_STATE64, (thread_state_t)&s, &n)) return 0;
    uint64_t pc = arm_thread_state64_get_pc(s), sp = arm_thread_state64_get_sp(s), first = entry;
    int i = 0;
    while (i < CATCH && caught[i].port && caught[i].port != th) i++;
    if (pc == first || pc == real_entry || pc == (uint64_t)nothing) {
        if (i == CATCH || !first || pc != first) { breakpoint(th, first && pc != first ? first : 0); return 1; }
        if (!caught[i].port) {
            thread_identifier_info_data_t id;
            mach_msg_type_number_t c = THREAD_IDENTIFIER_INFO_COUNT;
            if (thread_info(th, THREAD_IDENTIFIER_INFO, (thread_info_t)&id, &c)) { breakpoint(th, 0); return 1; }
            mach_port_mod_refs(mach_task_self(), th, MACH_PORT_RIGHT_SEND, 1);      // so that its number stays its own
            caught[i].tid = id.thread_id;
            caught[i].open = 0;
            caught[i].port = th;
        }
        caught[i].back = arm_thread_state64_get_lr(s) & 0x7fffffffffffull;
        caught[i].sp = sp;
        breakpoint(th, caught[i].back);
        if (!caught[i].open) caught[i].t0 = now();          // the same stop can come twice, before the new breakpoint is in the core
        caught[i].open = 1;
        return 1;
    }
    if (i == CATCH || !caught[i].port || (pc != caught[i].back && pc != caught[i].was)) return 0;        // not ours: the program's own, or a debugger's
    if (caught[i].open && pc == caught[i].back) {
        caught[i].open = 0;
        caught[i].was = pc;
        if (sp < caught[i].sp) given_up++;                  // an inner call of itself came back to the same place
        else if (first == (uint64_t)nothing) { if (floor_n < 64) { floors[floor_n] = t1 - caught[i].t0; floor_n++; } }
        else if (on) {
            Moments *m = moments(t);
            Region g;
            memset(&g, 0, sizeof g);
            g.id = each_id; g.number = PERF_NONE; g.t0 = caught[i].t0; g.flags = F_KEYED;
            if (m) { if (!m->dice) m->dice = mix(now(), t->tid) | 1; region_out(t, m, &g, t1, caught[i].tid); }
            if (++calls_n >= MOST_CALLS) { entry = 0; breakpoint(0, 0); first = 0; }
        }
    }
    breakpoint(th, first);
    return 1;
}
static void *catcher(void *arg) {
    (void)arg;
    pthread_setname_np("perf-calls");
    pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);
    T *t = me();
    if (t) { t->busy = 1; PUT(t, R_THREAD, now(), 5, 0, (uint64_t)pthread_self(), 0); }
    catches = pthread_mach_thread_np(pthread_self());
    for (;;) {
        Caught r;
        memset(&r, 0, sizeof r);
        if (mach_msg(&r.h, MACH_RCV_MSG, 0, sizeof r, catch_port, 0, 0)) continue;
        uint64_t t1 = now();
        int ours_ = t && caught_one(t, &r, t1);
        Answer a = {{MACH_MSGH_BITS(MACH_MSGH_BITS_REMOTE(r.h.msgh_bits), 0), sizeof a, r.h.msgh_remote_port, 0, 0, r.h.msgh_id + 100}, r.ndr, ours_ ? KERN_SUCCESS : KERN_FAILURE};
        mach_msg(&a.h, MACH_SEND_MSG, sizeof a, 0, 0, 0, 0);
        mach_port_deallocate(mach_task_self(), r.thread.name);
        mach_port_deallocate(mach_task_self(), r.task.name);
    }
    return 0;
}
static void *calls_try(void *arg) {
    (void)arg;
    T *t = me();
    if (t) { t->busy = 1; PUT(t, R_THREAD, now(), 5, 0, (uint64_t)pthread_self(), 0); }
    for (int i = 0; i < 40; i++) nothing();
    entry = real_entry;
    breakpoint(0, real_entry);
    thread_act_array_t list;
    mach_msg_type_number_t n;
    thread_t self = pthread_mach_thread_np(pthread_self());
    if (!task_threads(mach_task_self(), &list, &n)) {
        for (mach_msg_type_number_t i = 0; i < n; i++) {
            if (list[i] != self && list[i] != catches) breakpoint(list[i], real_entry);
            mach_port_deallocate(mach_task_self(), list[i]);
        }
        vm_deallocate(mach_task_self(), (vm_address_t)list, n * sizeof *list);
    }
    return 0;
}
static void calls_start(void) {                 // PERF_WHOLE_EACH: how far into the program its first instruction is, in hex
    const char *at = getenv("PERF_WHOLE_EACH"), *name = getenv("PERF_WHOLE_EACH_NAME"), *file = getenv("PERF_WHOLE_EACH_FILE"), *line = getenv("PERF_WHOLE_EACH_LINE"), *program = getenv("PERF_WHOLE_EACH_PROGRAM");
    char mine[1200] = "";
    if (!at || !name || !program || !labelled || proc_pidpath(getpid(), mine, sizeof mine) <= 0 || strcmp(mine, program)) return;        // a program it starts isn't the one that was asked about
    for (uint32_t i = 0; i < _dyld_image_count() && !real_entry; i++)          // the program itself isn't always the first
        if (_dyld_get_image_header(i)->filetype == MH_EXECUTE) real_entry = (uint64_t)_dyld_get_image_header(i) + strtoull(at, 0, 16);
    if (!real_entry) return;
    if (mach_port_allocate(mach_task_self(), MACH_PORT_RIGHT_RECEIVE, &catch_port) || mach_port_insert_right(mach_task_self(), catch_port, catch_port, MACH_MSG_TYPE_MAKE_SEND)) return;
    each_id = label_id(name, file, line ? atoi(line) : 0, 5);
    entry = (uint64_t)nothing;
    if (task_set_exception_ports(mach_task_self(), EXC_MASK_BREAKPOINT, catch_port, EXCEPTION_DEFAULT | MACH_EXCEPTION_CODES, THREAD_STATE_NONE)) return;
    breakpoint(0, entry);
    pthread_t p, q;
    pthread_attr_t a;
    pthread_attr_init(&a);
    pthread_attr_setdetachstate(&a, PTHREAD_CREATE_DETACHED);
    if (!pthread_create(&p, &a, catcher, 0)) {
        while (!catches) usleep(50);
        if (!pthread_create(&q, 0, calls_try, 0)) pthread_join(q, 0);
    }
    pthread_attr_destroy(&a);
}
static void calls_end(T *t) {
    if (!each_id) return;
    uint64_t v[64], mid = 0;
    uint32_t n = floor_n, open = 0;
    memcpy(v, floors, sizeof v);
    for (uint32_t i = 1; i < n; i++) for (uint32_t j = i; j && v[j - 1] > v[j]; j--) { uint64_t x = v[j]; v[j] = v[j - 1]; v[j - 1] = x; }
    if (n) mid = v[n / 2];
    for (int i = 0; i < CATCH && caught[i].port; i++) open += caught[i].open;
    PUT(t, R_EACH, each_id, calls_n, entry == 0, mid, given_up, open);
}
static void calls_fork(void) {                  // the child is another process: its calls aren't timed, and its traps are its own
    if (!catch_port) return;
    task_set_exception_ports(mach_task_self(), EXC_MASK_BREAKPOINT, MACH_PORT_NULL, EXCEPTION_DEFAULT, THREAD_STATE_NONE);
    breakpoint(0, 0);
    catch_port = 0;
    each_id = 0;
    entry = 0;
}
