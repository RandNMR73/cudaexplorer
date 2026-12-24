// Watches what a process does on an NVIDIA GPU, whatever language it is written in. CUDA loads cuda_watch_start.so by itself when
// CUDA_INJECTION64_PATH names it, and that loads this.
// It writes $CUDA_WATCH_OUT.PID as lines of tab-separated fields when the process ends:
//   K start end correlation grid block name      a kernel ran on the GPU
//   C start end correlation kind bytes           a copy or a fill ran on the GPU; kind is CUPTI's
//   D start end correlation thread name          the program was inside this CUDA call
//   P correlation file line function             the Python line a launch or copy came from
//   N correlation module+offset ...              the native addresses it came from, innermost first
//   W start end                               this library was looking up a line: time that isn't the program's
//   I time / E time                              CUDA started / the process ended
// Times are nanoseconds on CUPTI's clock.
#include <cupti.h>
#include <cxxabi.h>
#include <dlfcn.h>
#include <execinfo.h>
#include <unistd.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>

namespace {
FILE* out;
std::mutex lock;
bool recording;
pid_t owner;
const char* called_by[2][2000];       // the calls' names, read once at the start: CUPTI's delivery thread must not call back into it

template <class F> F find(const char* name) { return reinterpret_cast<F>(dlsym(RTLD_DEFAULT, name)); }

struct Python {      // the interpreter's stable functions, when this process has one
  int (*on)();
  int (*ensure)();
  void (*release)(int);
  void* (*mine)();
  void* (*interp)();
  void* (*head)(void*);
  void* (*next)(void*);
  void* (*frame)(void*);
  void* (*back)(void*);
  void* (*code)(void*);
  int (*line)(void*);
  void* (*attr)(void*, const char*);
  const char* (*text)(void*);
  void (*drop)(void*);
  void (*clear)();
  bool ok = false;
  Python() {
    on = find<int (*)()>("Py_IsInitialized");
    if (!on) return;
    ensure = find<int (*)()>("PyGILState_Ensure");
    release = find<void (*)(int)>("PyGILState_Release");
    mine = find<void* (*)()>("PyThreadState_Get");
    interp = find<void* (*)()>("PyInterpreterState_Main");
    head = find<void* (*)(void*)>("PyInterpreterState_ThreadHead");
    next = find<void* (*)(void*)>("PyThreadState_Next");
    frame = find<void* (*)(void*)>("PyThreadState_GetFrame");
    back = find<void* (*)(void*)>("PyFrame_GetBack");
    code = find<void* (*)(void*)>("PyFrame_GetCode");
    line = find<int (*)(void*)>("PyFrame_GetLineNumber");
    attr = find<void* (*)(void*, const char*)>("PyObject_GetAttrString");
    text = find<const char* (*)(void*)>("PyUnicode_AsUTF8");
    drop = find<void (*)(void*)>("Py_DecRef");
    clear = find<void (*)()>("PyErr_Clear");
    ok = ensure && release && mine && interp && head && next && frame && back && code && line && attr && text && drop && clear;
  }
};

// The innermost frame of the person's own code: not the standard library's and not an installed package's.
bool python(uint32_t id) {
  static Python py;
  if (!py.ok || !py.on()) return false;
  int state = py.ensure();
  void* f = py.frame(py.mine());
  if (!f) {      // a framework's own thread: use what the main thread, the oldest one, is doing
    void* t = py.head(py.interp());
    for (void* n = t; n; n = py.next(n)) t = n;
    f = t ? py.frame(t) : nullptr;
  }
  bool done = false;
  while (f) {
    void* c = py.code(f);
    void *file = py.attr(c, "co_filename"), *name = py.attr(c, "co_name");
    const char *a = file ? py.text(file) : nullptr, *b = name ? py.text(name) : nullptr;
    if (a && b && !strstr(a, "site-packages") && !strstr(a, "/lib/python") && a[0] != '<') {
      std::lock_guard<std::mutex> hold(lock);
      if (out) fprintf(out, "P\t%u\t%s\t%d\t%s\n", id, a, py.line(f), b);
      done = true;
    }
    if (file) py.drop(file);
    if (name) py.drop(name);
    py.drop(c);
    void* up = done ? nullptr : py.back(f);
    py.drop(f);
    f = up;
  }
  py.clear();
  py.release(state);
  return done;
}

void native(uint32_t id) {
  void* at[48];
  int n = backtrace(at, 48);
  std::string row;
  for (int i = 1; i < n; i++) {
    Dl_info d;
    if (!dladdr(at[i], &d) || !d.dli_fname || strstr(d.dli_fname, "libcuda") || strstr(d.dli_fname, "libcupti") || strstr(d.dli_fname, "cuda_watch")) continue;
    char s[64];
    snprintf(s, sizeof s, "+%lx", (unsigned long)((char*)at[i] - (char*)d.dli_fbase) - 1);      // the call, not the row after it
    row += std::string("\t") + d.dli_fname + s;
  }
  std::lock_guard<std::mutex> hold(lock);
  if (out && !row.empty()) fprintf(out, "N\t%u%s\n", id, row.c_str());
}

void CUPTIAPI called(void*, CUpti_CallbackDomain, CUpti_CallbackId, const void* data) {
  auto* d = static_cast<const CUpti_CallbackData*>(data);
  if (d->callbackSite != CUPTI_API_ENTER || !d->functionName) return;
  if (!strstr(d->functionName, "Launch") && !strstr(d->functionName, "Memcpy") && !strstr(d->functionName, "Memset")) return;
  static thread_local bool inside = false;
  if (inside) return;
  inside = true;
  uint64_t from = 0, to = 0;
  cuptiGetTimestamp(&from);
  if (!python(d->correlationId)) native(d->correlationId);
  cuptiGetTimestamp(&to);
  {
    std::lock_guard<std::mutex> hold(lock);
    if (out) fprintf(out, "W\t%llu\t%llu\n", (unsigned long long)from, (unsigned long long)to);
  }
  inside = false;
}

void CUPTIAPI room(uint8_t** buffer, size_t* size, size_t* most) {
  *size = 4 << 20;
  *buffer = static_cast<uint8_t*>(aligned_alloc(8, *size));
  *most = 0;
}

void CUPTIAPI filled(CUcontext, uint32_t, uint8_t* buffer, size_t, size_t used) {
  // CUPTI is never called with our lock held: another thread can be inside CUPTI, holding its lock and waiting for ours
  char* text = nullptr;
  size_t length = 0;
  FILE* rows = open_memstream(&text, &length);
  CUpti_Activity* r = nullptr;
  while (rows && cuptiActivityGetNextRecord(buffer, used, &r) == CUPTI_SUCCESS) {
    if (r->kind == CUPTI_ACTIVITY_KIND_CONCURRENT_KERNEL) {
      auto* k = reinterpret_cast<KERNEL_RECORD*>(r);
      int bad = 1;
      char* plain = abi::__cxa_demangle(k->name, nullptr, nullptr, &bad);
      fprintf(rows, "K\t%llu\t%llu\t%u\t%dx%dx%d\t%dx%dx%d\t%s\n", (unsigned long long)k->start, (unsigned long long)k->end, k->correlationId,
              k->gridX, k->gridY, k->gridZ, k->blockX, k->blockY, k->blockZ, bad ? k->name : plain);
      free(plain);
    } else if (r->kind == CUPTI_ACTIVITY_KIND_MEMCPY) {
      auto* c = reinterpret_cast<COPY_RECORD*>(r);
      fprintf(rows, "C\t%llu\t%llu\t%u\t%d\t%llu\n", (unsigned long long)c->start, (unsigned long long)c->end, c->correlationId, c->copyKind, (unsigned long long)c->bytes);
    } else if (r->kind == CUPTI_ACTIVITY_KIND_MEMSET) {
      auto* c = reinterpret_cast<FILL_RECORD*>(r);
      fprintf(rows, "C\t%llu\t%llu\t%u\tfill\t%llu\n", (unsigned long long)c->start, (unsigned long long)c->end, c->correlationId, (unsigned long long)c->bytes);
    } else if (r->kind == CUPTI_ACTIVITY_KIND_DRIVER || r->kind == CUPTI_ACTIVITY_KIND_RUNTIME) {
      auto* a = reinterpret_cast<CUpti_ActivityAPI*>(r);
      const char* name = a->cbid < 2000 ? called_by[r->kind == CUPTI_ACTIVITY_KIND_RUNTIME][a->cbid] : nullptr;
      fprintf(rows, "D\t%llu\t%llu\t%u\t%u\t%s\n", (unsigned long long)a->start, (unsigned long long)a->end, a->correlationId, a->threadId, name ? name : "?");
    }
  }
  free(buffer);
  if (rows) fclose(rows);
  std::lock_guard<std::mutex> hold(lock);
  if (out && text) fwrite(text, 1, length, out);
  free(text);
}

void stamp(char what) {
  uint64_t t = 0;
  cuptiGetTimestamp(&t);
  std::lock_guard<std::mutex> hold(lock);
  if (out) fprintf(out, "%c\t%llu\n", what, (unsigned long long)t);
}

void finish() {
  if (getpid() != owner) return;      // a forked helper of the program: CUPTI doesn't work in it
  stamp('E');
  if (recording) cuptiActivityFlushAll(1);
  std::lock_guard<std::mutex> hold(lock);
  if (out) fclose(out);
  out = nullptr;
}
}  // namespace

extern "C" int cuda_watch_begin() {
  static bool once = false;
  if (once) return 1;
  once = true;
  const char* to = getenv("CUDA_WATCH_OUT");
  if (!to) return 1;
  out = fopen((std::string(to) + "." + std::to_string(getpid())).c_str(), "w");
  if (!out) return 1;
  owner = getpid();
  stamp('I');
  atexit(finish);
  if (getenv("CUDA_WATCH_LIGHT")) return 1;      // only the two times, for a run that is not slowed down
  recording = true;
  for (int i = 0; i < 2000; i++) {
    cuptiGetCallbackName(CUPTI_CB_DOMAIN_DRIVER_API, i, &called_by[0][i]);
    cuptiGetCallbackName(CUPTI_CB_DOMAIN_RUNTIME_API, i, &called_by[1][i]);
  }
  cuptiActivityRegisterCallbacks(room, filled);
  for (auto kind : {CUPTI_ACTIVITY_KIND_CONCURRENT_KERNEL, CUPTI_ACTIVITY_KIND_MEMCPY, CUPTI_ACTIVITY_KIND_MEMSET, CUPTI_ACTIVITY_KIND_DRIVER,
                    CUPTI_ACTIVITY_KIND_RUNTIME})     // a call the runtime makes for itself isn't listed as the driver's
    if (cuptiActivityEnable(kind) != CUPTI_SUCCESS) fprintf(out, "X\tactivity %d was refused\n", (int)kind);
  // The first flush can compile code of CUPTI's own. Left to the program's exit, when the driver's compiler has already shut down, it waits for ever.
  cuptiActivityFlushPeriod(100);
  CUpti_SubscriberHandle who;
  if (cuptiSubscribe(&who, called, nullptr) != CUPTI_SUCCESS || cuptiEnableDomain(1, who, CUPTI_CB_DOMAIN_DRIVER_API) != CUPTI_SUCCESS)
    fprintf(out, "X\tanother profiler holds CUPTI, so launches have no source line\n");
  return 1;
}
