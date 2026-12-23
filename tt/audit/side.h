#pragma once
#include <stdint.h>
struct State {
    uint32_t reg[16][32], prng[32], lane_config[32], depth;
    bool flags[32], use[32], stack_flags[32][8], stack_use[32][8];
    bool uses_dst, fp32;
    uint16_t dst[1024][16];
};
int sim_run(const char *name, uint32_t word, State &s, const char **why);
void sim_constants(uint32_t out[16][32]);
