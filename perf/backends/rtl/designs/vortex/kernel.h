// What a kernel file for the Vortex design needs. The ids and barriers are Vortex's own (sw/kernel/include/vx_spawn2.h); this adds how to say what
// to launch and which arrays are its data, so that the file alone is enough to run it:
//
//   #include "kernel.h"
//   INPUT(float, x, 1024);                      an array the tool fills with small numbers, always the same ones
//   OUTPUT(float, y, 1024);                     an array that is the answer
//   KERNEL(scale) { y[ID] = 3 * x[ID]; }        run once for each ID
//   LAUNCH(scale, 64, 16);                      64 blocks of 16 threads: IDs 0 to 1023
//
// Compiled for this computer itself (no __riscv), the same file runs its threads one after another; that is the reference the design is checked against.
#pragma once
#include <stdint.h>

struct Launch { void (*entry)(); uint32_t blocks, threads, local, together; };
#define KERNEL(name) extern "C" void name()
#ifdef __APPLE__
#define SECTION(name) "__DATA," name
#else
#define SECTION(name) name
#endif
#define PLACED(type, name, count, where) extern "C" { __attribute__((section(where), used, aligned(64))) type name[count]; }
#define INPUT(type, name, count) PLACED(type, name, count, SECTION("in_" #type))
#define OUTPUT(type, name, count) PLACED(type, name, count, SECTION("out"))
#define LAUNCH(name, blocks, threads) extern "C" { __attribute__((used)) Launch launch = {name, blocks, threads, 0, 0}; }
// for a kernel whose threads must run at the same time (barriers, warp numbers): it has no one-after-another reference
#define LAUNCH_TOGETHER(name, blocks, threads) extern "C" { __attribute__((used)) Launch launch = {name, blocks, threads, 0, 1}; }

#ifdef __riscv
#include <vx_spawn2.h>
#define BLOCK ((uint32_t)blockIdx.x)
#define THREAD ((uint32_t)threadIdx.x)
#define THREADS ((uint32_t)blockDim.x)
#define BARRIER() __syncthreads()
// The threads of a warp may only part ways between a split and its join. Vortex's own compiler puts these in; an ordinary one can't, so an `if` that
// threads of one warp may answer differently is written IF_LANES(condition) { ... }.
#define IF_LANES(cond) for (int c_ = !!(cond), s_ = vx_split(c_), once_ = 1; once_; vx_join(s_), once_ = 0) if (c_)

// Every warp starts here: its threads' stacks, then the five instructions Vortex repeats for each further block it gives the warp.
__asm__(".section .init,\"ax\",@progbits\n.globl _start\n_start:\n"
        "  lui sp, 0xDFF80\n  csrr t0, 0xF14\n  slli t1, t0, 14\n  sub sp, sp, t1\n"
        "  csrr s11, 0xCE1\n  csrr a0, 0x340\n  jalr ra, 0(s11)\n  .insn r 0x0B, 7, 0, x0, x0, x0\n  .insn r 0x0B, 0, 0, x0, x0, x0\n.text\n");
#else
extern "C" { extern uint32_t the_block, the_thread, the_threads; }
#define BLOCK the_block
#define THREAD the_thread
#define THREADS the_threads
#define BARRIER()
#define IF_LANES(cond) if (cond)
#endif
#define ID (BLOCK * THREADS + THREAD)
