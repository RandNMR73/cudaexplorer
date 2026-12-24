/* soft.c against this Mac's own processor, bit for bit, on random numbers and on the awkward ones. */
#include <math.h>
#include <stdio.h>
#include <string.h>
#define TEST
#include "../runtime/soft.c"
#undef sqrtf
#undef sqrt
static u64 seed = 88172645463325252ull;
static u64 rnd(void) { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; return seed; }
static const u32 FS[] = {0, 0x80000000, 1, 0x80000001, 0x7fffff, 0x800000, 0x3f800000, 0xbf800000, 0x7f7fffff, 0x7f800000, 0xff800000, 0x7fc00000, 0x4b000000, 0x4f000000, 0xcf000000, 0x5f000000, 0x3f7fffff, 0x34000000};
static const u64 DS[] = {0, 1ull << 63, 1, 0xfffffffffffff, 1ull << 52, 0x3ff0000000000000, 0xbff0000000000000, 0x7fefffffffffffff, 0x7ff0000000000000, 0xfff0000000000000, 0x7ff8000000000000, 0x41dfffffffc00000, 0xc1e0000000000000, 0x43e0000000000000, 0x3810000000000000, 0x47efffffefffffff, 0x3690000000000000};
static long bad;
static float f(u32 x) { float y; memcpy(&y, &x, 4); return y; }
static double d(u64 x) { double y; memcpy(&y, &x, 8); return y; }
static void isf(const char *n, u32 a, u32 b, u32 got, float want) { u32 w; memcpy(&w, &want, 4); if (got != w && !(want != want && f(got) != f(got)) && bad++ < 20) printf("%s %08x %08x: %08x not %08x\n", n, a, b, got, w); }
static void isd(const char *n, u64 a, u64 b, u64 got, double want) { u64 w; memcpy(&w, &want, 8); if (got != w && !(want != want && d(got) != d(got)) && bad++ < 20) printf("%s %016llx %016llx: %016llx not %016llx\n", n, (unsigned long long)a, (unsigned long long)b, (unsigned long long)got, (unsigned long long)w); }
static void isi(const char *n, u64 a, u64 b, u64 got, u64 want) { if (got != want && bad++ < 20) printf("%s %llx %llx: %llx not %llx\n", n, (unsigned long long)a, (unsigned long long)b, (unsigned long long)got, (unsigned long long)want); }
static int say(Num a, Num b, int lt, int eq, int gt) { return order(a, b) == (lt ? -1 : eq ? 0 : gt ? 1 : 2); }
int main(void) {
  for (long i = 0; i < 3000000; i++) {
    u64 x = rnd(), y = rnd();
    if (i % 4 == 0) y = (x & 0xfff0000000000000) ^ (y & 0x803fffffffffffff);               /* near in size, so they cancel */
    u32 a = i % 5 ? (u32)(x >> 16) : FS[x % 18], b = i % 7 ? i % 3 ? (u32)(y >> 16) : (a & 0xff800000) ^ ((u32)y & 0x80ffffff) : FS[y % 18];
    u64 p = i % 5 ? x : DS[x % 17], q = i % 7 ? y : DS[y % 17];
    isf("+", a, b, __addsf3(a, b), f(a) + f(b)); isf("-", a, b, __subsf3(a, b), f(a) - f(b)); isf("*", a, b, __mulsf3(a, b), f(a) * f(b)); isf("/", a, b, __divsf3(a, b), f(a) / f(b));
    isd("+", p, q, __adddf3(p, q), d(p) + d(q)); isd("-", p, q, __subdf3(p, q), d(p) - d(q)); isd("*", p, q, __muldf3(p, q), d(p) * d(q)); isd("/", p, q, __divdf3(p, q), d(p) / d(q));
    isd("widen", a, 0, __extendsfdf2(a), f(a)); isf("narrow", (u32)(p >> 32), (u32)p, __truncdfsf2(p), (float)d(p));
    float s = soft_sqrtf(f(a)); u32 su; memcpy(&su, &s, 4); isf("sqrt", a, 0, su, sqrtf(f(a)));
    double t = soft_sqrt(d(p)); u64 tu; memcpy(&tu, &t, 8); isd("sqrt", p, 0, tu, sqrt(d(p)));
    isf("i32", a, 0, __floatsisf((i32)a), (float)(i32)a); isf("u32", a, 0, __floatunsisf(a), (float)a); isf("i64", x, 0, __floatdisf((i64)x), (float)(i64)x); isf("u64", x, 0, __floatundisf(x), (float)x);
    isd("i64", x, 0, __floatdidf((i64)x), (double)(i64)x); isd("u64", x, 0, __floatundidf(x), (double)x); isd("i32", a, 0, __floatsidf((i32)a), (double)(i32)a);
    isi("to i32", a, 0, (u32)__fixsfsi(a), (u32)(i32)f(a)); isi("to u32", a, 0, __fixunssfsi(a), (u32)f(a)); isi("to i64", p, 0, (u64)__fixdfdi(p), (u64)(i64)d(p)); isi("to u64", p, 0, __fixunsdfdi(p), (u64)d(p));
    isi("compare", a, b, say(F(a), F(b), f(a) < f(b), f(a) == f(b), f(a) > f(b)), 1); isi("compare", p, q, say(D(p), D(q), d(p) < d(q), d(p) == d(q), d(p) > d(q)), 1);
    u64 v = y >> (x & 63), r; if (!v) v = 1;
    isi("mul64", x, y, mul64(x, y), x * y);
    if (i % 8 == 0) { isi("div64", x, v, div64(x, v, &r), x / v); isi("rem64", x, v, r, x % v); isi("sdiv64", x, v, sdiv64((i64)x, (i64)v, &r), (u64)((i64)x / (i64)v)); isi("srem64", x, v, r, (u64)((i64)x % (i64)v)); }
  }
  printf(bad ? "%ld wrong\n" : "all the same\n", bad);
  return bad != 0;
}
