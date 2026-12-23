// Leaky ReLU with lane predication: only lanes with x < 0 are scaled.
#include "tensix.h"
//@ x: f32[32] = -4 .. 4
//@ out y: f32[32]

void math(void) {
    lreg_from_l1(0, X);
    TTI_SFPSETCC(0, 0, 0, 0);       // from here on, only lanes where L0 is negative
    TTI_SFPMULI(0x3dcd, 0, 0);      // L0 *= 0.1, as a 16-bit float
    TTI_SFPNOP();
    TTI_SFPENCC(3, 0, 10);          // every lane again
    lreg_to_l1(0, Y);
}
