// Two RISC-V cores and L1: the data movement core prepares the input, the math core waits for it.
#include "tensix.h"
//@ x: i32[64] = -32 .. 31
//@ ready: u32[1]
//@ out total: i32[1]

void brisc(void) {
    for (int i = 0; i < X_COUNT; i++) X[i] = X[i] * X[i];
    READY[0] = 1;
}

void math(void) {
    while (!READY[0]) { }
    int sum = 0;
    for (int i = 0; i < X_COUNT; i++) sum += X[i];
    TOTAL[0] = sum;
}
