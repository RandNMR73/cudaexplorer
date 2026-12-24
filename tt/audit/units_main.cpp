// Runs the instructions outside the Vector Unit on the docs' models and on ttsim's own tensix.cpp from the same random state, and
// compares everything ttsim keeps for a Tensix coprocessor afterwards, so a change the docs don't describe counts as a difference.
#include "common.h"
#include <bit>
#include <csetjmp>
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include <initializer_list>
#include <map>
#include <string>
#include <type_traits>
#include "sim.h"
static struct { uint32_t addr, value; } g_mmio;                 // what STOREREG hands to the tile
[[nodiscard]] static bool seen_mmio_wr32(char, uint32_t, uint32_t, uint64_t addr, uint32_t data) { g_mmio = {uint32_t(addr), data}; return true; }
#define tile_mmio_wr32 seen_mmio_wr32
#include "tensix.cpp"

static char g_why[400];
static bool g_quiet;
static jmp_buf g_back;                                          // parts of ttsim are built without exceptions
template <class F> static bool runs(F f) { if (setjmp(g_back)) return false; f(); return true; }
[[noreturn]] void ttsim_error(TTSimErrorCategory category, const char *func, const char *fmt, ...) {
    if (!g_quiet) {
        int n = snprintf(g_why, sizeof g_why, "%s: %s: ", ttsim_error_category_name(category), func);
        if (fmt) { va_list ap; va_start(ap, fmt); vsnprintf(g_why + n, sizeof g_why - n, fmt, ap); va_end(ap); }
        for (char *c = g_why; *c; c++) if (*c == '\n' || *c == '\t' || *c == '|') *c = ' ';
    }
    longjmp(g_back, 1);
}
#include "units_model.inc"
#include "units_words.inc"      // stored(): how ttsim keeps each settings word, read without its own masks

struct Field { const char *name; int lo, width; };
struct Test {
    const char *op; uint32_t fixed, mask, align; void (*docs)(uint32_t); bool (*sim)(TensixState *, uint32_t, uint32_t);
    const docs::Knob *knobs; int knob_count; const char *unit; int field_count; Field fields[6];
};
static const Test tests[] = {
#include "units_rows.inc"
};

static uint64_t g_seed;
static uint32_t rnd() { g_seed ^= g_seed << 13; g_seed ^= g_seed >> 7; g_seed ^= g_seed << 17; return uint32_t(g_seed >> 21); }
static bool odds(int n, int of = 64) { return int(rnd() % of) < n; }
static uint32_t word32() {
    static const uint32_t edge[] = {0, 1, 0xffffffff, 0x80000000, 0x7fffffff, 0xffff, 0x10000, 0xffff0000, 0x8000, 0x7fff, 0xfffffffe, 0x00ff00ff};
    return odds(16) ? edge[rnd() % 12] : odds(16) ? rnd() & 0xffff : rnd();
}

using namespace docs;
template <class F> static void every(F f) {
    f(GPRs); f(SrcA); f(SrcB); f(MatrixUnit); f(Unpackers); f(ImpliedSrcAFmt); f(ImpliedSrcBFmt); f(DstBits); f(DstRowValid); f(Semaphores); f(Mutex); f(RWCs); f(ADCs);
    f(Config); f(ThreadConfig); f(WaitGate); f(Mmio);
}
static char g_saved[2][400000];
static void save(int k) { char *p = g_saved[k]; every([&](auto &x) { memcpy(p, (void *)&x, sizeof x); p += sizeof x; }); }
static void restore(int k) { char *p = g_saved[k]; every([&](auto &x) { memcpy((void *)&x, p, sizeof x); p += sizeof x; }); }

// The docs' state as ttsim holds it. Settings go in through ttsim's own writes, which refuse what ttsim doesn't have.
static TensixState g_reset;
static uint32_t cell(uint32_t x) { return (x >> 18 & 1) << 31 | (x & 0xff) << 23 | (x >> 8 & 0x3ff) << 13; }
static void put(TensixState &s) {
    memcpy((void *)&s, (void *)&g_reset, sizeof s);
    clear_tile_words();
    memcpy(s.dma_regs, GPRs, sizeof GPRs);
    for (int b = 0; b < 2; b++) for (int r = 0; r < 64; r++) for (int c = 0; c < 16; c++) { s.src_a[b][r][c] = cell(SrcA[b].Rows[r][c]); s.src_b[b][r][c] = cell(SrcB[b].Rows[r][c]); }
    s.src_a_valid = s.src_b_valid = 0;
    for (int b = 0; b < 2; b++) {
        s.src_a_valid |= (SrcA[b].AllowedClient == SrcClient::MatrixUnit) << b; s.src_b_valid |= (SrcB[b].AllowedClient == SrcClient::MatrixUnit) << b;
#if TT_ARCH_VERSION >= 1
        s.src_a_format[b] = ImpliedSrcAFmt[b]; s.src_b_format[b] = ImpliedSrcBFmt[b];
#endif
    }
    s.src_a_matrix_bank = MatrixUnit.SrcABank; s.src_b_matrix_bank = MatrixUnit.SrcBBank;
    s.src_a_unpack_bank = Unpackers[0].SrcBank; s.src_b_unpack_bank = Unpackers[1].SrcBank; s.src_a_wr_to_dst = Unpackers[0].WroteDst;
    memcpy(s.dst, DstBits, sizeof DstBits); memcpy(s.dst_row_valid, DstRowValid, sizeof DstRowValid);
    for (int t = 0; t < 3; t++) {
        auto &w = WaitGate[t].LatchedWaitInstruction;
        if (w.Opcode == NOP) continue;
        s.wait_block[t] = w.BlockMask; s.wait_sems[t] = w.SemaphoreMask;
#if TT_ARCH_VERSION == 0
        s.wait_sem_cond[t] = w.Opcode == SEMWAIT ? uint32_t(w.ConditionMask) : 0;
#endif
    }
    for (int i = 0; i < 8; i++) { s.sem[i] = Semaphores[i].Value; s.sem_max[i] = Semaphores[i].Max; }
    for (size_t i = 0; i < std::size(s.mutex); i++) s.mutex[i] = Mutex[i].HeldBy == Nobody ? 0 : Mutex[i].HeldBy + 1;
    for (int t = 0; t < 3; t++) {
        auto &r = RWCs[t];
        s.src_a_rwc[t] = r.SrcA; s.src_a_rwc_cr[t] = r.SrcA_Cr; s.src_b_rwc[t] = r.SrcB; s.src_b_rwc_cr[t] = r.SrcB_Cr; s.dst_rwc[t] = r.Dst; s.dst_rwc_cr[t] = r.Dst_Cr; s.fidelity[t] = r.FidelityPhase;
#if TT_ARCH_VERSION == 0
        s.bias[t] = r.ExtraAddrModBit;
#endif
        for (int u = 0; u < 3; u++) {
            auto &a = u < 2 ? ADCs[t].Unpacker[u] : ADCs[t].Packers; auto &q = s.addr_ctrl[t][u];
            q = {a.Channel[0].X, a.Channel[0].Y, a.Channel[0].Z, a.Channel[0].W, a.Channel[1].X, a.Channel[1].Y, a.Channel[1].Z, a.Channel[1].W,
                 a.Channel[0].X_Cr, a.Channel[0].Y_Cr, a.Channel[0].Z_Cr, a.Channel[0].W_Cr, a.Channel[1].X_Cr, a.Channel[1].Y_Cr, a.Channel[1].Z_Cr, a.Channel[1].W_Cr};
        }
        for (uint32_t w = 0; w < std::size(ThreadConfig[t].raw); w++) if (ThreadConfig[t].raw[w]) tensix_decode_setc16(&s, t, 0xB2000000 | w << 16 | ThreadConfig[t].raw[w]);
    }
    for (uint32_t w = 0; w < std::size(Config[0].raw); w++) for (int b = 0; b < (w < GLOBAL_WORDS ? 2 : 1); b++) if (Config[b].raw[w]) tensix_cfg_wr32(&s, b, 4 * w, Config[b].raw[w]);
}
static void drop_bookkeeping(TensixState &s, bool wait) {        // what ttsim keeps to catch missing waits, which the docs have no state for
    memset(s.src_waited, 0, sizeof s.src_waited); memset(s.src_unpacked, 0, sizeof s.src_unpacked); memset(s.src_moved, 0, sizeof s.src_moved);
    if (wait) return;                                            // STALLWAIT and SEMWAIT: these are the wait they latch
    memset(s.wait_block, 0, sizeof s.wait_block); memset(s.wait_sems, 0, sizeof s.wait_sems);
#if TT_ARCH_VERSION == 0
    memset(s.wait_sem_cond, 0, sizeof s.wait_sem_cond);
#endif
}
static std::string place(const TensixState &s, size_t at) {
#define PART(f) if (at >= offsetof(TensixState, f) && at < offsetof(TensixState, f) + sizeof s.f) { size_t n = (at - offsetof(TensixState, f)) / sizeof(std::remove_all_extents_t<decltype(s.f)>); char t[90]; \
    if (at >= offsetof(TensixState, src_a) && at < offsetof(TensixState, dst_row_valid)) snprintf(t, sizeof t, #f " bank %zu row %zu column %zu", n / 1024, n / 16 % (sizeof s.f == sizeof s.dst ? 1024 : 64), n % 16); else snprintf(t, sizeof t, #f "[%zu]", n); return t; }
    PART(dst) PART(dst_row_valid) PART(src_a) PART(src_b) PART(dma_regs) PART(src_a_valid) PART(src_b_valid) PART(src_a_matrix_bank) PART(src_b_matrix_bank) PART(src_a_unpack_bank) PART(src_b_unpack_bank)
    PART(src_a_rwc) PART(src_a_rwc_cr) PART(src_b_rwc) PART(src_b_rwc_cr) PART(dst_rwc) PART(dst_rwc_cr) PART(bias) PART(fidelity) PART(sem) PART(sem_max) PART(mutex)
#undef PART
    if (at >= offsetof(TensixState, addr_ctrl) && at < offsetof(TensixState, addr_ctrl) + sizeof s.addr_ctrl) { size_t n = (at - offsetof(TensixState, addr_ctrl)) / 4; return "addr_ctrl thread " + std::to_string(n / 48) + " unit " + std::to_string(n / 16 % 3) + " counter " + std::to_string(n % 16); }
    if (at >= offsetof(TensixState, config)) return "config byte " + std::to_string(at - offsetof(TensixState, config));
    if (at >= offsetof(TensixState, thread)) return "thread settings byte " + std::to_string(at - offsetof(TensixState, thread));
    return "byte " + std::to_string(at);
}

// ------------------------------------------------------------ random states
static int g_class;                                             // what the datums are: 0 five-bit exponents, 1 eight-bit ones, 2 TF32, 3 INT8
static bool g_tame, g_aligned;
static int g_only = -1, g_format;                               // one class of datum only (the third argument); the format both sources mostly share
static uint32_t format() {
    static const int f16[] = {FP16, FP16, FP16, FP8, FP8, BFP8a, BFP4a, BFP2a}, b16[] = {BF16, BF16, FP32, BFP8, BFP4, BFP2, INT32, INT16};
    if (odds(6)) return rnd() & 15;
    if (g_format >= 0 && odds(56)) return g_format;
    return g_class == 0 ? f16[rnd() % 8] : g_class == 1 ? b16[rnd() % 8] : g_class == 2 ? int(TF32) : int(INT8);
}
static uint32_t src_datum() {
    if (!g_tame) return rnd() & 0x7ffff;
    if (odds(1)) return rnd() & (g_class == 0 || g_class == 3 ? 0x7ff1f : 0x7ffff);      // ttsim refuses the whole instruction for one five-bit exponent above 31
    uint32_t sign = (rnd() & 1) << 18, man = odds(12) ? (odds(32) ? 0 : 0x3ff) : odds(24) ? rnd() & 0x3f8 : rnd() & 0x3ff;
    if (odds(4)) return odds(32) ? 0 : sign;
    if (g_class == 0) return sign | man << 8 | (odds(4) ? rnd() & 31 : 8 + rnd() % 14);
    if (g_class == 3) return sign | (odds(56) ? man & 0xff : man) << 8 | 16;
    return sign | man << 8 | (odds(3) ? rnd() & 0xff : 118 + rnd() % 18);
}
static uint16_t dst_datum() {
    if (!g_tame || odds(8)) return rnd();
    if (odds(6)) return odds(32) ? 0 : 0x8000;
    if (g_class == 0) return (rnd() & 0xffe0) | (odds(4) ? rnd() & 31 : 8 + rnd() % 14);
    if (g_class == 3) return odds(48) ? rnd() & 0x8000 : rnd();
    return (rnd() & 0xff00) | (odds(3) ? rnd() & 0xff : 118 + rnd() % 20);
}
static uint32_t settings_value(uint32_t w) {                     // mostly what the word has fields for, often only a few bits of it
    uint32_t v = word32();
    if (odds(32)) v &= rnd() & rnd();
    if (odds(16)) v = 1u << (rnd() & 31);
    return w < std::size(ConfigBankKeeps) && !odds(3) ? v & ConfigBankKeeps[w] : v;
}
static void randomise(const Test &t, uint32_t &word) {
    bool sync = !strcmp(t.unit, "Sync") || !strcmp(t.unit, "Unpackers"), settings = !strcmp(t.unit, "Settings") || !strcmp(t.op, "REG2FLOP");
    CurrentThread = rnd() % 3;
    static const int classes[] = {0, 0, 1, 1, 1, 2, 3, 3};
    g_class = classes[rnd() % 8]; if (!strcmp(t.op, "GMPOOL") && odds(56)) g_class = 1 + rnd() % 2; if (g_only >= 0) g_class = g_only;
    g_format = -1; g_format = odds(48) ? int(format()) : -1;
    g_tame = !odds(6); g_aligned = odds(48);
    if (g_aligned) word &= ~t.align;
    for (auto &t_ : GPRs) for (auto &x : t_) x = word32();
    uint32_t one = g_class == 0 ? 15 : g_class == 3 ? 16 | 1 << 8 : 127;
    bool ones = !strcmp(t.op, "GMPOOL") && odds(52);
    for (int b = 0; b < 2; b++) {
        SrcA[b].AllowedClient = odds(60) ? SrcClient::MatrixUnit : SrcClient::Unpackers; SrcB[b].AllowedClient = odds(60) ? SrcClient::MatrixUnit : SrcClient::Unpackers;
        if (sync && odds(32)) { SrcA[b].AllowedClient = SrcClient::Unpackers; SrcB[b].AllowedClient = SrcClient::Unpackers; }
        for (int r = 0; r < 64; r++) for (int c = 0; c < 16; c++) { SrcA[b].Rows[r][c] = src_datum(); SrcB[b].Rows[r][c] = ones ? one : src_datum(); }
        ImpliedSrcAFmt[b] = format(); ImpliedSrcBFmt[b] = format();
        Unpackers[b].SrcBank = rnd(); Unpackers[b].WroteDst = odds(4); Unpackers[b].WriteThread = rnd() % 3; Unpackers[b].LastOutDataFormat = rnd();
        for (auto &x : Unpackers[b].SrcRow) x = rnd();
    }
    MatrixUnit.SrcABank = rnd(); MatrixUnit.SrcBBank = rnd(); MatrixUnit.UsedDst32b = false;
    for (auto &r : DstBits) for (auto &x : r) x = dst_datum();
    bool all = odds(40);
    for (bool &v : DstRowValid) v = all || !odds(16);
    for (auto &s : Semaphores) { s.Max = odds(16) ? 15 : rnd(); s.Value = odds(56) ? rnd() % (s.Max + 1) : rnd(); }
    for (int i = 0; i < 8; i++) Mutex[i].HeldBy = i != 1 && i < int(std::size(g_reset.mutex)) && odds(40) ? rnd() % 3 : unsigned(Nobody);
    for (auto &r : RWCs) {
        uint32_t keep = g_aligned ? ~7u : ~0u;
        r.SrcA = rnd() & (g_aligned && odds(48) ? ~15u : keep); r.SrcA_Cr = rnd() & keep; r.SrcB = rnd() & keep; r.SrcB_Cr = rnd() & keep; r.Dst = rnd() & keep; r.Dst_Cr = rnd() & keep; r.FidelityPhase = odds(32) ? 0 : rnd();
#if TT_ARCH_VERSION == 0
        r.ExtraAddrModBit = odds(16);
#else
        r.Sp = rnd();
#endif
    }
    for (auto &a : ADCs) for (int u = 0; u < 3; u++) for (auto &c : (u < 2 ? a.Unpacker[u] : a.Packers).Channel) {
        c.X = rnd(); c.X_Cr = rnd(); c.Y = rnd(); c.Y_Cr = rnd(); c.Z = rnd(); c.Z_Cr = rnd(); c.W = rnd(); c.W_Cr = rnd();
    }
    for (auto &w : WaitGate) w.LatchedWaitInstruction = {};
    Mmio = {}; g_mmio = {};
    memset((void *)Config, 0, sizeof Config); memset((void *)ThreadConfig, 0, sizeof ThreadConfig);
    for (int k = 0; k < t.knob_count; k++) {
        const docs::Knob &n = t.knobs[k];
        for (int copy = 0; copy < (n.thread ? 3 : 2); copy++) {
            uint32_t v = odds(n.often) ? rnd() : 0;
            if (n.kind == 1) v = format();
            if (n.kind == 2) v = g_class == 3 ? !odds(6) : odds(2);
            if (n.kind == 3 && g_aligned) v &= ~7u;
            if (n.kind == 4) v = TT_ARCH_VERSION ? odds(1) : odds(12);
            uint32_t &raw = n.thread ? ThreadConfig[copy].raw[n.word] : Config[copy].raw[n.word];
            raw |= v << n.shift & n.mask;
            if (!n.thread && n.word >= GLOBAL_WORDS) { Config[1].raw[n.word] = raw; break; }
        }
    }
    if (settings) {                                             // the word it works on holds something, where ttsim has that word
        uint32_t at = !strcmp(t.op, "SETC16") ? 0 : !strcmp(t.op, "WRCFG") || !strcmp(t.op, "RDCFG") ? word & 0x7ff : !strcmp(t.op, "REG2FLOP") ? THCON_WORDS + (word >> 6 & 0x7f) : word & 0xff;
        for (uint32_t i = 0; i < 4; i++) {
            uint32_t w = i == 0 ? at : (at & ~3u) + i;
            if (w >= std::size(Config[0].raw)) continue;
            for (int b = 0; b < 2; b++) {
                uint32_t v = settings_value(w) & ConfigBankKeeps[w];
                static TensixState scratch; g_quiet = true;
                memcpy((void *)&scratch, (void *)&g_reset, sizeof scratch);
                if (runs([&] { tensix_cfg_wr32(&scratch, 0, 4 * w, v); })) { if (w >= GLOBAL_WORDS) Config[0].raw[w] = Config[1].raw[w] = v; else Config[b].raw[w] = v; }
                g_quiet = false;
            }
            uint32_t gpr = !strcmp(t.op, "WRCFG") ? word >> 16 & 63 : word & 63;
            if (strcmp(t.op, "RDCFG") && strncmp(t.op, "RMW", 3)) GPRs[CurrentThread][i == 0 ? gpr : (gpr & ~3u) + i] = settings_value(w);
        }
    }
}
static uint32_t settle(const Test &t, uint32_t word) {           // most settings words name a register that exists, and bits it keeps
    uint32_t size = std::size(ConfigBankKeeps), w = rnd() % size;
    if (odds(3)) return word;
    if (!strcmp(t.op, "SETC16")) { w = rnd() % std::size(ThreadBankKeeps); return (word & 0xff000000) | w << 16 | (word & 0xffff & (odds(2) ? ~0u : ThreadBankKeeps[w])); }
    if (!strcmp(t.op, "WRCFG") || !strcmp(t.op, "RDCFG")) return (word & ~0x7ffu) | ((word >> 15 & 1) && !strcmp(t.op, "WRCFG") ? w & ~3u : w);
    if (!strcmp(t.op, "REG2FLOP")) return (word & ~(0x7fu << 6)) | rnd() % (GLOBAL_WORDS - THCON_WORDS) << 6;
    if (!strncmp(t.op, "RMWCIB", 6)) { uint32_t keep = ConfigBankKeeps[w] >> 8 * (t.op[6] - '0') & 0xff; return (word & 0xffff0000) | (word >> 8 & keep) << 8 | w; }
    if (!strcmp(t.op, "CFGSHIFTMASK")) return odds(56) ? (word & ~0xffcffu) | 31u << 15 | w : (word & ~0xffu) | w;       // the one form with a defined result
    if (!strncmp(t.op, "SEM", 3)) return odds(48) ? (word & ~(0xffu << 2)) | 4u << rnd() % 8 : word;
    if (!strcmp(t.op, "STALLWAIT")) return odds(48) ? (word & (0xff000000 | 0x1ffu << 15)) | 1u << (odds(48) ? TT_ARCH_VERSION ? 5 + rnd() % 4 : 8 + rnd() % 4 : rnd() % (TT_ARCH_VERSION ? 13 : 15)) | (word & 0x7fff & rnd() & rnd()) : word;
    if (!strcmp(t.op, "STOREREG")) return odds(56) ? (word & ~0x3ffffu) | (0x10000 + rnd() % 0x10000) : word;
    if (!strcmp(t.op, "UNPACR_NOP") && TT_ARCH_VERSION && !odds(4)) return word & ~0x003f70c0u;
    if (!strncmp(t.op, "AT", 2)) return (word & 0xffff0000) | rnd() % 9;
    return word;
}

struct Tally { long bias = 0, runs = 0, same = 0, waited = 0, differ = 0, refused = 0, open = 0, both = 0; std::map<std::string, std::pair<long, std::string>> why; std::string first, unheld; };

int main(int argc, char **argv) {
    int trials = argc > 1 ? atoi(argv[1]) : 400;
    const char *only = argc > 2 ? argv[2] : "";
    if (argc > 3) g_only = atoi(argv[3]);
    g_chip = (decltype(g_chip))calloc(1, sizeof *g_chip);
    static TensixState start, ran, want[2];
    tensix_init(&g_reset, 0, 0);
    for (const Test &t : tests) {
        if (*only && strcmp(only, t.op)) continue;
        int bits = 0;
        for (int i = 0; i < t.field_count; i++) bits += t.fields[i].width;
        for (uint32_t mode = 0; mode < 1u << bits; mode++) {
            g_seed = 0x9e3779b97f4a7c15ull;
            for (const char *c = t.op; *c; c++) g_seed = (g_seed ^ *c) * 0x100000001b3ull;
            g_seed ^= uint64_t(mode + 1) << 40;
            for (int i = 0; i < 20; i++) rnd();
            Tally y; std::string key;
            uint32_t set = 0, at = mode;
            for (int i = 0; i < t.field_count; i++) {
                uint32_t v = at & ((1 << t.fields[i].width) - 1); at >>= t.fields[i].width; set |= v << t.fields[i].lo;
                key += (i ? " " : "") + std::string(t.fields[i].name) + "=" + std::to_string(v);
            }
            uint32_t chosen = 0;
            for (int i = 0; i < t.field_count; i++) chosen |= ((1u << t.fields[i].width) - 1) << t.fields[i].lo;
            for (int k = 0; k < trials; k++) {
                uint32_t word = settle(t, t.fixed | (rnd() ^ rnd() << 11) & t.mask & ~chosen | set);
                randomise(t, word);
                word = (word & ~chosen) | set;
                y.runs++;
                if (!runs([] { put(start); })) { y.refused++; auto &w = y.why["the setting: " + std::string(g_why).substr(0, 60)]; w.first++; if (w.second.empty()) w.second = std::string("[a setting] ") + g_why; continue; }
                save(0);
                bool waits = false; int said = 0;
                for (int pass = 0; pass < 2; pass++) {           // the second only where the docs call a value unpredictable
                    restore(0); g_said = 0; g_left = false; g_unpredictable = pass ? ~0u : 0; waits = false;
                    try { t.docs(word); } catch (Waits) { waits = true; }
                    said = g_said;
                    if (said && said != 4) break;
                    g_quiet = true; bool held;
                    TensixState &goal = want[pass];
                    held = runs([&] { put(goal); });
                    g_quiet = false;
                    if (!held) { said = said ? said : -1; break; }
                    if (said != 4) { memcpy((void *)&want[1], (void *)&want[0], sizeof want[0]); break; }
                }
                static bool went; went = false;
                save(1); restore(0); runs([] { put(ran); }); restore(1);         // again, for the settings ttsim keeps outside this state
                bool refused = !runs([&] { went = t.sim(&ran, CurrentThread, word); });
                if (refused) {
                    if (said > 0 && said != 4) { y.both++; continue; }
                    y.refused++;
                    std::string plain; for (const char *c = g_why; *c; c++) if (!isxdigit(*c) || isalpha(*c)) plain += *c;
                    auto &w = y.why[plain]; w.first++; if (w.second.empty()) w.second = g_why;
                    continue;
                }
                if (said > 0 && said != 4) { y.open++; continue; }
                if (g_left) { y.open++; continue; }
                char text[420]; text[0] = 0;
                if (said == -1) snprintf(text, sizeof text, "ttsim ran it, but can't hold the docs' result");
                else if (went == waits) snprintf(text, sizeof text, "the docs %s, ttsim %s", waits ? "wait" : "go on", went ? "goes on" : "waits");
                if (!text[0]) {
                    bool wait = strstr(t.op, "WAIT");
#if TT_ARCH_VERSION == 1
                    // Counted on its own: ttsim flips a bit for ADDR_MOD_BIAS's BiasIncr that RWCs.md says only Wormhole has
                    if (ran.bias[CurrentThread] == 1) { y.bias++; ran.bias[CurrentThread] = 0; }
#endif
                    drop_bookkeeping(ran, wait); drop_bookkeeping(want[0], wait); drop_bookkeeping(want[1], wait);
                    const uint8_t *r = (const uint8_t *)&ran, *w0 = (const uint8_t *)&want[0], *w1 = (const uint8_t *)&want[1];
                    if (memcmp(r, w0, sizeof ran)) for (size_t i = 0; i < sizeof ran; i++) if (r[i] != w0[i] && r[i] != w1[i]) {
                        size_t j = i & ~size_t(3); uint32_t x, z, o; memcpy(&x, w0 + j, 4); memcpy(&z, r + j, 4); memcpy(&o, (uint8_t *)&start + j, 4);
                        snprintf(text, sizeof text, "%s: the word there is %08x in the docs, %08x in ttsim, %08x before", place(ran, i).c_str(), x, z, o); break;
                    }
                    for (uint32_t w = 0; w < std::size(Config[0].raw) && !text[0]; w++) for (int b = 0; b < 2; b++) {
                        uint32_t v; if (stored(ran, b, w, v) && v != Config[b].raw[w]) snprintf(text, sizeof text, "settings word %u of bank %d is %08x in the docs, %08x in ttsim", w, b, Config[b].raw[w], v);
                    }
                    for (int q = 0; q < 3 && !text[0]; q++) for (uint32_t w = 0; w < std::size(ThreadConfig[0].raw); w++) {
                        uint32_t v; if (stored_thread(ran, q, w, v) && v != ThreadConfig[q].raw[w]) snprintf(text, sizeof text, "thread %d's settings word %u is %04x in the docs, %04x in ttsim", q, w, ThreadConfig[q].raw[w], v);
                    }
                }
                if (!text[0] && memcmp(&Mmio, &g_mmio, sizeof Mmio)) snprintf(text, sizeof text, "the write is %08x to %08x in the docs, %08x to %08x in ttsim", Mmio.Value, Mmio.Addr, g_mmio.value, g_mmio.addr);
                if (!text[0] && !strcmp(t.op, "STALLWAIT")) for (uint8_t code : Listed) {
                    uint32_t block = odds(8) ? 0x1ff : odds(32) ? 1u << rnd() % 9 : 1 + rnd() % 0x1ff;       // 0 is never latched
                    bool hold = block == 0x1ff || (BlockMaskBits(code) & block) != 0;
                    if (hold != block_mask_holds(block, uint32_t(code) << 24)) { snprintf(text, sizeof text, "a block mask of %03x %s opcode %02x in the docs, not in ttsim", block, hold ? "holds" : "lets through", code); break; }
                }
                if (text[0]) {
                    y.differ++;
                    if (y.first.empty()) { restore(0); char more[300]; int i = ThreadConfig[CurrentThread].CFG_STATE_ID_StateID; auto &c = Config[i]; auto &w = RWCs[CurrentThread];
                        snprintf(more, sizeof more, "%08x on thread %u (settings bank %d, whose words 0-2 are %08x %08x %08x, Dst offset %u, counters SrcA %u SrcB %u Dst %u phase %u, trial %d): ", word, CurrentThread, i, c.raw[0], c.raw[1], c.raw[2],
                            uint32_t(ThreadConfig[CurrentThread].DEST_TARGET_REG_CFG_MATH_Offset), uint32_t(w.SrcA), uint32_t(w.SrcB), uint32_t(w.Dst), uint32_t(w.FidelityPhase), k); y.first = std::string(more) + text; }
                } else { y.same++; y.waited += waits; }
            }
            std::string why; for (auto &[k, w] : y.why) why += (why.empty() ? "" : " | ") + std::to_string(w.first) + " × " + w.second;
            printf("%s\t%s\t%ld\t%ld\t%ld\t%ld\t%ld\t%ld\t%ld\t%ld\t%s\t%s\n", t.op, key.c_str(), y.runs, y.same, y.waited, y.differ, y.refused, y.open, y.both, y.bias, why.c_str(), y.first.c_str());
        }
    }
}
