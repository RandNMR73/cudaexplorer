/* Start-up for AArch64 in QEMU: one core, the first 4 GB mapped as normal cached memory (without that an unaligned access traps), vector unit on. */
  .section .vectors,"ax"
  .globl _start
_start:
  mrs x0, mpidr_el1
  and x0, x0, #0xff
  cbz x0, 1f
0: wfe
  b 0b
1:
  ldr x0, =table
  mov x1, #0x701
  mov x3, #4
  mov x6, #0x40000000
2: str x1, [x0], #8
  add x1, x1, x6
  subs x3, x3, #1
  b.ne 2b
  ldr x0, =table
  mov x1, #0xff
  ldr x2, =0x80803519
  ldr x4, =vectors
  mrs x3, CurrentEL
  cmp x3, #8
  b.eq 3f
  b.hi 4f
  mov x5, #(3 << 20)
  msr cpacr_el1, x5
  .macro turn_on el
  msr mair_\el, x1
  msr tcr_\el, x2
  msr ttbr0_\el, x0
  msr vbar_\el, x4
  isb
  mrs x5, sctlr_\el
  mov x6, #0x1005
  orr x5, x5, x6
  bic x5, x5, #2
  msr sctlr_\el, x5
  isb
  .endm
  turn_on el1
  b 5f
3: msr cptr_el2, xzr
  turn_on el2
  b 5f
4: msr cptr_el3, xzr
  turn_on el3
5: ldr x0, =__stack
  mov sp, x0
  bl go
  .balign 2048
vectors:
  .rept 16
  b caught
  .balign 128
  .endr
caught:
  mrs x3, CurrentEL
  cmp x3, #8
  b.eq 6f
  b.hi 7f
  mrs x0, elr_el1
  mrs x1, esr_el1
  mrs x2, far_el1
  b 8f
6: mrs x0, elr_el2
  mrs x1, esr_el2
  mrs x2, far_el2
  b 8f
7: mrs x0, elr_el3
  mrs x1, esr_el3
  mrs x2, far_el3
8: ldr x3, =__stack
  mov sp, x3
  bl faulted
  .bss
  .balign 4096
table: .skip 4096
