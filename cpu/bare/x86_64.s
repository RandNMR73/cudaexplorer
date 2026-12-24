# Entered in 64-bit mode by boot.s: catches faults, then goes to bare().
.text
.globl start_
start_: leaq idt(%rip), %rdi
 leaq stubs(%rip), %rax
 movl $20, %ecx
1: movw %ax, (%rdi)
 movw $8, 2(%rdi)
 movw $0x8e00, 4(%rdi)
 movq %rax, %rdx
 shrq $16, %rdx
 movw %dx, 6(%rdi)
 shrq $16, %rdx
 movl %edx, 8(%rdi)
 movl $0, 12(%rdi)
 addq $16, %rdi
 addq $8, %rax
 decl %ecx
 jnz 1b
 leaq idt(%rip), %rax
 movw $319, idtr(%rip)
 movq %rax, 2+idtr(%rip)
 lidt idtr(%rip)
 xorl %edi, %edi
 callq _bare
.balign 8
stubs:
.set v, 0
.rept 20
 .balign 8
 pushq $v
 jmp common
 .set v, v+1
.endr
common: popq %rdi
 movl $0x27d00, %eax                       # the faults that also push an error code: 8, 10 to 14 and 17
 btl %edi, %eax
 jnc 2f
 popq %rax
2: movq (%rsp), %rsi
 andq $-16, %rsp
 callq _fault
.data
.balign 16
idt: .space 320
idtr: .space 16
