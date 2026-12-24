/* What a core without the hardware calls instead: floating point, division and 64-bit maths in software, and memcpy.
   Written for the emulator, since Homebrew's LLVM has no such library for these chips. The results are IEEE 754, rounded to nearest
   (embedded/tests compares them with this Mac's processor, bit for bit). The speed is not that of any board's library: libgcc's,
   or the Pico SDK's, which uses the chip's ROM and divider. So the instructions spent in here are counted apart.
   Every number comes and goes as whole-number registers, as these calls do on ARM even when the core has a floating-point unit. */
#include <stdint.h>
typedef uint32_t u32;
typedef uint64_t u64;
typedef int32_t i32;
typedef int64_t i64;
#define WEAK __attribute__((weak, used))

/* ---- whole numbers: nothing here may use *, / or % on 64 bits, or / on 32, or it would call itself */
static u64 wide(u32 a, u32 b) {
  u32 al = a & 0xffff, ah = a >> 16, bl = b & 0xffff, bh = b >> 16, ll = al * bl, m = ah * bl + (ll >> 16), n = al * bh + (m & 0xffff);
  return (u64)(ah * bh + (m >> 16) + (n >> 16)) << 32 | (n << 16 | (ll & 0xffff));
}
static u64 mul64(u64 a, u64 b) { return wide((u32)a, (u32)b) + ((u64)((u32)(a >> 32) * (u32)b + (u32)a * (u32)(b >> 32)) << 32); }
static u32 div32(u32 a, u32 b, u32 *rem) {
  u32 q = 0, r = 0;
  for (int i = 31; i >= 0; i--) { r = r << 1 | (a >> i & 1); if (r >= b) { r -= b; q |= 1u << i; } }
  if (!b) { q = 0; r = a; }
  *rem = r;
  return q;
}
static u64 div64(u64 a, u64 b, u64 *rem) {
  u64 q = 0, r = 0;
  for (int i = 63; i >= 0; i--) { r = r << 1 | (a >> i & 1); if (r >= b) { r -= b; q |= (u64)1 << i; } }
  if (!b) { q = 0; r = a; }
  *rem = r;
  return q;
}
static u64 sdiv64(i64 a, i64 b, u64 *rem) {
  u64 r, q = div64(a < 0 ? -(u64)a : (u64)a, b < 0 ? -(u64)b : (u64)b, &r);
  *rem = a < 0 ? -r : r;
  return (a < 0) != (b < 0) ? -q : q;
}

/* ---- floating point: a number is m / 2^63 * 2^e with m's top bit set */
typedef struct { int s, e, k; u64 m; } Num;
enum { ZERO, NORMAL, INF, NAN_ };
static int top(u64 m) { int n = 0; while (!(m >> 63)) { m <<= 1; n++; } return n; }
static u64 sticky(u64 m, int by) { return by <= 0 ? m : by > 63 ? m != 0 : m >> by | ((m << (64 - by)) != 0); }
static Num get(u64 x, int p, int width) {          /* p: bits in the significand, 24 or 53 */
  const int bits = width - p, bias = (1 << (bits - 1)) - 1, raw = (int)(x >> (p - 1)) & ((1 << bits) - 1);
  u64 f = x & (((u64)1 << (p - 1)) - 1);
  Num n = {(int)(x >> (width - 1)) & 1, raw - bias, NORMAL, (f | (u64)1 << (p - 1)) << (64 - p)};
  if (raw == (1 << bits) - 1) n.k = f ? NAN_ : INF;
  else if (!raw) { if (!f) n.k = ZERO; else { n.m = f; int t = top(f); n.m <<= t; n.e = 1 - bias + 64 - p - t; } }
  return n;
}
static u64 put(Num n, int p, int width) {
  const int bits = width - p, bias = (1 << (bits - 1)) - 1;
  const u64 sign = (u64)n.s << (width - 1), inf = (u64)((1 << bits) - 1) << (p - 1);
  if (n.k == NAN_) return inf | (u64)1 << (p - 2);
  if (n.k == INF) return sign | inf;
  if (n.k == ZERO) return sign;
  int low = 1 - bias - n.e;
  u64 m = low > 0 ? sticky(n.m, low) : n.m, keep = m >> (64 - p), rest = m << p, half = (u64)1 << 63;
  if (rest > half || (rest == half && (keep & 1))) keep++;
  u64 out = low > 0 ? keep : ((u64)(n.e + bias - 1) << (p - 1)) + keep;
  return sign | (out >= inf ? inf : out);
}
static Num add(Num a, Num b) {
  if (a.k == NAN_ || b.k == NAN_ || (a.k == INF && b.k == INF && a.s != b.s)) { a.k = NAN_; return a; }
  if (a.k == INF || b.k == ZERO) { if (a.k == ZERO) a.s &= b.s; return a; }
  if (b.k == INF || a.k == ZERO) return b;
  if (a.e < b.e || (a.e == b.e && a.m < b.m)) { Num t = a; a = b; b = t; }
  u64 x = a.m >> 2, y = sticky(b.m, a.e - b.e + 2);
  a.m = a.s == b.s ? x + y : x - y;
  a.e += 2;
  if (!a.m) { a.k = ZERO; a.s = 0; return a; }
  int t = top(a.m);
  a.m <<= t; a.e -= t;
  return a;
}
static Num mul(Num a, Num b) {
  a.s ^= b.s;
  if (a.k == NAN_ || b.k == NAN_ || (a.k == INF && b.k == ZERO) || (a.k == ZERO && b.k == INF)) { a.k = NAN_; return a; }
  if (a.k != NORMAL || b.k != NORMAL) { a.k = a.k == INF || b.k == INF ? INF : ZERO; return a; }
  u32 ah = (u32)(a.m >> 32), al = (u32)a.m, bh = (u32)(b.m >> 32), bl = (u32)b.m;
  u64 ll = wide(al, bl), lh = wide(al, bh), hl = wide(ah, bl), mid = (ll >> 32) + (u32)lh + (u32)hl;
  a.m = wide(ah, bh) + (lh >> 32) + (hl >> 32) + (mid >> 32);
  int more = (u32)mid || (u32)ll;
  a.e += b.e + 1;
  if (!(a.m >> 63)) { a.m = a.m << 1 | ((u32)mid >> 31); a.e--; more = (u32)mid << 1 || (u32)ll; }
  a.m |= more;
  return a;
}
static Num dvd(Num a, Num b) {
  a.s ^= b.s;
  if (a.k == NAN_ || b.k == NAN_ || (a.k == b.k && a.k != NORMAL)) { a.k = NAN_; return a; }
  if (a.k == INF || b.k == ZERO) { a.k = INF; return a; }
  if (a.k == ZERO || b.k == INF) { a.k = ZERO; return a; }
  u64 r = a.m, q = 0;
  a.e -= b.e;
  if (r < b.m) a.e--; else { r -= b.m; q = 1; }
  for (int i = q ? 63 : 64; i; i--) { int c = (int)(r >> 63); r <<= 1; q <<= 1; if (c || r >= b.m) { r -= b.m; q |= 1; } }
  a.m = q | (r != 0);
  return a;
}
static Num root(Num a) {
  if (a.k == ZERO || (a.k == INF && !a.s)) return a;
  if (a.k == NAN_ || a.s) { a.k = NAN_; return a; }
  u64 rem = 0, out = 0, m = a.e & 1 ? a.m : a.m >> 1, lost = a.e & 1 ? 0 : a.m & 1;
  for (int i = 0; i < 62; i++) {                    /* two bits of the number for each bit of the root */
    rem = rem << 2 | (i < 32 ? m >> 62 : 0); m <<= 2;
    u64 t = out << 2 | 1;
    out <<= 1;
    if (rem >= t) { rem -= t; out |= 1; }
  }
  a.e = (a.e - (a.e & 1)) / 2;
  int t = top(out);
  a.m = out << t | (rem != 0 || lost);
  return a;
}
static int order(Num a, Num b) {                    /* -1, 0, 1, or 2 when they don't compare */
  if (a.k == NAN_ || b.k == NAN_) return 2;
  if (a.k == ZERO && b.k == ZERO) return 0;
  if (a.k == ZERO) return b.s ? 1 : -1;
  if (b.k == ZERO || a.s != b.s) return a.s ? -1 : 1;
  int big = a.k != b.k ? (a.k == INF ? 1 : -1) : a.k == INF ? 0 : a.e != b.e ? (a.e > b.e ? 1 : -1) : a.m == b.m ? 0 : a.m > b.m ? 1 : -1;
  return a.s ? -big : big;
}
static Num whole(u64 x, int s) { Num n = {s, 63, ZERO, x}; if (x) { int t = top(x); n.k = NORMAL; n.m <<= t; n.e -= t; } else n.s = 0; return n; }
static Num from(i64 x) { return whole(x < 0 ? -(u64)x : (u64)x, x < 0); }
static u64 to(Num n, int width, int sign) {         /* towards zero; too large gives the nearest there is, as ARM's own instructions do */
  const u64 most = sign ? ((u64)1 << (width - 1)) - !n.s : width == 64 ? ~(u64)0 : ((u64)1 << width) - 1;
  if (n.k == NAN_ || n.k == ZERO || (n.k == NORMAL && n.e < 0) || (n.s && !sign)) return 0;
  u64 x = n.k == INF || n.e > 63 ? ~(u64)0 : n.m >> (63 - n.e);
  if (x > most) x = most;
  return n.s ? -x : x;
}
#define F(x) get(x, 24, 32)
#define D(x) get(x, 53, 64)
#define PF(n) (u32)put(n, 24, 32)
#define PD(n) put(n, 53, 64)
/* Ordinary 32-bit floats, the usual case, without taking them apart into a Num. Zero, tiny, huge, infinite and NaN go the long way. */
static int plain(u32 a) { u32 e = a >> 23 & 255; return e && e != 255; }
static u32 fmul(u32 a, u32 b) {
  int e = (int)(a >> 23 & 255) + (int)(b >> 23 & 255) - 127;
  if (!plain(a) || !plain(b) || e < 2 || e > 252) return PF(mul(F(a), F(b)));
  u64 m = wide((a | 0x800000) << 8, (b | 0x800000) << 8);
  u32 hi = (u32)(m >> 32), lo = (u32)m;
  if (hi >> 31) e++; else { hi = hi << 1 | lo >> 31; lo <<= 1; }
  u32 keep = hi >> 8, rest = hi << 24 | (lo != 0);
  if (rest > 0x80000000u || (rest == 0x80000000u && (keep & 1))) keep++;
  return ((a ^ b) & 0x80000000u) | (((u32)(e - 1) << 23) + keep);
}
static u32 fadd(u32 a, u32 b) {
  if (!plain(a) || !plain(b)) return PF(add(F(a), F(b)));
  if (a << 1 < b << 1) { u32 t = a; a = b; b = t; }
  int e = a >> 23 & 255, by = e - (int)(b >> 23 & 255);
  u32 x = ((a & 0x7fffff) | 0x800000) << 3, y = ((b & 0x7fffff) | 0x800000) << 3;
  if (by > 26) y = 1; else if (by) y = y >> by | (y << (32 - by) != 0);
  if (((a ^ b) >> 31)) {
    x -= y;
    if (!x) return 0;
    while (!(x >> 26)) { x <<= 1; e--; }
  } else { x += y; if (x >> 27) { x = x >> 1 | (x & 1); e++; } }
  if (e < 1 || e > 253) return PF(add(F(a), F(b)));
  u32 keep = x >> 3, rest = x & 7;
  if (rest > 4 || (rest == 4 && (keep & 1))) keep++;
  return (a & 0x80000000u) | (((u32)(e - 1) << 23) + keep);
}
#define dadd(a, b) PD(add(D(a), D(b)))
#define dmul(a, b) PD(mul(D(a), D(b)))
#define ftop 0x80000000u
#define dtop ((u64)1 << 63)

#ifdef __arm__
#define N(arm, gnu) __aeabi_##arm
#else
#define N(arm, gnu) __##gnu
#endif
#define MATHS(T, G, P, f, sf) \
  WEAK T N(f##add, add##sf##3)(T a, T b) { return f##add(a, b); } \
  WEAK T N(f##sub, sub##sf##3)(T a, T b) { return f##add(a, b ^ f##top); } \
  WEAK T N(f##mul, mul##sf##3)(T a, T b) { return f##mul(a, b); } \
  WEAK T N(f##div, div##sf##3)(T a, T b) { return P(dvd(G(a), G(b))); } \
  WEAK T N(i2##f, floatsi##sf)(i32 a) { return P(from(a)); } \
  WEAK T N(ui2##f, floatunsi##sf)(u32 a) { return P(whole(a, 0)); } \
  WEAK T N(l2##f, floatdi##sf)(i64 a) { return P(from(a)); } \
  WEAK T N(ul2##f, floatundi##sf)(u64 a) { return P(whole(a, 0)); } \
  WEAK i32 N(f##2iz, fix##sf##si)(T a) { return (i32)to(G(a), 32, 1); } \
  WEAK u32 N(f##2uiz, fixuns##sf##si)(T a) { return (u32)to(G(a), 32, 0); } \
  WEAK i64 N(f##2lz, fix##sf##di)(T a) { return (i64)to(G(a), 64, 1); } \
  WEAK u64 N(f##2ulz, fixuns##sf##di)(T a) { return to(G(a), 64, 0); }
MATHS(u32, F, PF, f, sf)
MATHS(u64, D, PD, d, df)
WEAK u64 N(f2d, extendsfdf2)(u32 a) { return PD(F(a)); }
WEAK u32 N(d2f, truncdfsf2)(u64 a) { return PF(D(a)); }

#ifdef __arm__
#define COMPARE(T, G, f) \
  WEAK int __aeabi_##f##cmpeq(T a, T b) { return order(G(a), G(b)) == 0; } \
  WEAK int __aeabi_##f##cmplt(T a, T b) { return order(G(a), G(b)) == -1; } \
  WEAK int __aeabi_##f##cmple(T a, T b) { return order(G(a), G(b)) <= 0; } \
  WEAK int __aeabi_##f##cmpge(T a, T b) { return (order(G(a), G(b)) & ~1) == 0; } \
  WEAK int __aeabi_##f##cmpgt(T a, T b) { return order(G(a), G(b)) == 1; } \
  WEAK int __aeabi_##f##cmpun(T a, T b) { return order(G(a), G(b)) == 2; }
COMPARE(u32, F, f)
COMPARE(u64, D, d)
WEAK u32 __aeabi_uidiv(u32 a, u32 b) { u32 r; return div32(a, b, &r); }
WEAK u64 __aeabi_uidivmod(u32 a, u32 b) { u32 r, q = div32(a, b, &r); return (u64)r << 32 | q; }
WEAK u64 __aeabi_idivmod(i32 a, i32 b) {
  u32 r, q = div32(a < 0 ? -(u32)a : (u32)a, b < 0 ? -(u32)b : (u32)b, &r);
  return (u64)(a < 0 ? -r : r) << 32 | ((a < 0) != (b < 0) ? -q : q);
}
WEAK i32 __aeabi_idiv(i32 a, i32 b) { return (i32)__aeabi_idivmod(a, b); }
WEAK u64 __aeabi_lmul(u64 a, u64 b) { return mul64(a, b); }
WEAK u64 soft_udiv(u64 a, u64 b, u64 *r) { return div64(a, b, r); }
WEAK u64 soft_sdiv(i64 a, i64 b, u64 *r) { return sdiv64(a, b, r); }
/* these two give the quotient in r0 and r1 and the rest in r2 and r3, which C can't say */
#define BOTH(name, by) __asm__(".text\n.weak " name "\n.thumb_func\n" name ":\n push {r4, lr}\n sub sp, #16\n add r4, sp, #8\n str r4, [sp]\n bl " by "\n ldr r2, [sp, #8]\n ldr r3, [sp, #12]\n add sp, #16\n pop {r4, pc}");
BOTH("__aeabi_uldivmod", "soft_udiv")
BOTH("__aeabi_ldivmod", "soft_sdiv")
#define SHIFT(name, S, T, lo, hi) WEAK u64 __aeabi_##name(u64 x, int n) { u32 l = (u32)x, h = (u32)(x >> 32); if (!n) return x; if (n > 31) { lo; } else { hi; } return (u64)h << 32 | l; }
SHIFT(llsl, u32, u32, (h = l << (n - 32), l = 0), (h = h << n | l >> (32 - n), l <<= n))
SHIFT(llsr, u32, u32, (l = h >> (n - 32), h = 0), (l = l >> n | h << (32 - n), h >>= n))
SHIFT(lasr, u32, u32, (l = (u32)((i32)h >> (n - 32)), h = (u32)((i32)h >> 31)), (l = l >> n | h << (32 - n), h = (u32)((i32)h >> n)))
#elif defined(__riscv)
#define COMPARE(T, G, sf) \
  WEAK int __eq##sf##2(T a, T b) { return order(G(a), G(b)); } \
  WEAK int __ne##sf##2(T a, T b) { return order(G(a), G(b)); } \
  WEAK int __lt##sf##2(T a, T b) { return order(G(a), G(b)); } \
  WEAK int __le##sf##2(T a, T b) { return order(G(a), G(b)); } \
  WEAK int __gt##sf##2(T a, T b) { int o = order(G(a), G(b)); return o == 2 ? -2 : o; } \
  WEAK int __ge##sf##2(T a, T b) { int o = order(G(a), G(b)); return o == 2 ? -2 : o; } \
  WEAK int __unord##sf##2(T a, T b) { return order(G(a), G(b)) == 2; }
COMPARE(u32, F, sf)
COMPARE(u64, D, df)
WEAK u64 __muldi3(u64 a, u64 b) { return mul64(a, b); }
WEAK u64 __udivdi3(u64 a, u64 b) { u64 r; return div64(a, b, &r); }
WEAK u64 __umoddi3(u64 a, u64 b) { u64 r; div64(a, b, &r); return r; }
WEAK u64 __divdi3(i64 a, i64 b) { u64 r; return sdiv64(a, b, &r); }
WEAK u64 __moddi3(i64 a, i64 b) { u64 r; sdiv64(a, b, &r); return r; }
#endif

#ifdef TEST
#define sqrtf soft_sqrtf
#define sqrt soft_sqrt
#endif
WEAK float sqrtf(float x) { union { float f; u32 u; } v = {x}; v.u = PF(root(F(v.u))); return v.f; }
WEAK double sqrt(double x) { union { double f; u64 u; } v = {x}; v.u = PD(root(D(v.u))); return v.f; }

#ifndef TEST
typedef __SIZE_TYPE__ size;
WEAK void *memcpy(void *to_, const void *from_, size n) {
  char *d = to_; const char *s = from_;
  if (!(((size)d | (size)s) & 3)) for (; n >= 4; n -= 4, d += 4, s += 4) *(u32 *)d = *(const u32 *)s;
  while (n--) *d++ = *s++;
  return to_;
}
WEAK void *memmove(void *to_, const void *from_, size n) {
  char *d = to_; const char *s = from_;
  if (d < s) while (n--) *d++ = *s++; else while (n--) d[n] = s[n];
  return to_;
}
WEAK void *memset(void *to_, int c, size n) { char *d = to_; while (n--) *d++ = (char)c; return to_; }
WEAK int memcmp(const void *a, const void *b, size n) {
  const unsigned char *x = a, *y = b;
  for (; n--; x++, y++) if (*x != *y) return *x - *y;
  return 0;
}
WEAK size strlen(const char *s) { size n = 0; while (s[n]) n++; return n; }
WEAK int strcmp(const char *a, const char *b) { while (*a && *a == *b) a++, b++; return (unsigned char)*a - (unsigned char)*b; }
WEAK int strncmp(const char *a, const char *b, size n) { for (; n && *a && *a == *b; n--) a++, b++; return n ? (unsigned char)*a - (unsigned char)*b : 0; }
WEAK char *strcpy(char *d, const char *s) { char *at = d; while ((*at++ = *s++)) {} return d; }
WEAK char *strncpy(char *d, const char *s, size n) { size i = 0; for (; i < n && s[i]; i++) d[i] = s[i]; for (; i < n; i++) d[i] = 0; return d; }
WEAK char *strcat(char *d, const char *s) { strcpy(d + strlen(d), s); return d; }
WEAK char *strchr(const char *s, int c) { for (; *s != (char)c; s++) if (!*s) return 0; return (char *)s; }
WEAK void *memchr(const void *p, int c, size n) { for (const char *s = p; n--; s++) if (*s == (char)c) return (void *)s; return 0; }
#ifdef __arm__
#define SAME(name, args, call) WEAK void name args { call; } WEAK void name##4 args { call; } WEAK void name##8 args { call; }
SAME(__aeabi_memcpy, (void *d, const void *s, size n), memcpy(d, s, n))
SAME(__aeabi_memmove, (void *d, const void *s, size n), memmove(d, s, n))
SAME(__aeabi_memset, (void *d, size n, int c), memset(d, c, n))
SAME(__aeabi_memclr, (void *d, size n), memset(d, 0, n))
#endif
#endif
