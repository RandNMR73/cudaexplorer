// What rocjitsu's core asks of Linux and macOS lacks. All of it serves other processes attached to the simulator, which never happens here:
// we run one kernel in one process, on the simulator's own memory. So each says it can't, as a Linux kernel without the feature does.
#pragma once
#if defined(__APPLE__) && defined(__cplusplus)
#include <cerrno>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/uio.h>
#define SYS_futex (-1)
#define SYS_pread64 (-1)
inline ssize_t process_vm_readv(pid_t, const iovec *, unsigned long, const iovec *, unsigned long, unsigned long) { errno = ENOSYS; return -1; }
inline ssize_t process_vm_writev(pid_t, const iovec *, unsigned long, const iovec *, unsigned long, unsigned long) { errno = ENOSYS; return -1; }
#endif
