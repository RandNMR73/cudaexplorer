// y = x * x + 1 on the Vector Unit: 32 lanes in one instruction.
#include "tensix.h"
//@ x: f32[32] = -4 .. 4
//@ out y: f32[32]

void math(void) {
    lreg_from_l1(0, X);             // L0 = x
    TTI_SFPMAD(0, 0, 10, 1, 0);     // L1 = L0 * L0 + L10, and L10 is always 1.0
    TTI_SFPNOP();                   // SFPMAD takes two cycles: Wormhole needs this gap
    lreg_to_l1(1, Y);
}
