// Work of a known length for the planted programs: a chain of multiplications, each waiting for the one before, so time goes with the count and nothing else.
// -DFASTER_name=50 really makes one line 50% faster, by giving it half the steps. That is the fix a predicted gain is held against.
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <pthread/qos.h>
#define STEPS(us, faster) ((uint64_t)(us) * 1000 * (100 - (faster)) / 100)
#define CHAIN(x, steps) for (uint64_t i_ = 0, n_ = (steps); i_ < n_; i_++) x = x * 6364136223846793005ull + 1442695040888963407ull
static inline void fast_core(void) { pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0); }
