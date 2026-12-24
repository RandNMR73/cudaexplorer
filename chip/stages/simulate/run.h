// Put before every file of the simulator: what the testbench prints and every failed check then come with the time they happened.
#pragma once
extern "C" void kx_say(const char* format, ...);
#define VL_PRINTF kx_say
#define VL_USER_STOP_MAYBE
extern void vl_stop_maybe(const char* file, int line, const char* scope, bool maybe);
