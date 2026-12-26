// Where Python keeps its calls: read without running any of its code. Used by watch.c (every wait) and perf/always/light.c (light recording).
// python_look() fills in the offsets, once Python is there. `py` is then its minor version, and 0 while there is none that this can read.
#include <dlfcn.h>
#include <mach/mach.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

static inline uint64_t mix(uint64_t h, uint64_t v) { return (h ^ v) * 0x9E3779B97F4A7C15ull ^ (h >> 29); }
static void *(*py_this)(void);
static uint8_t *py_runtime;
static void *py_code_type;
#define CODE_HEAD 192               // the part of a code object that is read to tell which it is
static int py;                      // 0 none, 9, 11, 12, 13...
static uint64_t po_interps, po_threads, po_next, po_thread;           // the list of Python's threads, for one that doesn't ask them; 0 is not known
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
        po_interps = o[5]; po_threads = o[9]; po_next = o[k[0] - 2]; po_thread = o[k[0] + (minor == 15 ? 4 : 1)];
        if (po_frame > 4096 || po_exec > 256 || po_instr > 256 || po_code > 4096 || po_file > 1024) return;
    } else if (minor == 11) {
        po_frame = 56; po_prev = 48; po_exec = 32; po_instr = 56; po_file = 112; po_name = 128; po_table = 136; po_first = 72; po_code = 184; po_next = 8;
    } else if (minor == 9) {
        po_frame = 24; po_prev = 24; po_exec = 32; po_instr = 104; po_file = 104; po_name = 112; po_table = 120; po_first = 40; po_code = 0; po_next = 8;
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

// Which code this is. Its address isn't enough: when a module has been imported its code is freed, and the next one can lie in the same place and begin at line 1
// too, with its file's name and its tables where the last ones were. So the name's text counts as well, and what the code is made of. Neither changes while it lives.
static uint64_t file_id(uintptr_t file, uint64_t id, int safe) {
    uint64_t n = 0, text[64];
    if (!file || (safe ? !peek(file + po_length, &n, 8) : (n = word(file + po_length), 0))) return id;
    size_t most = n < sizeof text ? n : sizeof text;            // of a long path the end, which is what differs
    text[most / 8 < 64 ? most / 8 : 63] = 0;
    if (safe ? !peek(file + po_ascii + n - most, text, most) : (memcpy(text, (void *)(file + po_ascii + n - most), most), 0)) return id;
    for (size_t i = 0; i < (most + 7) / 8; i++) id = mix(id, text[i]);
    return mix(id, n);
}
static uint64_t made_id(uintptr_t code, uintptr_t head) {       // the part of it that needs no more than the code object, or a copy of its head
    uint64_t id = mix(code, *(int32_t *)(head + po_first));
    for (int at = 16; at < 48; at += 8) id = mix(id, word(head + at));
    return mix(mix(id, word(head + po_name)), word(head + po_table));
}
static uint64_t code_id(uintptr_t code, uintptr_t head, int safe) { return file_id(word(head + po_file), made_id(code, head), safe); }

// A code object's file, name and line table, one after the other in buf. Returns how long they are together, and each one's length in len.
// Through the kernel, because another thread may have just freed the object.
static size_t code_text(uintptr_t code, uint8_t *buf, size_t size, uint64_t len[3]) {
    size_t n = 0;
    const uint64_t at[3] = {po_file, po_name, po_table};
    for (int i = 0; i < 3; i++) {
        uintptr_t part = 0;
        uint64_t l = 0;
        len[i] = 0;
        if (!peek(code + at[i], &part, 8) || !part || !peek(part + (i < 2 ? po_length : po_bytes_size), &l, 8)) continue;
        if (l > size - n) l = i < 2 ? 0 : size - n;
        if (l && !peek(part + (i < 2 ? po_ascii : po_bytes), buf + n, l)) continue;
        len[i] = l;
        n += l;
    }
    return n;
}

// Every thread Python knows: its pthread_t and where Python keeps its calls. `main` is the main thread's pthread_t. For a reader that can't ask the threads themselves.
static void python_threads(uintptr_t main, void (*each)(uintptr_t self, uintptr_t state)) {
    static void *(*interp_head)(void), *(*thread_head)(void *);
    static int (*ready)(void);
    uintptr_t interp = 0, t = 0;
    if (!py) return;
    if (po_interps) {
        if (!peek((uintptr_t)py_runtime + po_interps, &interp, 8) || !interp || !peek(interp + po_threads, &t, 8)) return;
    } else {
        if (!interp_head) {
            ready = (int (*)(void))dlsym(RTLD_DEFAULT, "Py_IsInitialized");
            thread_head = (void *(*)(void *))dlsym(RTLD_DEFAULT, "PyInterpreterState_ThreadHead");
            interp_head = (void *(*)(void))dlsym(RTLD_DEFAULT, "PyInterpreterState_Head");
        }
        if (!ready || !interp_head || !thread_head || !ready() || !(interp = (uintptr_t)interp_head()) || !peek(interp, &t, 8)) return;
        t = (uintptr_t)thread_head((void *)interp);
    }
    for (int i = 0; t && i < 4096; i++) {
        uintptr_t self = 0;
        if (!po_thread) {                       // older ones don't say where a thread's number is: it is where the main thread's is found
            uintptr_t all[50];
            if (peek(t, all, sizeof all)) for (int j = 3; j < 50 && !po_thread; j++) if (all[j] == main) po_thread = j * 8;
        }
        if (po_thread && peek(t + po_thread, &self, 8) && self) each(self, t);
        if (!peek(t + po_next, &t, 8)) break;
    }
}
