// Stands in for rocjitsu's libc_passthrough.h and private_kfd_fd.h on macOS. Those serve its Linux driver, which we don't build: nothing
// here is resolved, and the process's memory map can't be read, which the callers take as "don't know".
#pragma once
#include "util/unique_handle.h"
#include <cerrno>
#include <cstdint>
namespace rocjitsu {
struct LibcPassthrough { long (*syscall)(long, ...) = nullptr; };
inline LibcPassthrough &libc_passthrough() { static LibcPassthrough none; return none; }
struct ProcReader { template <class... A> long invoke(long, A...) const { errno = ENOSYS; return -1; } };
template <class F> int read_vm_maps(F &&read) { read(ProcReader{}); return ENOSYS; }
} // namespace rocjitsu
