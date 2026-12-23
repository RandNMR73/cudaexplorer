/* Records every processor instruction this thread runs, by stepping through them one at a time. It needs no debugger and
   no permission: a process may set the debug state of its own threads. pyharness.py loads it; pycore.py compiles it.
   ARM: a second thread takes each step's exception. x86 (in Rosetta 2, which supports it): the trap flag and SIGTRAP. */
#include <mach/mach.h>
#include <signal.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t pc, x[31]; } Row;                     /* ARM: x0 to x28, fp, lr. x86: the 16 registers. Before pc's instruction runs */
#pragma pack(push, 4)                                           /* as the kernel lays its messages out */
typedef struct { mach_msg_header_t h; mach_msg_body_t b; mach_msg_port_descriptor_t thread, task; NDR_record_t ndr;
                 exception_type_t e; mach_msg_type_number_t n; int64_t code[2]; char room[256]; } Ask;
typedef struct { mach_msg_header_t h; NDR_record_t ndr; kern_return_t rc; } Answer;
#pragma pack(pop)

static Row *rows;
static uint64_t most, count, over;
static volatile int on;

#if defined(__x86_64__)
static void trap(int sig, siginfo_t *info, void *context) {
  _STRUCT_X86_THREAD_STATE64 *s = &((ucontext_t *)context)->uc_mcontext->__ss;
  (void)sig; (void)info;
  if (on && count < most) {
    Row *w = &rows[count++];
    memset(w, 0, sizeof *w);
    w->pc = s->__rip;
    memcpy(w->x, &s->__rax, 16 * 8);
    s->__rflags |= 0x100;
  } else {
    if (on) over = 1;
    s->__rflags &= ~0x100ull;
  }
}

int step_on(uint64_t limit) {
  struct sigaction a;
  memset(&a, 0, sizeof a);
  a.sa_sigaction = trap;
  a.sa_flags = SA_SIGINFO;
  most = limit; count = over = 0;
  if (!(rows = malloc(limit * sizeof(Row)))) return 1;
  if (sigaction(SIGTRAP, &a, 0)) return 2;
  on = 1;
  return raise(SIGTRAP) ? 3 : 0;
}
#else
static mach_port_t port, target;

static int arm(int yes) {
  arm_debug_state64_t d;
  mach_msg_type_number_t c = ARM_DEBUG_STATE64_COUNT;
  if (thread_get_state(target, ARM_DEBUG_STATE64, (thread_state_t)&d, &c)) return 1;
  d.__mdscr_el1 = yes ? d.__mdscr_el1 | 1 : d.__mdscr_el1 & ~1ull;
  return thread_set_state(target, ARM_DEBUG_STATE64, (thread_state_t)&d, ARM_DEBUG_STATE64_COUNT) != 0;
}

static void *serve(void *unused) {
  for (;;) {
    Ask q;
    memset(&q, 0, sizeof q);
    if (mach_msg(&q.h, MACH_RCV_MSG, 0, sizeof q, port, MACH_MSG_TIMEOUT_NONE, MACH_PORT_NULL)) return unused;
    int ours = q.e == EXC_BREAKPOINT && q.code[0] == 1 && q.code[1] == 0;      /* EXC_ARM_BREAKPOINT from a step, not a brk */
    if (ours && on && count < most) {
      arm_thread_state64_t s;
      mach_msg_type_number_t c = ARM_THREAD_STATE64_COUNT;
      thread_get_state(target, ARM_THREAD_STATE64, (thread_state_t)&s, &c);
      Row *w = &rows[count++];
      w->pc = arm_thread_state64_get_pc(s);
      memcpy(w->x, s.__x, sizeof s.__x);
      w->x[29] = arm_thread_state64_get_fp(s);
      w->x[30] = arm_thread_state64_get_lr(s);
      arm(1);                                                   /* the processor clears it after each step */
    } else if (ours) {
      if (on) over = 1;
      arm(0);
    }
    Answer p;
    memset(&p, 0, sizeof p);
    p.h.msgh_bits = MACH_MSGH_BITS(MACH_MSGH_BITS_REMOTE(q.h.msgh_bits), 0);
    p.h.msgh_size = sizeof p;
    p.h.msgh_remote_port = q.h.msgh_remote_port;
    p.h.msgh_id = q.h.msgh_id + 100;
    p.ndr = NDR_record;
    p.rc = ours ? KERN_SUCCESS : KERN_FAILURE;
    mach_port_deallocate(mach_task_self(), q.thread.name);
    mach_port_deallocate(mach_task_self(), q.task.name);
    mach_msg(&p.h, MACH_SEND_MSG, sizeof p, 0, MACH_PORT_NULL, MACH_MSG_TIMEOUT_NONE, MACH_PORT_NULL);
  }
}

static void *flip(void *rc) {
  thread_suspend(target);
  *(int *)rc = arm(1);
  thread_resume(target);
  return 0;
}

int step_on(uint64_t limit) {
  pthread_t a, b;
  int rc = 0;
  most = limit; count = over = 0;
  target = mach_thread_self();
  if (!(rows = malloc(limit * sizeof(Row)))) return 1;
  if (mach_port_allocate(mach_task_self(), MACH_PORT_RIGHT_RECEIVE, &port) ||
      mach_port_insert_right(mach_task_self(), port, port, MACH_MSG_TYPE_MAKE_SEND)) return 2;
  if (thread_set_exception_ports(target, EXC_MASK_BREAKPOINT, port, EXCEPTION_DEFAULT | MACH_EXCEPTION_CODES, THREAD_STATE_NONE)) return 3;
  if (pthread_create(&a, 0, serve, 0)) return 4;
  on = 1;
  if (pthread_create(&b, 0, flip, &rc)) return 5;
  pthread_join(b, 0);
  return rc ? 6 : 0;
}
#endif

void step_off(void) {
  on = 0;
  __asm__ volatile("nop\n nop\n nop");                          /* one of these takes the last step */
}

uint64_t step_count(void) { return count; }
int step_over(void) { return over != 0; }
Row *step_rows(void) { return rows; }
