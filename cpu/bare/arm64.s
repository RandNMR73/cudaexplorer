// The first instructions on QEMU's `virt` ARM board: vectors, memory as normal memory (with the MMU off, an unaligned load faults), a counter.
.text
.globl start_
.p2align 12
table: .quad 0x0060000000000401            // 0 to 1 GB: devices
 .quad 0x0000000040000705                  // 1 to 2 GB: memory, normal and cached
 .space 4096-16
.p2align 11
vectors:
.rept 16
 mrs x0, esr_el1
 mrs x1, elr_el1
 b _fault
 .p2align 7
.endr
start_: msr daifset, #15
 mrs x0, cpacr_el1
 orr x0, x0, #(3<<20)
 orr x0, x0, #(3<<16)
 msr cpacr_el1, x0
 adr x0, vectors
 msr vbar_el1, x0
 mov x0, #0xff00                           // attribute 0: device, 1: normal memory, written back
 msr mair_el1, x0
 movz x0, #0x3519                          // 39-bit addresses, 4 KB pages, cached and shared walks
 movk x0, #0x80, lsl #16                   // no upper half
 msr tcr_el1, x0
 adr x0, table
 msr ttbr0_el1, x0
 isb
 mrs x0, sctlr_el1
 orr x0, x0, #1
 orr x0, x0, #4
 orr x0, x0, #0x1000
 bic x0, x0, #2                            // unaligned loads and stores are fine
 msr sctlr_el1, x0
 isb
 mov x0, #0x40f00000
 mov sp, x0
 mov x0, #8                                // the event "instructions run"
 msr pmevtyper0_el0, x0
 mov x0, #1
 msr pmcntenset_el0, x0
 mrs x0, pmcr_el0
 orr x0, x0, #1
 msr pmcr_el0, x0
 mrs x1, id_aa64pfr0_el1
 mov x0, #16
 ubfx x1, x1, #32, #4
 cbz x1, 1f
 mov x0, #15
 msr s3_0_c1_c2_0, x0                      // zcr_el1: the longest vectors it has
 isb
 .inst 0x0420e3e0                          // cntb x0
1: b _bare
