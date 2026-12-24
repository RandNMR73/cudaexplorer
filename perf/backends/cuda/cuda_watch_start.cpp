// What CUDA loads first (CUDA_INJECTION64_PATH). It starts cuda_watch.so, unless a process above this one is being watched already: the helpers a program
// starts, such as torch.compile's compilers, inherit the setting, and CUPTI in them can keep them from ending.
#include <dlfcn.h>
#include <unistd.h>

#include <cstdio>
#include <cstdlib>
#include <string>

extern "C" int InitializeInjection() {
  const char* to = getenv("CUDA_WATCH_OUT");
  if (!to) return 1;
  for (int pid = getppid(); pid > 1;) {
    if (!access((std::string(to) + "." + std::to_string(pid)).c_str(), F_OK)) return 1;
    FILE* f = fopen(("/proc/" + std::to_string(pid) + "/stat").c_str(), "r");
    char row[512] = "";
    if (!f) break;
    if (!fgets(row, sizeof row, f)) row[0] = 0;
    fclose(f);
    std::string s(row);
    size_t at = s.rfind(')');       // the name before it can hold spaces
    if (at == std::string::npos || sscanf(s.c_str() + at + 1, " %*c %d", &pid) != 1) break;
  }
  Dl_info me;
  if (!dladdr(reinterpret_cast<void*>(&InitializeInjection), &me)) return 1;
  std::string path(me.dli_fname);
  void* lib = dlopen((path.substr(0, path.rfind('/')) + "/cuda_watch.so").c_str(), RTLD_NOW | RTLD_GLOBAL);
  if (!lib) {
    fprintf(stderr, "The GPU could not be watched: %s\n", dlerror());
    return 1;
  }
  auto start = reinterpret_cast<int (*)()>(dlsym(lib, "cuda_watch_begin"));
  return start ? start() : 1;
}
