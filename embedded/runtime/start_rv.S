/* Start-up for 32-bit RISC-V in QEMU: a stack and a trap handler, then go(). */
  .section .vectors,"ax"
  .globl _start
_start:
  la sp, __stack
  la t0, caught
  csrw mtvec, t0
  call go
  .balign 4
caught:
  csrr a0, mepc
  csrr a1, mcause
  csrr a2, mtval
  la sp, __stack
  call faulted
