// The state that tenstorrent/tt-isa-documentation's models of the units outside the Vector Unit read and write, as C++.
// units.py writes the settings' names (ConfigBank, ThreadBank) and the models themselves from the pages.
#pragma once
template <int N> struct Small {                 // uint4_t, uint19_t...: wraps at N bits, computes as a plain integer
    using T = std::conditional_t<(N > 32), uint64_t, uint32_t>;
    static constexpr uint64_t M = (uint64_t(1) << N) - 1;
    T v = 0;
    Small() = default;
    template <class X> explicit Small(const X &x) : v(T(uint64_t(x) & M)) {}
    template <class X> Small &operator=(const X &x) { v = T(uint64_t(x) & M); return *this; }
    operator T() const { return v; }
    template <class X> Small &operator|=(const X &x) { return *this = Small(v | T(x)); }
    template <class X> Small &operator&=(const X &x) { return *this = Small(v & T(x)); }
    template <class X> Small &operator^=(const X &x) { return *this = Small(v ^ T(x)); }
    template <class X> Small &operator+=(const X &x) { return *this = Small(v + T(x)); }
    template <class X> Small &operator-=(const X &x) { return *this = Small(v - T(x)); }
};
template <int N> using uint_t = Small<N>;
#define BITS(x, hi, lo) ((uint64_t(x) >> (lo)) & ((uint64_t(1) << ((hi) - (lo) + 1)) - 1))
#define SLICE(x, lo, n) ((uint64_t(x) >> (lo)) & ((uint64_t(1) << (n)) - 1))
#define BIT(x, n) (bool((uint64_t(uint32_t(x)) >> (n)) & 1))
enum { Wormhole = 0, Blackhole = 1, Quasar = 2 };
static constexpr int TTArchitecture = TT_ARCH_VERSION;
enum { FP32 = 0, FP16 = 1, BFP8a = 2, BFP4a = 3, TF32 = 4, BF16 = 5, BFP8 = 6, BFP4 = 7, INT32 = 8, INT16 = 9, FP8 = 10, BFP2a = 11, INT8 = 14, BFP2 = 15 };
template <class T> static bool in(T x, std::initializer_list<int> list) { for (int i : list) if (int(x) == i) return true; return false; }
static uint32_t min(uint32_t a, uint32_t b) { return a < b ? a : b; }

// 1 Unsupported, 2 NonContractual, 3 Undefined, 4 only UnpredictableValue. The last is the weakest: a run whose only doubt is an
// unpredictable value is made twice, with the value 0 and with all ones.
static int g_said;
static uint32_t g_unpredictable;
static void say(int n) { static const int rank[] = {0, 3, 2, 4, 1}; if (rank[n] > rank[g_said]) g_said = n; }
static void NonContractualBehavior() { say(2); }
static void UndefinedBehavior() { say(3); }
static uint32_t UnpredictableValue() { say(4); return g_unpredictable; }
static void UnsupportedFunctionality() { say(1); }
struct Waits {};

static unsigned CurrentThread;
static uint32_t GPRs[3][64];
enum class SrcClient { MatrixUnit, Unpackers };
struct SrcBankT {
    SrcClient AllowedClient;
    uint_t<19> Rows[64][16];
    uint_t<19> *operator[](unsigned r) { if (r > 63) { UndefinedBehavior(); r &= 63; } return Rows[r]; }
};
static SrcBankT SrcA[2], SrcB[2];
static struct { uint_t<1> SrcABank, SrcBBank; bool UsedDst32b; } MatrixUnit;
struct UnpackerT { uint_t<1> SrcBank; bool WroteDst; uint_t<6> SrcRow[3]; uint_t<2> WriteThread; uint_t<4> LastOutDataFormat; };
static UnpackerT Unpackers[2];
static uint_t<4> ImpliedSrcAFmt[2], ImpliedSrcBFmt[2];
static uint16_t DstBits[1024][16];
static bool DstRowValid[1024];
static struct { struct { uint32_t BLOCK_DEST_MOV; } v[8]; auto &operator[](unsigned i) { return v[i & 7]; } } LaneConfig;     // left at its reset value of 0
static struct { uint_t<4> Value, Max; } Semaphores[8];
enum { Nobody = 99 };
static struct { struct { unsigned HeldBy; } v[8]; auto &operator[](unsigned i) { return v[i & 7]; } } Mutex;
static bool WaitingToAcquire(unsigned, unsigned) { return false; }              // one instruction runs at a time here
static bool g_left;                                                             // the model got to something this comparison leaves out
static struct { uint32_t Addr, Value; } Mmio;                                   // the last write STOREREG made
struct MmioWrite { uint32_t a; explicit MmioWrite(uint32_t x) : a(x) {} void operator=(uint32_t v) { Mmio = {a, v}; } };
struct AbsentCounter { operator uint32_t() const { g_left = true; return 0; } template <class X> void operator=(X) { g_left = true; } template <class X> void operator+=(X) { g_left = true; } };
static void SeedPRNGs(uint32_t) { g_left = true; }
static void InvalidateInstructionCaches(uint32_t) {}
template <unsigned A, unsigned S, uint32_t M> struct Setting {                 // Config[i].Name: (word A & M) >> S, read where it stands
    Setting() = default; Setting(const Setting &) = delete;
    operator uint32_t() const { return (((const uint32_t *)this)[A] & M) >> S; }
};
struct Absent { operator uint32_t() const { g_left = true; return 0; } };
struct Value { uint32_t v; operator uint32_t() const { return v; } };
