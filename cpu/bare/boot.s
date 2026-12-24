# The first sector of the disk Bochs starts from: reads the program to 0x10000, turns on 64-bit mode and AVX-512, and jumps in.
# emulate.py patches in the entry address and how many 32 KB pieces to read. Only differences of labels, so nothing needs linking.
.text
.set AT, 0x7c00
.code16
s: cli
 xorw %ax, %ax
 movw %ax, %ds
 movw %ax, %es
 movw %ax, %ss
 movw $0x7c00, %sp
 movw (chunks-s+AT), %cx
1: pushw %cx
 pushw %dx
 movb $0x42, %ah
 movw $(packet-s+AT), %si
 int $0x13
 popw %dx
 popw %cx
 jc bad
 addw $0x800, (packet-s+AT+6)
 addl $64, (packet-s+AT+8)
 loop 1b
 inb $0x92, %al                            # addresses above 1 MB
 orb $2, %al
 outb %al, $0x92
 cld
 xorl %eax, %eax                           # page tables at 0x1000: the first GB, in 2 MB pages
 movw $0x1000, %di
 movw $0x3000, %cx
 rep stosb
 movw $0x2003, (0x1000)
 movw $0x3003, (0x2000)
 movl $0x83, %eax
 movw $0x3000, %di
 movw $512, %cx
2: movl %eax, (%di)
 addl $0x200000, %eax
 addw $8, %di
 loop 2b
 lgdtl (gdtr-s+AT)
 movl $0x20, %eax                          # PAE
 movl %eax, %cr4
 movl $0x1000, %eax
 movl %eax, %cr3
 movl $0xc0000080, %ecx
 rdmsr
 orl $0x100, %eax                          # EFER.LME
 wrmsr
 movl %cr0, %eax
 orl $0x80000003, %eax
 andl $0xfffffffb, %eax
 movl %eax, %cr0
 ljmpl $8, $(long-s+AT)
bad: hlt
 jmp bad
.code64
long: movw $16, %ax
 movw %ax, %ds
 movw %ax, %es
 movw %ax, %ss
 movl $0xf00000, %esp
 movq %cr4, %rax
 orl $0x40600, %eax                        # SSE and XSAVE
 movq %rax, %cr4
 movl $13, %eax
 xorl %ecx, %ecx
 cpuid
 andl $0xe7, %eax                          # what this model has of x87, SSE, AVX and AVX-512
 xorl %edx, %edx
 xorl %ecx, %ecx
 xsetbv
 movl (entry-s+AT), %eax
 jmpq *%rax
.balign 8
gdt: .quad 0, 0x00af9a000000ffff, 0x00cf92000000ffff
gdtr: .word 23
 .long gdt-s+AT
packet: .byte 16, 0
 .word 64, 0, 0x1000
 .quad 1
.org 502
entry: .long 0
chunks: .word 0
.org 510
.word 0xaa55
