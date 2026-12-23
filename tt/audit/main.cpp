// Runs every mode of every Vector Unit instruction on the docs' model and on ttsim from the same state, and prints how they compare.
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include "docs_side.h"
#include "docs_model.inc"

static uint64_t g_seed = 0x9e3779b97f4a7c15ull;
static uint32_t rnd() { g_seed ^= g_seed << 13; g_seed ^= g_seed >> 7; g_seed ^= g_seed << 17; return uint32_t(g_seed >> 21); }
static uint32_t value() {
    static const uint32_t edge[] = {0, 0x80000000, 1, 0x80000001, 0x7fffff, 0x807fffff, 0x800000, 0x80800000, 0x3f800000, 0xbf800000, 0x3f7fffff, 0x3f800001, 0x40000000, 0x3f000000,
        0x3effffff, 0x7f7fffff, 0xff7fffff, 0x7f800000, 0xff800000, 0x7f800001, 0xffc00000, 0x7fffffff, 0xffffffff, 0x42fe0000, 0x42ff0000, 0x43000000, 0x437f0000, 0x477fff00, 0x46fffe00,
        0x34000000, 0x33800000, 0x00ffffff, 0x7f000000, 0x5f000000, 0x20000000, 2, 3, 7, 31, 32, 33, 0xffffffe0, 0xfffffffe, 0x7ffffffe, 0x80};
    switch (rnd() & 7) {
        case 0: case 1: return edge[rnd() % (sizeof edge / 4)];
        case 2: case 3: return rnd();
        case 4: return uint32_t(int32_t(rnd() % 65) - 32);
        case 5: return (rnd() & 0x80000000) | ((112 + rnd() % 32) << 23) | (rnd() & 0x7fffff);     // near 1
        case 6: return (rnd() & 0x80000000) | ((125 + rnd() % 18) << 23) | ((rnd() & 0xf) << 19);  // round numbers
        default: return (rnd() & 0x80000000) | ((rnd() & 1 ? 1 + rnd() % 4 : 250 + rnd() % 5) << 23) | (rnd() & 0x7fffff);  // near the ends
    }
}
struct Tally { bool plain = false; long runs = 0, same = 0, differ = 0, refused = 0, open = 0, both = 0; std::string why, first; };

int main(int argc, char **argv) {
    int trials = argc > 1 ? atoi(argv[1]) : 600;
    static uint32_t constants[16][32];
    sim_constants(constants);
    static State a, b;
    static uint16_t keep[1024][16];
    for (const Test &t : tests) {
        std::map<std::string, Tally> modes;
        long combos = 1;
        for (int f = 0; f < t.n; f++) if (t.fields[f].mode) combos *= 1L << t.fields[f].width;
        for (long m = 0; m < combos; m++) for (int k = 0; k < trials; k++) {
            uint32_t word = t.opcode << 24, v[8] = {};
            long left = m; std::string key;
            for (int f = 0; f < t.n; f++) {
                const Field &x = t.fields[f];
                uint32_t raw;
                if (x.mode) { raw = left & ((1u << x.width) - 1); left >>= x.width; key += (key.empty() ? "" : " ") + std::string(x.name) + "=" + std::to_string(raw); }
                else if (!strcmp(x.name, "VD")) raw = t.config ? rnd() & 15 : rnd() & 7;
                else raw = rnd() & 1 ? rnd() : value();
                if (!strncmp(x.name, "Imm12", 5) && (rnd() & 1)) raw = rnd() % 63 - 31;
                if (k % 4) {                              // three in four as compilers emit it: operands the mode ignores are 0
                    if (!strcmp(x.name, "VD") && (t.stack || !strcmp(t.op, "SFPENCC") || !strcmp(t.op, "SFPSETCC") || !strcmp(t.op, "SFPTRANSP")) && strcmp(t.op, "SFPLE") && strcmp(t.op, "SFPGT")) raw = 0;
                    if (!strcmp(t.op, "SFPADD") && !strcmp(x.name, "VA")) raw = 10;
                    if (!strcmp(t.op, "SFPMUL") && !strcmp(x.name, "VC")) raw = 9;
                    if (!strcmp(t.op, "SFPMUL24") && !strcmp(x.name, "VC")) raw = 9;
                    if (k % 4 == 1 && !x.mode && (!strncmp(x.name, "Imm", 3) || !strcmp(x.name, "VB")) && strcmp(t.op, "SFPMAD") && strcmp(t.op, "SFPMUL") && strcmp(t.op, "SFPADD")) raw = 0;
                }
                if (!strcmp(x.name, "AddrMod")) raw = 0;
                if (!strcmp(x.name, "Imm10") && k % 4) raw = rnd() & 0x1fe;
                raw &= (1u << x.width) - 1;
                word |= raw << x.low;
                v[f] = x.is_signed && raw >> (x.width - 1) ? raw | ~((1u << x.width) - 1) : raw;
            }
            if (t.config) for (int f = 0; f < t.n; f++) if (!strcmp(t.fields[f].name, "VD")) key += (v[f] < 8 ? " VD=0-7" : " VD=" + std::to_string(v[f]));
            memset(&a, 0, offsetof(State, dst));
            memcpy(a.reg, constants, sizeof constants);
            bool same = rnd() % 4 == 0, uniform = t.config;
            for (int r = 0; r < 8; r++) for (int l = 0; l < 32; l++) a.reg[r][l] = same && r && rnd() % 2 ? a.reg[r - 1][l] : uniform && l ? a.reg[r][0] : value();
            if (rnd() % 4 == 0) for (int r = 1; r < 8; r++) for (int l = 0; l < 32; l++) if (rnd() % 3 == 0) a.reg[r][l] = a.reg[0][l];
            bool use = !uniform && rnd() & 1, deep = rnd() & 1;
            a.depth = t.stack && deep ? rnd() % 9 : 0;
            for (int l = 0; l < 32; l++) {
                a.prng[l] = rnd() ^ rnd() << 11; a.use[l] = use; a.flags[l] = rnd() & 1;
                for (int d = 0; d < 8; d++) { a.stack_use[l][d] = 1; a.stack_flags[l][d] = rnd() & 1; }
                a.lane_config[l] = t.swap && k % 3 == 0 ? 4 : t.swap && k % 3 == 1 ? 0x100 : 0;
            }
            if (t.swap) { static const char *n[] = {" argmin", " inverted", ""}; key += n[k % 3]; }
            a.uses_dst = t.dst; a.fp32 = rnd() & 1;
            if (t.dst) {
                static bool filled;
                if (!filled) for (int r = 0; r < 1024; r++) for (int c = 0; c < 16; c++) a.dst[r][c] = keep[r][c] = value() >> (rnd() & 16);
                filled = true;
                memcpy(a.dst, keep, sizeof keep);
                memcpy(DstBits, keep, sizeof keep);
                Config[0].ALU_ACC_CTRL_SFPU_Fp32_enabled = a.fp32;
            }
            b = a;
            for (int r = 0; r < 16; r++) for (int l = 0; l < 32; l++) LReg[r][l].u32 = a.reg[r][l];
            for (int l = 0; l < 32; l++) {
                LaneFlags[l] = a.flags[l]; UseLaneFlagsForLaneEnable[l] = a.use[l]; PRNGState[l] = a.prng[l]; LaneConfig[l] = a.lane_config[l];
                LateWritten[l] = 0; FlagStack[l].Ptr = a.depth;
                for (int d = 0; d < 8; d++) FlagStack[l].Entries[d] = {a.stack_flags[l][d], a.stack_use[l][d]};
            }
            g_said = 0;
            t.f(v);
            const char *why;
            int said = sim_run(t.op, word, b, &why);
            Tally &y = modes[key];
            y.runs++;
            if (said) {
                if (y.why.empty() || (!y.plain && k % 4 == 1)) { y.why = why; y.plain = k % 4 == 1; }   // the reason with the unused operands at 0
                if (g_said) y.both++; else y.refused++;
                continue;
            }
            if (g_said) { y.open++; if (g_said == 4) continue; }
            char text[300]; text[0] = 0;
            for (int l = 0; l < 32 && !text[0]; l++) {
                for (int r = 0; r < 16 && !text[0]; r++) if (LReg[r][l].u32 != b.reg[r][l]) {
                    int n = snprintf(text, sizeof text, "%08x: L%d lane %d is %08x in the docs, %08x in ttsim; before:", word, r, l, LReg[r][l].u32, b.reg[r][l]);
                    for (int q = 0; q < 8; q++) n += snprintf(text + n, sizeof text - n, " %08x", a.reg[q][l]);
                }
                if (!text[0] && LaneFlags[l] != b.flags[l]) snprintf(text, sizeof text, "%08x: the flag of lane %d is %d in the docs, %d in ttsim (lanes predicated: %d)", word, l, LaneFlags[l], b.flags[l], a.use[l]);
                if (!text[0] && UseLaneFlagsForLaneEnable[l] != b.use[l]) snprintf(text, sizeof text, "%08x: predication is %d in the docs, %d in ttsim", word, UseLaneFlagsForLaneEnable[l], b.use[l]);
                if (!text[0] && FlagStack[l].Ptr != b.depth) snprintf(text, sizeof text, "%08x: the flag stack is %d deep in the docs, %d in ttsim", word, int(FlagStack[l].Ptr), b.depth);
                for (uint32_t d = 0; d < b.depth && d < 8 && !text[0]; d++) if (FlagStack[l].Entries[d].LaneFlags != b.stack_flags[l][d]) snprintf(text, sizeof text, "%08x: flag stack entry %d differs", word, d);
                if (!text[0] && PRNGState[l] != b.prng[l]) snprintf(text, sizeof text, "%08x: the random state of lane %d is %08x in the docs, %08x in ttsim", word, l, PRNGState[l], b.prng[l]);
                if (!text[0] && LaneConfig[l].raw != b.lane_config[l]) snprintf(text, sizeof text, "%08x: LaneConfig is %x in the docs, %x in ttsim", word, LaneConfig[l].raw, b.lane_config[l]);
            }
            if (t.dst && !text[0]) for (int r = 0; r < 1024 && !text[0]; r++) for (int c = 0; c < 16 && !text[0]; c++) if (DstBits[r][c] != b.dst[r][c])
                snprintf(text, sizeof text, "%08x: Dst row %d column %d is %04x in the docs, %04x in ttsim", word, r, c, DstBits[r][c], b.dst[r][c]);
            if (text[0]) { y.differ++; if (y.first.empty()) y.first = std::string(g_said ? "[docs: not contractual] " : "") + text; }
            else y.same++;
        }
        for (auto &[k, y] : modes) printf("%s\t%s\t%ld\t%ld\t%ld\t%ld\t%ld\t%ld\t%s\t%s\n", t.op, k.c_str(), y.runs, y.same, y.differ, y.refused, y.open, y.both, y.why.c_str(), y.first.c_str());
    }
}
