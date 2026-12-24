// Watches what a process does on an NVIDIA GPU, whatever language it is written in. CUDA loads cuda_watch_start.so by itself when
// CUDA_INJECTION64_PATH names it, and that loads this.
// It writes $CUDA_WATCH_OUT.PID as lines of tab-separated fields when the process ends:
//   K start end correlation grid block name      a kernel ran on the GPU
//   C start end correlation kind bytes           a copy or a fill ran on the GPU; kind is CUPTI's
//   D start end correlation thread name          the program was inside this CUDA call
//   P correlation file line function             the Python line a launch or copy came from
//   N correlation module+offset ...              the native addresses it came from, innermost first
//   W start end                               this library was looking up a line: time that isn't the program's
//   I time realtime pid                         CUDA started
//   E time                                      the process ended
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

#include "cuda_python.h"

namespace {
FILE* out;
std::mutex lock;
pid_t owner;
const char* called_by[2][2000];       // the calls' names, read once at the start: CUPTI's delivery thread must not call back into it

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
  std::string line = python_line(true);
  if (line.empty()) {
    native(d->correlationId);
  } else {
    std::lock_guard<std::mutex> hold(lock);
    if (out) fprintf(out, "P\t%u\t%s\n", d->correlationId, line.c_str());
  }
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
  cuptiActivityFlushAll(1);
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
  {
    uint64_t t = 0;
    timespec w;
    cuptiGetTimestamp(&t);
    clock_gettime(CLOCK_REALTIME, &w);
    fprintf(out, "I\t%llu\t%llu\t%d\n", (unsigned long long)t, w.tv_sec * 1000000000ull + w.tv_nsec, getpid());
  }
  cuptiSetThreadIdType(CUPTI_ACTIVITY_THREAD_ID_TYPE_SYSTEM);
  atexit(finish);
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
