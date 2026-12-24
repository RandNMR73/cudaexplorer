// Notes every call of a process into the C library that kept a thread waiting: files, sockets, names, timers, other processes and locks. LD_PRELOAD puts it in the
// program and in every process that one starts; the program itself is unchanged. It writes $CUDA_CALLS_OUT.PID, tab-separated:
//   S time pid parent                                        the process started
//   B start end thread kind name bytes failed with file line function      one call of 20 us or more; the last three only when a Python line is known
//   T name count ns                                          all calls of this kind that were shorter than that, together, at the process's end
//   E time                                                   the process ended. One that was killed has neither
// Times are nanoseconds of CLOCK_REALTIME. Kinds: n network, s storage, t timer, p another process, l a lock or a thread, m the operating system's own work:
// memory and starting processes, i Python's interpreter lock. cuda_python_gc.py adds g, garbage collection, to the same file.
// `with` is an address, a host's name or a file's path, never what was sent or read.
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <poll.h>
#include <pthread.h>
#include <sched.h>
#include <semaphore.h>
#include <spawn.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/epoll.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/uio.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include <atomic>

#include "cuda_python.h"

namespace {
typedef unsigned long long u64;
int log_fd = -1;
pid_t mine;
thread_local bool inside;
char epoll_net[4096];       // epoll sets that hold a network socket

u64 now() {
  timespec t;
  clock_gettime(CLOCK_REALTIME, &t);
  return t.tv_sec * 1000000000ull + t.tv_nsec;
}

struct Short {        // the calls of one function that were too short to note one by one
  const char* name;
  std::atomic<u64> count{0}, ns{0};
  Short* next;
  static std::atomic<Short*> all;
  explicit Short(const char* n) : name(n) {
    next = all.load();
    while (!all.compare_exchange_weak(next, this)) {
    }
  }
};
std::atomic<Short*> Short::all{nullptr};

void put(const char* text, int n) {
  if (log_fd >= 0 && n > 0) syscall(SYS_write, log_fd, text, (size_t)n);
}

void begin() {
  const char* to = getenv("CUDA_CALLS_OUT");
  if (!to) return;
  mine = getpid();
  char name[512];
  snprintf(name, sizeof name, "%s.%d", to, mine);
  int fd = syscall(SYS_openat, AT_FDCWD, name, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
  log_fd = fd < 0 ? -1 : fcntl(fd, F_DUPFD_CLOEXEC, 700);       // out of the way of programs that count on low numbers
  if (log_fd < 0) log_fd = fd;
  else syscall(SYS_close, fd);
  char row[128];
  put(row, snprintf(row, sizeof row, "S\t%llu\t%d\t%d\n", now(), mine, getppid()));
}

__attribute__((constructor)) void start() {
  begin();
  pthread_atfork(nullptr, nullptr, [] {
    for (Short* s = Short::all.load(); s; s = s->next) s->count = 0, s->ns = 0;      // the parent writes its own
    begin();
  });
}

__attribute__((destructor)) void stop() {
  char row[160];
  if (getpid() != mine) return;
  for (Short* s = Short::all.load(); s; s = s->next)
    if (u64 n = s->count.exchange(0)) put(row, snprintf(row, sizeof row, "T\t%s\t%llu\t%llu\n", s->name, n, (u64)s->ns.exchange(0)));
  put(row, snprintf(row, sizeof row, "E\t%llu\n", now()));
}

std::string address(const sockaddr* a) {
  char ip[64] = "?";
  if (a->sa_family == AF_INET) {
    auto* v = (const sockaddr_in*)a;
    inet_ntop(AF_INET, &v->sin_addr, ip, sizeof ip);
    return std::string(ip) + ":" + std::to_string(ntohs(v->sin_port));
  }
  auto* v = (const sockaddr_in6*)a;
  inet_ntop(AF_INET6, &v->sin6_addr, ip, sizeof ip);
  return "[" + std::string(ip) + "]:" + std::to_string(ntohs(v->sin6_port));
}

char kind_of(int fd, std::string* with) {       // 0: a terminal, a device or nothing worth noting
  struct stat s;
  if (fstat(fd, &s)) return 0;
  if (S_ISFIFO(s.st_mode)) return 'p';
  if (S_ISSOCK(s.st_mode)) {
    sockaddr_storage a;
    socklen_t n = sizeof a;
    if (getsockname(fd, (sockaddr*)&a, &n) || (a.ss_family != AF_INET && a.ss_family != AF_INET6)) return 'p';
    n = sizeof a;
    if (with && !getpeername(fd, (sockaddr*)&a, &n)) *with = address((sockaddr*)&a);
    return 'n';
  }
  if (!S_ISREG(s.st_mode) && !S_ISBLK(s.st_mode)) return 0;
  if (with) {
    char at[64], path[512];
    snprintf(at, sizeof at, "/proc/self/fd/%d", fd);
    ssize_t n = readlink(at, path, sizeof path - 1);
    if (n > 0) *with = std::string(path, n);
  }
  return 's';
}

void note(u64 a, char kind, const char* name, long bytes, bool failed, std::string with, bool line) {
  u64 b = now();
  if (!kind || b - a < 20000) return;
  std::string at = line && b - a >= 1000000 ? python_line(false) : "";
  for (char& c : with)
    if (c == '\t' || c == '\n') c = ' ';
  std::string row = "B\t" + std::to_string(a) + "\t" + std::to_string(b) + "\t" + std::to_string(syscall(SYS_gettid)) + "\t" + kind + "\t" + name + "\t" +
                    std::to_string(bytes > 0 ? bytes : 0) + "\t" + (failed ? "1" : "0") + "\t" + with + "\t" + at + "\n";
  put(row.data(), row.size());
}

char lock_kind(void* caller) {        // Python takes its interpreter lock with a condition variable, and nothing else in it does
  Dl_info d;
  if (!dladdr(caller, &d) || !d.dli_fname) return 'l';
  const char* file = strrchr(d.dli_fname, '/');
  file = file ? file + 1 : d.dli_fname;
  return !strncmp(file, "python", 6) || !strncmp(file, "libpython", 9) ? 'i' : 'l';
}

template <class F> F real(const char* name, const char* version = nullptr) {
  void* p = version ? dlvsym(RTLD_NEXT, name, version) : nullptr;
  return reinterpret_cast<F>(p ? p : dlsym(RTLD_NEXT, name));
}
Short mapped("mmap"), unmapped("munmap"), advised("madvise"), pinned("mlock"), yielded("sched_yield");

long memory(Short& brief, const char* name, size_t bytes, long call, long a1 = 0, long a2 = 0, long a3 = 0, long a4 = 0, long a5 = 0, long a6 = 0) {
  if (inside || log_fd < 0) return syscall(call, a1, a2, a3, a4, a5, a6);
  u64 a = now();
  long r = syscall(call, a1, a2, a3, a4, a5, a6);
  int e = errno;
  u64 b = now();
  if (b - a < 20000) {
    brief.count.fetch_add(1, std::memory_order_relaxed);
    brief.ns.fetch_add(b - a, std::memory_order_relaxed);
  } else {
    char row[200];
    put(row, snprintf(row, sizeof row, "B\t%llu\t%llu\t%ld\tm\t%s\t%zu\t%d\t\t\n", a, b, (long)syscall(SYS_gettid), name, bytes, r == -1));
  }
  errno = e;
  return r;
}
}  // namespace

// Times one call. KIND is worked out only for a call that took long enough to note.
#define TIMED(CALL, KIND, NAME, BYTES, FAILED, LINE)           \
  if (inside || log_fd < 0) return CALL;                       \
  inside = true;                                               \
  u64 a = now();                                               \
  auto r = CALL;                                               \
  int e = errno;                                               \
  static Short brief(__func__);                                \
  u64 took = now() - a;                                        \
  if (took < 20000) {                                          \
    brief.count.fetch_add(1, std::memory_order_relaxed);       \
    brief.ns.fetch_add(took, std::memory_order_relaxed);       \
  } else {                                                     \
    std::string with;                                          \
    char kind = KIND;                                          \
    note(a, kind, NAME, BYTES, FAILED, with, LINE);            \
  }                                                            \
  inside = false;                                              \
  errno = e;                                                   \
  return r;
#define REAL(NAME) static auto f = real<decltype(&NAME)>(#NAME)
#define REALV(NAME, V) static auto f = real<decltype(&NAME)>(#NAME, V)

extern "C" {
void _exit(int code) {          // how a forked helper ends, without its destructors
  stop();
  syscall(SYS_exit_group, code);
  __builtin_unreachable();
}
ssize_t read(int fd, void* b, size_t n) { REAL(read); TIMED(f(fd, b, n), kind_of(fd, &with), "read", r, r < 0, true) }
ssize_t write(int fd, const void* b, size_t n) { REAL(write); TIMED(f(fd, b, n), kind_of(fd, &with), "write", r, r < 0, true) }
ssize_t pread(int fd, void* b, size_t n, off_t o) { REAL(pread); TIMED(f(fd, b, n, o), kind_of(fd, &with), "read", r, r < 0, true) }
ssize_t pread64(int fd, void* b, size_t n, off64_t o) { REAL(pread64); TIMED(f(fd, b, n, o), kind_of(fd, &with), "read", r, r < 0, true) }
ssize_t pwrite(int fd, const void* b, size_t n, off_t o) { REAL(pwrite); TIMED(f(fd, b, n, o), kind_of(fd, &with), "write", r, r < 0, true) }
ssize_t pwrite64(int fd, const void* b, size_t n, off64_t o) { REAL(pwrite64); TIMED(f(fd, b, n, o), kind_of(fd, &with), "write", r, r < 0, true) }
ssize_t readv(int fd, const iovec* v, int n) { REAL(readv); TIMED(f(fd, v, n), kind_of(fd, &with), "read", r, r < 0, true) }
ssize_t writev(int fd, const iovec* v, int n) { REAL(writev); TIMED(f(fd, v, n), kind_of(fd, &with), "write", r, r < 0, true) }
size_t fread(void* b, size_t s, size_t n, FILE* h) { REAL(fread); TIMED(f(b, s, n, h), kind_of(fileno(h), &with), "read", (long)(r * s), false, true) }
size_t fwrite(const void* b, size_t s, size_t n, FILE* h) { REAL(fwrite); TIMED(f(b, s, n, h), kind_of(fileno(h), &with), "write", (long)(r * s), r < n, true) }
int fsync(int fd) { REAL(fsync); TIMED(f(fd), kind_of(fd, &with), "force to disk", 0, r < 0, true) }
int fdatasync(int fd) { REAL(fdatasync); TIMED(f(fd), kind_of(fd, &with), "force to disk", 0, r < 0, true) }
ssize_t recv(int fd, void* b, size_t n, int g) { REAL(recv); TIMED(f(fd, b, n, g), kind_of(fd, &with), "wait for an answer", r, r < 0, true) }
ssize_t recvfrom(int fd, void* b, size_t n, int g, sockaddr* s, socklen_t* l) { REAL(recvfrom); TIMED(f(fd, b, n, g, s, l), kind_of(fd, &with), "wait for an answer", r, r < 0, true) }
ssize_t recvmsg(int fd, msghdr* m, int g) { REAL(recvmsg); TIMED(f(fd, m, g), kind_of(fd, &with), "wait for an answer", r, r < 0, true) }
ssize_t send(int fd, const void* b, size_t n, int g) { REAL(send); TIMED(f(fd, b, n, g), kind_of(fd, &with), "send", r, r < 0, true) }
ssize_t sendto(int fd, const void* b, size_t n, int g, const sockaddr* s, socklen_t l) { REAL(sendto); TIMED(f(fd, b, n, g, s, l), kind_of(fd, &with), "send", r, r < 0, true) }
ssize_t sendmsg(int fd, const msghdr* m, int g) { REAL(sendmsg); TIMED(f(fd, m, g), kind_of(fd, &with), "send", r, r < 0, true) }
int accept(int fd, sockaddr* s, socklen_t* l) { REAL(accept); TIMED(f(fd, s, l), kind_of(fd, &with), "wait for a caller", 0, r < 0, true) }
int accept4(int fd, sockaddr* s, socklen_t* l, int g) { REAL(accept4); TIMED(f(fd, s, l, g), kind_of(fd, &with), "wait for a caller", 0, r < 0, true) }
int connect(int fd, const sockaddr* s, socklen_t l) {
  REAL(connect);
  bool net = s && (s->sa_family == AF_INET || s->sa_family == AF_INET6);
  TIMED(f(fd, s, l), (net ? (with = address(s), 'n') : 'p'), "connect", 0, r < 0 && e != EINPROGRESS, true)
}
int getaddrinfo(const char* h, const char* p, const addrinfo* w, addrinfo** o) {
  REAL(getaddrinfo);
  TIMED(f(h, p, w, o), (with = h ? h : "", 'n'), "find the name", 0, r != 0, true)
}
static char polled(pollfd* p, nfds_t n, std::string* with) {
  char best = n ? 0 : 't';
  for (nfds_t i = 0; i < n && best != 'n'; i++) {
    char k = kind_of(p[i].fd, with);
    if (k == 'n' || !best) best = k;
  }
  return best;
}
int poll(pollfd* p, nfds_t n, int ms) { REAL(poll); TIMED(f(p, n, ms), polled(p, n, &with), kind == 'n' ? "wait for an answer" : "wait", 0, r < 0, true) }
int select(int n, fd_set* rd, fd_set* wr, fd_set* ex, timeval* t) {
  REAL(select);
  fd_set was, out;
  FD_ZERO(&was);
  FD_ZERO(&out);
  if (rd) was = *rd;
  if (wr) out = *wr;
  auto look = [&](std::string* with) {
    char best = n ? 0 : 't';
    for (int i = 0; i < n && best != 'n'; i++)
      if (FD_ISSET(i, &was) || FD_ISSET(i, &out)) {
        char k = kind_of(i, with);
        if (k == 'n' || !best) best = k;
      }
    return best;
  };
  TIMED(f(n, rd, wr, ex, t), look(&with), kind == 'n' ? "wait for an answer" : "wait", 0, r < 0, true)
}
int epoll_ctl(int ep, int op, int fd, epoll_event* ev) __THROW {
  REAL(epoll_ctl);
  if (op == EPOLL_CTL_ADD && ep >= 0 && ep < 4096 && kind_of(fd, nullptr) == 'n') epoll_net[ep] = 1;
  return f(ep, op, fd, ev);
}
int epoll_wait(int ep, epoll_event* ev, int n, int ms) {
  REAL(epoll_wait);
  TIMED(f(ep, ev, n, ms), (ep >= 0 && ep < 4096 && epoll_net[ep] ? 'n' : r == 0 ? 't' : 'p'), "wait for events", 0, r < 0, true)
}
int nanosleep(const timespec* t, timespec* l) { REAL(nanosleep); TIMED(f(t, l), 't', "sleep", 0, r < 0, true) }
int clock_nanosleep(clockid_t c, int g, const timespec* t, timespec* l) { REAL(clock_nanosleep); TIMED(f(c, g, t, l), 't', "sleep", 0, r != 0, true) }
int usleep(useconds_t t) { REAL(usleep); TIMED(f(t), 't', "sleep", 0, r < 0, true) }
unsigned sleep(unsigned t) { REAL(sleep); TIMED(f(t), 't', "sleep", 0, false, true) }
pid_t waitpid(pid_t p, int* s, int o) { REAL(waitpid); TIMED(f(p, s, o), 'p', "wait for a process", 0, r < 0, true) }
pid_t wait4(pid_t p, int* s, int o, rusage* u) __THROWNL { REAL(wait4); TIMED(f(p, s, o, u), 'p', "wait for a process", 0, r < 0, true) }
int flock(int fd, int op) __THROW { REAL(flock); TIMED(f(fd, op), (kind_of(fd, &with), 'p'), "lock a file", 0, r < 0, true) }
// Python waits for its interpreter lock with condition variables, so those never ask it for a line. Its own locks are semaphores.
int pthread_cond_wait(pthread_cond_t* c, pthread_mutex_t* m) { REALV(pthread_cond_wait, "GLIBC_2.3.2"); TIMED(f(c, m), lock_kind(__builtin_return_address(0)), kind == 'i' ? "wait for Python's lock" : "wait for a thread", 0, false, false) }
int pthread_cond_timedwait(pthread_cond_t* c, pthread_mutex_t* m, const timespec* t) { REALV(pthread_cond_timedwait, "GLIBC_2.3.2"); TIMED(f(c, m, t), lock_kind(__builtin_return_address(0)), kind == 'i' ? "wait for Python's lock" : "wait for a thread", 0, false, false) }
int pthread_join(pthread_t t, void** v) { REAL(pthread_join); TIMED(f(t, v), 'l', "wait for a thread to end", 0, false, false) }
int sem_wait(sem_t* s) { REAL(sem_wait); TIMED(f(s), 'l', "wait for a lock", 0, r < 0, true) }
int sem_timedwait(sem_t* s, const timespec* t) { REAL(sem_timedwait); TIMED(f(s, t), 'l', "wait for a lock", 0, false, true) }
int sem_clockwait(sem_t* s, clockid_t c, const timespec* t) { REAL(sem_clockwait); TIMED(f(s, c, t), 'l', "wait for a lock", 0, false, true) }
// An allocator calls these with its own lock held, sometimes before the program has started: NVIDIA's compiler hung when they looked up a function or made a string.
// So they ask the kernel themselves, and allocate nothing, take no lock and never ask Python for a line.
void* mmap(void* at, size_t n, int p, int g, int fd, off_t o) __THROW { return (void*)memory(mapped, "map memory", n, SYS_mmap, (long)at, n, p, g, fd, o); }
void* mmap64(void* at, size_t n, int p, int g, int fd, off64_t o) __THROW { return (void*)memory(mapped, "map memory", n, SYS_mmap, (long)at, n, p, g, fd, o); }
int munmap(void* at, size_t n) __THROW { return memory(unmapped, "give memory back", n, SYS_munmap, (long)at, n); }
int madvise(void* at, size_t n, int how) __THROW { return memory(advised, "advise on memory", 0, SYS_madvise, (long)at, n, how); }
int mlock(const void* at, size_t n) __THROW { return memory(pinned, "pin memory", n, SYS_mlock, (long)at, n); }
int sched_yield() __THROW { return memory(yielded, "give the core away", 0, SYS_sched_yield); }
pid_t fork() __THROWNL { REAL(fork); TIMED(f(), 'm', "start a process", 0, r < 0, true) }
int posix_spawn(pid_t* p, const char* path, const posix_spawn_file_actions_t* a1, const posix_spawnattr_t* a2, char* const* v, char* const* e2) {
  REAL(posix_spawn);
  TIMED(f(p, path, a1, a2, v, e2), 'm', "start a process", 0, r != 0, true)
}
}
