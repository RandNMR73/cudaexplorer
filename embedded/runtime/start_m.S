/* Start-up for Cortex-M in QEMU: the vector table, the floating-point unit on, then go(). Every fault ends the run with what the core stacked. */
  .syntax unified
  .thumb
  .section .vectors,"a"
  .word __stack
  .word _start
  .rept 14
  .word fault
  .endr
  .text
  .globl _start
  .thumb_func
_start:
#ifdef __ARM_FP
  ldr r0, =0xE000ED88
  ldr r1, [r0]
  ldr r2, =0x00F00000
  orrs r1, r2
  str r1, [r0]
  dsb
  isb
#endif
  bl go
  .thumb_func
fault:
  mov r1, sp
  ldr r0, [r1, #24]
  movs r1, #0
#if __ARM_ARCH >= 7
  ldr r2, =0xE000ED28
  ldr r1, [r2]
#endif
  ldr r2, =__stack
  mov sp, r2
  movs r2, #0
  bl faulted
