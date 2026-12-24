// The usual first kernel: each thread adds two numbers, and the arrays are read in order.
#include "kernel.h"
INPUT(float, x, 1024);
INPUT(float, y, 1024);
OUTPUT(float, z, 1024);

KERNEL(axpy) {
  uint32_t i = ID;
  z[i] = 3.0f * x[i] + y[i];
}
LAUNCH(axpy, 64, 16);
