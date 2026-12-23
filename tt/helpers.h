/* Moving whole vector registers between L1 and the Vector Unit without setting up the unpackers or packers, for trying
   instructions out. Real kernels use UNPACR and PACR, which are far faster.
   They stay out of line so the listing shows your code, not theirs. */

/* Finish everything this core pushed, then read 32 lanes of LReg reg into L1. Uses Dst rows 0 to 3 and enables every lane. */
static __attribute__((noinline, unused)) void lreg_to_l1(int reg, volatile void *to) {
    volatile uint32_t *out = (volatile uint32_t *)to;
    TT_SFPENCC(3, 0, 10);                       /* predication on, every lane enabled */
    TT_SFPSTORE(reg, 4, 0, 0);                  /* 32 raw bits a lane into Dst32b rows 0 to 3, even columns */
    tensix_sync();
#ifdef TT_CHIP_BLACKHOLE
    volatile uint32_t *dst = (volatile uint32_t *)0xFFBD8000;       /* Dst.md, "RISCV access to Dst": only math() can in ttsim */
    for (int lane = 0; lane < 32; lane++) out[lane] = dst[(lane >> 3) * 16 + (lane & 7) * 2];
#else
    /* Wormhole has no such window. This is the debug array read. On a real chip it leaves packer 0 busy (Dst.md). */
    *(volatile uint32_t *)0xFFB12060 = 1;
    for (int lane = 0; lane < 32; lane++) {
        uint32_t half[2];
        for (int low = 0; low < 2; low++) {
            *(volatile uint32_t *)0xFFB12064 = 0x20000u | (uint32_t)(lane & 7) << 12 | (uint32_t)(lane >> 3) + 8 * low;
            half[low] = *(volatile uint32_t *)0xFFB1206C & 0xffff;
        }
        uint32_t hi = half[0];                  /* Dst keeps sign, mantissa, exponent; put the exponent back */
        out[lane] = ((hi & 0x8000) | (hi & 0xff) << 7 | (hi >> 8 & 0x7f)) << 16 | half[1];
    }
    *(volatile uint32_t *)0xFFB12060 = 0;
#endif
}

/* Set 32 lanes of LReg reg from L1, one lane at a time: enable the lane whose number matches, then load two halves.
   LReg 15 holds twice the lane number. Uses LReg 7, and leaves every lane enabled. */
static __attribute__((noinline, unused)) void lreg_from_l1(int reg, const volatile void *from) {
    const volatile uint32_t *in = (const volatile uint32_t *)from;
    for (int lane = 0; lane < 32; lane++) {
        uint32_t bits = in[lane];
        TT_SFPENCC(3, 0, 10);
        TT_SFPIADD(-2 * lane, 15, 7, 5);        /* L7 = L15 - 2 * lane, flags left alone */
        TT_SFPSETCC(0, 7, 0, 6);                /* enable the lanes where L7 is 0 */
        TT_SFPLOADI(reg, 10, bits & 0xffff);
        TT_SFPLOADI(reg, 8, bits >> 16);
    }
    TT_SFPENCC(3, 0, 10);
}
