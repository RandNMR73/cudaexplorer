// ttsim's own tensix.cpp, with its fatal errors turned into exceptions so one bad mode doesn't end the comparison.
#include "common.h"
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include "tensix.cpp"
#include "side.h"

static char g_why[400];
static int g_kind;
[[noreturn]] void ttsim_error(TTSimErrorCategory category, const char *func, const char *fmt, ...) {
    int n = snprintf(g_why, sizeof g_why, "%s: %s: ", ttsim_error_category_name(category), func);
    if (fmt) { va_list ap; va_start(ap, fmt); vsnprintf(g_why + n, sizeof g_why - n, fmt, ap); va_end(ap); }
    if (char *nl = strchr(g_why, '\n')) *nl = 0;
    g_kind = category == TTSimErrorCategory::NonContractualBehavior ? 2 : category == TTSimErrorCategory::UndefinedBehavior ? 3
           : category == TTSimErrorCategory::UnpredictableValue ? 4 : 1;
    throw 1;
}
static TensixState g_state;
typedef bool (*Decode)(TensixState *, uint32_t, uint32_t);
struct Row { const char *name; Decode f; };
static const Row rows[] = {
#include "rows.inc"
};
void sim_constants(uint32_t out[16][32]) { memset((void *)&g_state, 0, sizeof g_state); tensix_init(&g_state, 0, 0); memcpy(out, g_state.l_regs, sizeof g_state.l_regs); }
int sim_run(const char *name, uint32_t word, State &s, const char **why) {
    memcpy(g_state.l_regs, s.reg, sizeof s.reg);
    memcpy(g_state.prng_state, s.prng, sizeof s.prng);
    for (int i = 0; i < 8; i++) g_state.lane_config[i] = s.lane_config[i];
    g_state.cc = 0; g_state.cc_en = s.use[0]; g_state.cc_sp = s.depth;
    for (int l = 0; l < 32; l++) g_state.cc |= uint32_t(s.flags[l]) << l;
    for (uint32_t d = 0; d < s.depth && d < CC_STACK_SIZE; d++) {
        g_state.cc_en_stack[d] = s.stack_use[0][d]; g_state.cc_stack[d] = 0;
        for (int l = 0; l < 32; l++) g_state.cc_stack[d] |= uint32_t(s.stack_flags[l][d]) << l;
    }
    if (s.uses_dst) { memcpy(g_state.dst, s.dst, sizeof s.dst); g_state.config[0].ALU_ACC_CTRL_SFPU_Fp32_enabled = s.fp32; }
    *why = "";
    for (const Row &r : rows) if (!strcmp(r.name, name)) {
        try { r.f(&g_state, 1, word); } catch (int) { *why = g_why; return g_kind; }
        memcpy(s.reg, g_state.l_regs, sizeof s.reg);
        memcpy(s.prng, g_state.prng_state, sizeof s.prng);
        for (int i = 0; i < 32; i++) s.lane_config[i] = g_state.lane_config[i & 7];
        s.depth = g_state.cc_sp;
        if (s.uses_dst) memcpy(s.dst, g_state.dst, sizeof s.dst);
        for (int l = 0; l < 32; l++) {
            s.flags[l] = g_state.cc >> l & 1; s.use[l] = g_state.cc_en;
            for (uint32_t d = 0; d < s.depth && d < CC_STACK_SIZE; d++) { s.stack_use[l][d] = g_state.cc_en_stack[d]; s.stack_flags[l][d] = g_state.cc_stack[d] >> l & 1; }
        }
        return 0;
    }
    *why = "ttsim has no such instruction"; return 1;
}
