# The first instructions on QEMU's `virt` RISC-V board, in machine mode: vectors and floats on, faults caught.
.option arch, +zicsr
.section .text.first,"ax"
.globl start_
start_: li t0, 0x6600
 csrs mstatus, t0
 la t0, trap
 csrw mtvec, t0
 li sp, 0x80f00000
 csrwi mcountinhibit, 0
 csrr t0, misa
 li a0, 0
 li t1, 0x200000
 and t0, t0, t1
 beqz t0, 1f
 csrr a0, vlenb
1: j bare
.p2align 2
trap: csrr a0, mcause
 csrr a1, mepc
 li sp, 0x80f00000
 j fault
