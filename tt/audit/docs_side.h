// What the pseudocode in tenstorrent/tt-isa-documentation assumes, as C++: its register file, lanes, flags and odd-sized integers.
#pragma once
#include <bit>
#include <initializer_list>
#include <type_traits>
#include "side.h"
enum { Wormhole = 0, Blackhole = 1, Quasar = 2 };
static constexpr int TTArchitecture = TT_ARCH_VERSION;
template <int N> struct Small {                 // uint4_t, uint28_t...: wraps at N bits, computes as a plain integer
    using T = std::conditional_t<(N > 32), uint64_t, uint32_t>;
    static constexpr uint64_t M = (uint64_t(1) << N) - 1;
    T v = 0;
    Small() = default;
    template <class X> explicit Small(X x) : v(T(uint64_t(x) & M)) {}
    template <class X> Small &operator=(X x) { v = T(uint64_t(x) & M); return *this; }
    operator T() const { return v; }
    template <class X> Small &operator|=(X x) { return *this = Small(v | T(x)); }
    template <class X> Small &operator&=(X x) { return *this = Small(v & T(x)); }
    template <class X> Small &operator^=(X x) { return *this = Small(v ^ T(x)); }
    template <class X> Small &operator+=(X x) { return *this = Small(v + T(x)); }
    template <class X> Small &operator-=(X x) { return *this = Small(v - T(x)); }
};
using uint1_t = Small<1>; using uint2_t = Small<2>; using uint3_t = Small<3>; using uint4_t = Small<4>; using uint5_t = Small<5>;
using uint10_t = Small<10>; using uint12_t = Small<12>; using uint18_t = Small<18>; using uint24_t = Small<24>; using uint25_t = Small<25>;
using uint27_t = Small<27>; using uint28_t = Small<28>; using uint29_t = Small<29>; using uint48_t = Small<48>;
#define BITS(x, hi, lo) ((uint64_t(x) >> (lo)) & ((uint64_t(1) << ((hi) - (lo) + 1)) - 1))
#define SLICE(x, lo, n) ((uint64_t(x) >> (lo)) & ((uint64_t(1) << (n)) - 1))
#define BIT(x, n) (bool((uint64_t(uint32_t(x)) >> (n)) & 1))
template <class T> static bool in(T x, std::initializer_list<int> list) { for (int i : list) if (int(x) == i) return true; return false; }
static int g_said;                              // 2: NonContractualBehavior, 3: Undefined, 4: Unpredictable, 1: Unsupported
static void say(int n) { if (!g_said) g_said = n; }
static void NonContractualBehavior() { say(2); }
static void UndefinedBehavior() { say(3); }
static uint32_t UnpredictableValue() { say(4); return 0xdeadbeef; }
static void UnsupportedFunctionality() { say(1); }
union Cell { uint32_t u32; int32_t i32; };
static Cell LReg[17][32];
static bool LaneFlags[32], UseLaneFlagsForLaneEnable[32];
struct FlagStackEntry { bool LaneFlags; bool UseLaneFlagsForLaneEnable; };
struct FlagStackT {
    FlagStackEntry Entries[8]; uint4_t Ptr;
    bool IsEmpty() { return Ptr == 0; }
    uint32_t Size() { return Ptr; }
    FlagStackEntry Top() { if (Ptr == 0) return {false, false}; return Entries[(Ptr + 7) % 8]; }
    void ReplaceTop(FlagStackEntry e) { Entries[(Ptr + 7) % 8] = e; }
    void Push(FlagStackEntry e) { Entries[Ptr % 8] = e; Ptr += 1; }
    void Pop() { Ptr -= 1; }
};
static FlagStackT FlagStack[32];
union LaneConfigT {
    uint32_t raw;
    struct { uint32_t ENABLE_FP16A_INF : 1, DISABLE_BACKDOOR_LOAD : 1, ENABLE_DEST_INDEX : 1, CAPTURE_DEFAULT_DEST_INDEX : 1, BLOCK_DEST_WR_FROM_SFPU : 1,
             BLOCK_SFPU_RD_FROM_DEST : 1, DEST_RD_COL_EXCHANGE : 1, DEST_WR_COL_EXCHANGE : 1, EXCHANGE_SRCB_SRCC : 1, BLOCK_DEST_MOV : 2, Reserved : 1, ROW_MASK : 4; };
    operator uint32_t() const { return raw; }
    LaneConfigT &operator=(uint32_t v) { raw = v & 0x3ffff; return *this; }
    LaneConfigT &operator|=(uint32_t v) { raw |= v; return *this; }
    LaneConfigT &operator&=(uint32_t v) { raw &= v; return *this; }
    LaneConfigT &operator^=(uint32_t v) { raw ^= v; return *this; }
};
static LaneConfigT LaneConfig[32];
struct LoadMacroConfigT { uint32_t InstructionTemplate[4], Sequence[4], Misc; };
static LoadMacroConfigT LoadMacroConfig[32];
static uint32_t LateWritten[32], LateWrittenNext[32], LutCoefficients[32][2], RingStage[4];
static constexpr bool ScheduledBySFPLOADMACRO = false, Fp32 = false;
struct LaneEnabledT {
    bool operator[](unsigned Lane) const {
        if (BIT(LaneConfig[Lane & 7].ROW_MASK, Lane / 8)) return false;
        return UseLaneFlagsForLaneEnable[Lane] ? LaneFlags[Lane] : true;
    }
};
static LaneEnabledT LaneEnabled;
static uint32_t PRNGState[32];
static uint32_t AdvancePRNG(uint32_t Lane) {    // VectorUnit.md, "PRNG"
    uint32_t State = PRNGState[Lane], Taps = std::popcount(State & 0x80200003u);
    return PRNGState[Lane] = (~Taps << 31) | (State >> 1);
}

// Dst, and the settings SFPLOAD and SFPSTORE read. Everything but Fp32_enabled is at its reset value of 0, so SrcB's format is FP32.
static uint16_t DstBits[1024][16];
static bool DstRowValid[1024];
enum { FP32 = 0, TF32 = 4, BF16 = 5, BFP8 = 6, BFP4 = 7, INT32 = 8, INT16 = 9, BFP2 = 15 };
struct ConfigT { uint32_t ALU_ACC_CTRL_SFPU_Fp32_enabled, ALU_FORMAT_SPEC_REG_SrcB_override, ALU_FORMAT_SPEC_REG_SrcB_val, ALU_FORMAT_SPEC_REG1_SrcB, DEST_REGW_BASE_Base, DEST_SP_BASE_Base; };
struct ThreadConfigT { uint32_t CFG_STATE_ID_StateID, SFPU_DEST_FMT_Enable, SFPU_DEST_FMT_Base, DEST_TARGET_REG_CFG_MATH_Offset, SFPU_STACK_Incr; };
struct RWCsT { uint32_t Dst, Sp; };
static ConfigT Config[2];
static ThreadConfigT ThreadConfig[3];
static RWCsT RWCs[3];
static constexpr int CurrentThread = 1;
static constexpr bool DEST_ACCESS_CFG_remap_addrs = false, DEST_ACCESS_CFG_swizzle_32b = false;
static void ApplyPartialAddrMod(uint32_t) {}
