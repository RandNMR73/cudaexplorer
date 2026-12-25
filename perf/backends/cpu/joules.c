/* joules.c: loops that each do mostly one kind of thing, to learn what it costs in energy, and ordinary loops held back to test that.
   joules.py reads their machine code for how many of each kind an iteration has, so nothing here is counted by hand except cache lines and wrong guesses.
   The energy is macOS's own count for this thread (thread_selfcounts), so other programs aren't in it. Data must change as real data does: a register
   that settles on one value costs less than one that doesn't.
   joules MS all|NAME [slow]      prints calibrate.c's "P" lines, a `ref` loop before each */
#define main calibrate_main
#include "calibrate.c"
#undef main
#define KEEP __attribute__((noinline, used)) static
KEEP u64 ref(void *a) {                     /* the yardstick: run beside every other loop, so that the clock and the voltage of the moment cancel. All of it is written out,
                                               since two compilers' versions of the same C differed by a quarter in energy */
  u64 it = 0;
  while (now() < until) {
    __asm__ volatile("mov x9,#0x51ec\nmovk x9,#0x1eb8,lsl #16\nmovk x9,#0xeb85,lsl #32\nmovk x9,#0x400f,lsl #48\nfmov d1,x9\nfmov d0,#0.375\nmov w10,#4096\n.p2align 6\n"
       "1:\n" R8("fmov d2,#1.0\nfsub d2,d2,d0\nfmul d2,d2,d0\nfmul d0,d2,d1\nadd x9,x9,#1\n") "subs w10,w10,#1\nb.ne 1b\n" ::: "v0", "v1", "v2", "x9", "x10", "cc");
    it += N0;
  }
  return it;
}
KEEP u64 e_nop(void *a) { LOOP(__asm__ volatile(R8("nop\nnop\nnop\nnop\n"));) }
KEEP u64 e_wait(void *a) { double x = 1.7; LOOP(__asm__ volatile(R8("fsqrt %d0,%d0\nfadd %d0,%d0,%d0\n") : "+w"(x));) }
KEEP u64 e_int1(void *a) { u64 x = 88172645463325252ull; LOOP(__asm__ volatile(R8("eor %0,%0,%0,lsl #13\neor %0,%0,%0,lsr #7\neor %0,%0,%0,lsl #17\n") : "+r"(x));) }
KEEP u64 e_int(void *a) {
  u64 x = 88172645463325252ull, y = 0x9e3779b97f4a7c15ull;
  LOOP(__asm__ volatile("eor %0,%0,%0,lsl #13\neor %0,%0,%0,lsr #7\neor %0,%0,%0,lsl #17\n" R8("add x9,%0,%1\neor x10,%0,%1\nsub x11,%1,%0\nand x12,%0,%1\norr x13,%0,%1\n") : "+r"(x), "+r"(y) :: "x9", "x10", "x11", "x12", "x13");)
}
KEEP u64 e_imul(void *a) { u64 x = 88172645463325252ull, y = 0x9e3779b97f4a7c15ull; LOOP(__asm__ volatile(R8("madd %0,%0,%1,%1\nmul x9,%0,%1\n") : "+r"(x) : "r"(y) : "x9");) }
KEEP u64 e_sdiv(void *a) { u64 x = 88172645463325252ull, y = 12345; LOOP(__asm__ volatile("eor %0,%0,%0,lsl #13\neor %0,%0,%0,lsr #7\neor %0,%0,%0,lsl #17\n" R8("udiv x9,%0,%1\n") : "+r"(x) : "r"(y) : "x9");) }
KEEP u64 e_fdiv(void *a) { double x = 1.37, y = 0.77; LOOP(__asm__ volatile(R8("fdiv d2,%d1,%d0\nfadd %d0,d2,%d1\n") : "+w"(x) : "w"(y) : "v2");) }
KEEP u64 e_fp(void *a) {                    /* four chaotic chains, one number each */
  LOOP(__asm__ volatile("fmov d16,#1.0\nmov x9,#0x0ae1\nmovk x9,#0x47ae,lsl #16\nmovk x9,#0xe147,lsl #32\nmovk x9,#0x400f,lsl #48\nfmov d17,x9\nfmov d0,#0.375\nfmov d1,#0.4375\nfmov d2,#0.8125\nfmov d3,#0.21875\nmov w10,#64\n"
       "1:\nfsub d4,d16,d0\nfsub d5,d16,d1\nfsub d6,d16,d2\nfsub d7,d16,d3\nfmul d4,d4,d0\nfmul d5,d5,d1\nfmul d6,d6,d2\nfmul d7,d7,d3\nfmul d0,d4,d17\nfmul d1,d5,d17\nfmul d2,d6,d17\nfmul d3,d7,d17\nsubs w10,w10,#1\nb.ne 1b\n"
       ::: VC, "v16", "v17", "x9", "x10", "cc");)
}
#define SEED "mov w9,#0xc28f\nmovk w9,#0x407e,lsl #16\ndup v17.4s,w9\nfmov v16.4s,#1.0\nmov w9,#0x3000\nmovk w9,#0x3ec1,lsl #16\ndup v0.4s,w9\nmov w9,#0x5123\nmovk w9,#0x3f01,lsl #16\nmov v0.s[1],w9\nmov v0.s[2],w9\nmov w9,#0x7001\nmovk w9,#0x3e31,lsl #16\nmov v0.s[3],w9\nmov v1.16b,v0.16b\nmov v2.16b,v0.16b\nmov v3.16b,v0.16b\nmov w10,#256\n"
KEEP u64 e_vfp(void *a) {                   /* the same, four numbers to a register */
  LOOP(__asm__ volatile(SEED "1:\nfsub v4.4s,v16.4s,v0.4s\nfsub v5.4s,v16.4s,v1.4s\nfsub v6.4s,v16.4s,v2.4s\nfsub v7.4s,v16.4s,v3.4s\nfmul v4.4s,v4.4s,v0.4s\nfmul v5.4s,v5.4s,v1.4s\nfmul v6.4s,v6.4s,v2.4s\nfmul v7.4s,v7.4s,v3.4s\n"
       "fmul v0.4s,v4.4s,v17.4s\nfmul v1.4s,v5.4s,v17.4s\nfmul v2.4s,v6.4s,v17.4s\nfmul v3.4s,v7.4s,v17.4s\nsubs w10,w10,#1\nb.ne 1b\n" ::: VC, "v16", "v17", "x9", "x10", "cc");)
}
KEEP u64 e_vfma(void *a) {                  /* x = r x - r x x with a fused step */
  LOOP(__asm__ volatile(SEED "1:\nfmul v4.4s,v0.4s,v17.4s\nfmul v5.4s,v1.4s,v17.4s\nfmul v6.4s,v2.4s,v17.4s\nfmul v7.4s,v3.4s,v17.4s\nfmls v4.4s,v4.4s,v0.4s\nfmls v5.4s,v5.4s,v1.4s\nfmls v6.4s,v6.4s,v2.4s\nfmls v7.4s,v7.4s,v3.4s\n"
       "mov v0.16b,v4.16b\nmov v1.16b,v5.16b\nmov v2.16b,v6.16b\nmov v3.16b,v7.16b\nsubs w10,w10,#1\nb.ne 1b\n" ::: VC, "v16", "v17", "x9", "x10", "cc");)
}
KEEP u64 e_vint(void *a) {
  LOOP(__asm__ volatile(SEED "1:\nshl v4.4s,v0.4s,#13\nshl v5.4s,v1.4s,#13\neor v0.16b,v0.16b,v4.16b\neor v1.16b,v1.16b,v5.16b\nushr v4.4s,v0.4s,#17\nushr v5.4s,v1.4s,#17\neor v0.16b,v0.16b,v4.16b\neor v1.16b,v1.16b,v5.16b\n"
       "shl v4.4s,v0.4s,#5\nshl v5.4s,v1.4s,#5\neor v0.16b,v0.16b,v4.16b\neor v1.16b,v1.16b,v5.16b\nadd v6.4s,v0.4s,v1.4s\nsub v7.4s,v0.4s,v1.4s\nsubs w10,w10,#1\nb.ne 1b\n" ::: VC, "v16", "v17", "x9", "x10", "cc");)
}
static char data[64 << 10] __attribute__((aligned(16384)));      /* filled with random bytes; every loop over it stays in the first cache */
#define OVER(step, body) LOOP(const char *p = data, *e = data + 32768; __asm__ volatile("1:\n" body "add %0,%0,#" #step "\ncmp %0,%1\nb.ne 1b\n" : "+r"(p) : "r"(e) : VC, "x9", "x10", "x11", "x12", "cc", "memory");)
KEEP u64 e_load(void *a) { OVER(32, "ldr x9,[%0]\nldr x10,[%0,#8]\nldr x11,[%0,#16]\nldr x12,[%0,#24]\n") }
KEEP u64 e_loadq(void *a) { OVER(128, "ldr q0,[%0]\nldr q1,[%0,#16]\nldr q2,[%0,#32]\nldr q3,[%0,#48]\nldr q4,[%0,#64]\nldr q5,[%0,#80]\nldr q6,[%0,#96]\nldr q7,[%0,#112]\n") }
KEEP u64 e_copy(void *a) { OVER(32, "ldr x9,[%0]\nldr x10,[%0,#8]\nstr x9,[%0,#8]\nstr x10,[%0]\nldr x11,[%0,#16]\nldr x12,[%0,#24]\nstr x11,[%0,#24]\nstr x12,[%0,#16]\n") }
KEEP u64 e_copyq(void *a) { OVER(64, "ldr q0,[%0]\nldr q1,[%0,#16]\nldr q2,[%0,#32]\nldr q3,[%0,#48]\nstr q0,[%0,#16]\nstr q1,[%0]\nstr q2,[%0,#48]\nstr q3,[%0,#32]\n") }
KEEP u64 e_taken(void *a) { LOOP(__asm__ volatile(R8("b 1f\n1:\nadd x9,x9,#1\n") ::: "x9");) }
KEEP u64 e_guess(void *a) { return br(1); }
KEEP u64 e_sure(void *a) { return br(0); }

/* held back from the fit */
#define TIMES(...) { u64 it = 0; while (now() < until) { __VA_ARGS__; it++; } return it; }
static volatile double sink; static volatile u64 isink;
KEEP u64 h_dot(void *a) { const float *x = (float *)data, *y = x + 4096; TIMES(float s = 0; for (int i = 0; i < 4096; i++) s += x[i] * y[i]; sink = s) }
KEEP u64 h_saxpy(void *a) { static float x[4096], y[4096]; for (int i = 0; i < 4096; i++) x[i] = data[i] * 0.013f, y[i] = data[i + 9] * 0.07f; TIMES(for (int i = 0; i < 4096; i++) y[i] = y[i] * 0.5f + x[i]; __asm__ volatile("" :: "r"(y) : "memory")) }
KEEP u64 h_horner(void *a) { const float *x = (float *)data; TIMES(double s = 0; for (int i = 0; i < 4096; i++) { double t = x[i]; s = ((t * 0.3 + s) * 0.21 + 0.7) * 0.5 + 0.01; } sink = s) }
KEEP u64 h_hash(void *a) { const unsigned char *x = (unsigned char *)data; TIMES(u64 h = 1469598103934665603ull; for (int i = 0; i < 16384; i++) h = (h ^ x[i]) * 1099511628211ull; isink = h) }
KEEP u64 h_histogram(void *a) { const unsigned char *x = (unsigned char *)data; static unsigned n[256]; TIMES(for (int i = 0; i < 16384; i++) n[x[i]]++; __asm__ volatile("" :: "r"(n) : "memory")) }
KEEP u64 h_sum_ints(void *a) { const unsigned *x = (unsigned *)data; TIMES(unsigned s = 0; for (int i = 0; i < 8192; i++) s += x[i]; isink = s) }
KEEP u64 h_prefix(void *a) { const unsigned *x = (unsigned *)data; static unsigned y[8192]; TIMES(unsigned s = 0; for (int i = 0; i < 8192; i++) y[i] = s += x[i]; __asm__ volatile("" :: "r"(y) : "memory")) }
KEEP u64 h_norm(void *a) { const float *x = (float *)data; static float y[2048]; TIMES(for (int i = 0; i < 2048; i++) y[i] = x[i] / (x[i + 1] + 1.25f); __asm__ volatile("" :: "r"(y) : "memory")) }
KEEP u64 h_above(void *a) {                 /* one choice in two goes wrong: a fresh random number each time */
  u64 s = 88172645463325252ull, n = 0; TIMES(for (int i = 0; i < 4096; i++) { s = s * 6364136223846793005ull + 1442695040888963407ull; if (s >> 63) __asm__ volatile("add %0,%0,#3" : "+r"(n)); } isink = n)
}
/* ordinary C again: the t_ ones are in the fit, the h_ ones were looked at while the model was made, and the x_ ones only once it was done */
#define SEE(p) __asm__ volatile("" :: "r"(p) : "memory")
static unsigned table_[256]; static double dd[4096]; static float ff[4096], gg[4096]; static unsigned uu[8192];
KEEP u64 t_sum_doubles(void *a) { SEE(dd); TIMES(double s = 0; for (int i = 0; i < 4096; i++) s += dd[i]; sink = s) }
KEEP u64 t_scale_ints(void *a) { SEE(uu); TIMES(for (int i = 0; i < 8192; i++) uu[i] = uu[i] * 5 + 1; SEE(uu)) }
KEEP u64 t_table(void *a) { SEE(table_); const unsigned char *x = (unsigned char *)data; TIMES(unsigned c = ~0u; for (int i = 0; i < 16384; i++) c = table_[(c ^ x[i]) & 255] ^ c >> 8; isink = c) }
KEEP u64 t_greatest(void *a) { const unsigned *x = (unsigned *)data; TIMES(unsigned m = 0; int at = 0; for (int i = 0; i < 8192; i++) { int up = (x[i] ^ i) > m; m = up ? x[i] ^ i : m; at = up ? i : at; } isink = m + at) }
KEEP u64 t_fir(void *a) { SEE(dd); TIMES(double s = 0; for (int i = 0; i < 4092; i++) s = s * 0.3 + dd[i] * 0.2 + dd[i + 1] * 0.5 + dd[i + 3] * 0.1; sink = s) }
KEEP u64 t_mixed_hash(void *a) { const unsigned *x = (unsigned *)data; TIMES(u64 h = 7; for (int i = 0; i < 8192; i++) { h += x[i]; h ^= h >> 15; h *= 0x9e3779b97f4a7c15ull; h ^= h << 7; } isink = h) }
KEEP u64 t_running(void *a) { SEE(ff); TIMES(float s = 0; for (int i = 0; i < 4096; i++) { s = s * 0.9f + ff[i]; gg[i] = s; } SEE(gg)) }
KEEP u64 t_bytes(void *a) { const unsigned char *x = (unsigned char *)data; static unsigned char y[16384]; TIMES(for (int i = 0; i < 16384; i++) y[i] = (x[i] >> 1) + 31; SEE(y)) }
KEEP u64 t_swap(void *a) { SEE(uu); TIMES(for (int i = 0; i < 4096; i++) { unsigned t = uu[i]; uu[i] = uu[8191 - i]; uu[8191 - i] = t; __asm__ volatile("" ::: "memory"); }) }
KEEP u64 t_scatter(void *a) { const unsigned *x = (unsigned *)data; SEE(uu); TIMES(unsigned s = 0; for (int i = 0; i < 8192; i++) s += uu[x[i] & 8191]; isink = s) }
KEEP u64 t_random(void *a) { u64 s = 9; SEE(uu); TIMES(for (int i = 0; i < 8192; i++) { s = s * 6364136223846793005ull + 1442695040888963407ull; uu[i] = s >> 33; } SEE(uu)) }
KEEP u64 t_choice(void *a) { u64 s = 88172645463325252ull, n = 0; TIMES(for (int i = 0; i < 4096; i++) { s ^= s << 13; s ^= s >> 7; s ^= s << 17; if (s & 4) __asm__ volatile("eor %0,%0,%1\nadd %0,%0,#1" : "+r"(n) : "r"(s)); } isink = n) }
KEEP u64 x_variance(void *a) { SEE(dd); TIMES(double m = 0, q = 0; for (int i = 0; i < 4096; i++) { double d = dd[i] - m; m += d * 0.01; q += d * (dd[i] - m); } sink = q) }
KEEP u64 x_adler(void *a) { const unsigned char *x = (unsigned char *)data; TIMES(unsigned p = 1, q = 0; for (int i = 0; i < 16384; i++) { p += x[i]; q += p; __asm__ volatile("" : "+r"(q)); } isink = q) }
KEEP u64 x_blur(void *a) { SEE(ff); TIMES(for (int i = 1; i < 4095; i++) gg[i] = (ff[i - 1] + ff[i + 1]) * 0.25f + ff[i] * 0.5f; SEE(gg)) }
KEEP u64 x_distance(void *a) { SEE(dd); TIMES(double s = 0; for (int i = 0; i < 4094; i += 2) { double p = dd[i] - s, q = dd[i + 1] - 0.5; s = p * p * 0.125 + q * q * 0.25; } sink = s) }
KEEP u64 x_clip(void *a) { const int *x = (int *)data; SEE(uu); TIMES(for (int i = 0; i < 8192; i++) uu[i] = x[i] < 1060000000 ? 1060000000 : x[i] > 1068000000 ? 1068000000 : x[i]; SEE(uu)) }
KEEP u64 x_two_tables(void *a) { SEE(table_); const unsigned char *x = (unsigned char *)data; TIMES(unsigned c = 1; for (int i = 0; i < 16384; i += 2) c = c * 31 + table_[x[i]] + table_[x[i + 1] ^ 85]; isink = c) }
KEEP u64 x_sign(void *a) { u64 s = 5, n = 0; TIMES(for (int i = 0; i < 4096; i++) { s = s * 6364136223846793005ull + 1442695040888963407ull; if (s >> 63) __asm__ volatile("add %0,%0,%1\nror %0,%0,#9" : "+r"(n) : "r"(s)); } isink = n) }
typedef struct { const char *name; u64 (*f)(void *); size_t bytes, step; char how; } One;
static const One loops[] = {
  {"e_nop", e_nop}, {"e_wait", e_wait}, {"e_int1", e_int1}, {"e_int", e_int}, {"e_imul", e_imul}, {"e_sdiv", e_sdiv}, {"e_fdiv", e_fdiv}, {"e_fp", e_fp}, {"e_vfp", e_vfp}, {"e_vfma", e_vfma}, {"e_vint", e_vint},
  {"e_load", e_load}, {"e_loadq", e_loadq}, {"e_copy", e_copy}, {"e_copyq", e_copyq}, {"e_taken", e_taken}, {"e_guess", e_guess}, {"e_sure", e_sure},
  {"chase_64K", chase, 64 << 10, 128, 'c'}, {"chase_1M", chase, 1 << 20, 128, 'c'}, {"chase_64M", chase, 64 << 20, 128, 'c'},
  {"read_64K", stream_read, 64 << 10, 0, 's'}, {"read_4M", stream_read, 4 << 20, 0, 's'}, {"read_128M", stream_read, 128 << 20, 0, 's'},
  {"write_64K", stream_write, 64 << 10, 0, 's'}, {"write_4M", stream_write, 4 << 20, 0, 's'}, {"write_128M", stream_write, 128 << 20, 0, 's'}, {"atomic", bump_atomic, 128, 0, 'a'},
  {"t_sum_doubles", t_sum_doubles}, {"t_scale_ints", t_scale_ints}, {"t_table", t_table}, {"t_greatest", t_greatest}, {"t_fir", t_fir}, {"t_mixed_hash", t_mixed_hash}, {"t_running", t_running}, {"t_bytes", t_bytes}, {"t_swap", t_swap}, {"t_scatter", t_scatter}, {"t_random", t_random}, {"t_choice", t_choice},
  {"h_dot", h_dot}, {"h_saxpy", h_saxpy}, {"h_horner", h_horner}, {"h_hash", h_hash}, {"h_histogram", h_histogram}, {"h_sum_ints", h_sum_ints}, {"h_prefix", h_prefix}, {"h_norm", h_norm}, {"h_above", h_above},
  {"x_variance", x_variance}, {"x_adler", x_adler}, {"x_blur", x_blur}, {"x_distance", x_distance}, {"x_clip", x_clip}, {"x_two_tables", x_two_tables}, {"x_sign", x_sign},
  {"chase_2M", chase, 2 << 20, 128, 'c'}, {"chase_32M", chase, 32 << 20, 128, 'c'}, {"read_2M", stream_read, 2 << 20, 0, 's'}, {"read_64M", stream_read, 64 << 20, 0, 's'}};
int main(int c, char **v) {
  if (c < 3) return fprintf(stderr, "joules MS all|NAME [slow]\n"), 64;
  double ms = atof(v[1]); int all = !strcmp(v[2], "all"); slow_ = c > 3;
  u64 r = 88172645463325252ull;
  for (size_t i = 0; i < sizeof data / 4; i++) { r ^= r << 13; r ^= r >> 7; r ^= r << 17; ((float *)data)[i] = 0.5f + (float)(r >> 41) / 8388608.0f; }
  for (int i = 0; i < 8192; i++) { uu[i] = ((unsigned *)data)[i] * 2654435761u; if (i < 256) table_[i] = uu[i] ^ i << 9; if (i < 4096) ff[i] = ((float *)data)[i], dd[i] = ((float *)data)[i + 4096] * 1.000000123; }
  for (size_t i = 0; i < sizeof loops / sizeof *loops; i++) {
    One o = loops[i];
    if (!all && strcmp(v[2], o.name)) continue;
    Block b = {0}; void *p = 0;
    if (o.how == 'c') p = chase_make(o.bytes / o.step, o.step);
    else if (o.how) { b = (Block){aligned_alloc(16384, o.bytes < 16384 ? 16384 : o.bytes), o.bytes}; for (size_t k = 0; k < o.bytes; k += sizeof data) memcpy(b.m + k, data, o.bytes - k < sizeof data ? o.bytes - k : sizeof data); p = o.how == 'a' ? (void *)b.m : &b; }
    ms_ = ms / 2; go("ref", ref, 0, 1);
    ms_ = ms; go(o.name, o.f, &p, 1);
    ms_ = ms / 2; go("ref", ref, 0, 1);
    if (b.m) free(b.m);
  }
  return 0;
}
