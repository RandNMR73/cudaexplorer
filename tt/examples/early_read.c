// A bug ttsim can't show you: the second SFPMAD reads L1 before the first
// has written it, and ttsim still gives x^3. Choose Wormhole: that chip
// would use the old L1, so the listing marks the line. TTI_SFPNOP(); in
// between fixes it. Blackhole waits here by itself.
#include "tensix.h"
//@ x: f32[32] = -2 .. 2
//@ out y: f32[32]

void math(void) {
    lreg_from_l1(0, X);
    TTI_SFPMAD(0, 0, 9, 1, 0);      // L1 = x * x, and L9 is always 0
    TTI_SFPMAD(1, 0, 9, 2, 0);      // L2 = L1 * x, one cycle too early
    TTI_SFPNOP();
    lreg_to_l1(2, Y);
}
