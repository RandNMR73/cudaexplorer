// saxpy: y[i] = a * x[i] + y[i], the "hello world" of vector code.
// Click a line to see its instructions on both processors.
//
// The //@ lines tell the harness how to call the kernel. Everything
// else comes from the signature: x is read, y is read and written.
//@ n = 4096
//@ a = 2.5
//@ flops = 2*n

#include <stddef.h>

void kernel(size_t n, float a, const float *restrict x, float *restrict y) {
  for (size_t i = 0; i < n; i++)
    y[i] += a * x[i];
}
