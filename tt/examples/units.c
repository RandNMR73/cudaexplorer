// Five units of the coprocessor, one after another: see which takes each instruction, and what it waits for, in the
// Pipeline tab. REPLAY records two instructions and plays them again, so y = x^4 needs only one written SFPMAD.
#include "tensix.h"
//@ x: f32[32] = -2 .. 2
//@ out y: f32[32]

void math(void) {
    lreg_from_l1(0, X);
    TTI_SETGPR(1, 0, 4, 8);         // the scalar unit: a register for later
    TTI_ADDGPR(0, 5, 4, 4);         // it runs one at a time, and on Wormhole its whole thread waits
    TTI_SEMINIT(1, 0, 2);           // the sync unit: semaphore 1
    TTI_REPLAY(0, 2, 1, 1);         // record the next two while they run
    TTI_SFPMAD(0, 0, 9, 0, 0);      // L0 = L0 * L0, and L9 is always 0
    TTI_SFPNOP();
    TTI_REPLAY(0, 2, 0, 0);         // and once more: L0 = x^4
#ifdef TT_CHIP_WORMHOLE
    TTI_STALLWAIT(2, 1 << 14);      // hold the sync unit's next one until the vector unit has finished
#else
    TTI_STALLWAIT(2, 1 << 11);
#endif
    TTI_SEMPOST(2);
    TTI_SFPNOP();
    lreg_to_l1(0, Y);
}
