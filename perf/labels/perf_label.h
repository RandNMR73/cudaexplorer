// Your own labels for the profiler, in C, C++ and Objective-C. Copy this file into a program and include it; there is nothing to link.
//
//     PERF_SCOPE("request");              from here to the end of the block
//     PERF_STEP("train", i);              the same, with a number: a training step, a frame, a batch
//     PERF_FRAME("frame");                once in each turn of a loop: from here to the next one
//     PERF_EVENT("cache miss");           a moment
//     PERF_VALUE("queue", length);        a number that changes
//     PERF_BEGIN("load"); PERF_END("load");                   where a block doesn't fit. Both on one thread
//     PERF_BEGIN_KEY("rpc", id); PERF_END_KEY("rpc", id);     begun on one thread and ended on another, or several at once
//     PERF_LOCK_NAME(&mutex, "journal");  how the profiler calls a lock
//
// Without the profiler each one is a load and a branch. PERF_LABELS_OFF takes them out altogether. A name must stay the same at one place in the code: put what
// changes into the number.
#ifndef PERF_LABEL_H
#define PERF_LABEL_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

// What a profiler's library gives back from its one exported function, `const struct perf_hooks *perf_label_hooks(void)`.
struct perf_hooks {
    uint32_t version;                                                       // 1. Later ones only add at the end
    uint32_t (*name)(const char *name, const char *file, int line);         // a number for a name, the same one each time
    void (*begin)(uint32_t name, int64_t number);                           // number: PERF_NONE when there is none
    void (*end)(uint32_t name);
    void (*frame)(uint32_t name, int64_t number);
    void (*event)(uint32_t name, int64_t number);
    void (*value)(uint32_t name, double value);
    void (*begin_key)(uint32_t name, uint64_t key, int64_t number);
    void (*end_key)(uint32_t name, uint64_t key);
    void (*lock_name)(const void *lock, const char *name);
};
#define PERF_NONE INT64_MIN

#ifndef PERF_LABELS_OFF
#include <dlfcn.h>
__attribute__((weak, visibility("hidden"))) const struct perf_hooks *perf_hooks_;
__attribute__((weak, visibility("hidden"), constructor(101))) void perf_find_(void) {
    const struct perf_hooks *(*f)(void);
    if (!perf_hooks_) { *(void **)&f = dlsym(RTLD_DEFAULT, "perf_label_hooks"); if (f) perf_hooks_ = f(); }
}
#define PERF_ID_(text) __extension__({ static uint32_t id_; if (__builtin_expect(!id_, 0)) id_ = perf_hooks_->name(text, __FILE__, __LINE__); id_; })
#define PERF_IF_(call) do { if (__builtin_expect(perf_hooks_ != 0, 0)) perf_hooks_->call; } while (0)
static inline __attribute__((unused)) void perf_out_(uint32_t *id) { if (__builtin_expect(*id != 0, 0)) perf_hooks_->end(*id); }
#define PERF_JOIN2_(a, b) a##b
#define PERF_JOIN_(a, b) PERF_JOIN2_(a, b)
#define PERF_STEP(text, number) __attribute__((cleanup(perf_out_), unused)) uint32_t PERF_JOIN_(perf_in_, __LINE__) = \
    __builtin_expect(perf_hooks_ != 0, 0) ? __extension__({ uint32_t i_ = PERF_ID_(text); perf_hooks_->begin(i_, number); i_; }) : 0
#define PERF_BEGIN(text) PERF_IF_(begin(PERF_ID_(text), PERF_NONE))
#define PERF_END(text) PERF_IF_(end(PERF_ID_(text)))
#define PERF_FRAME(text) PERF_IF_(frame(PERF_ID_(text), PERF_NONE))
#define PERF_EVENT(text) PERF_IF_(event(PERF_ID_(text), PERF_NONE))
#define PERF_VALUE(text, number) PERF_IF_(value(PERF_ID_(text), (double)(number)))
#define PERF_BEGIN_KEY(text, key) PERF_IF_(begin_key(PERF_ID_(text), (uint64_t)(key), PERF_NONE))
#define PERF_END_KEY(text, key) PERF_IF_(end_key(PERF_ID_(text), (uint64_t)(key)))
#define PERF_LOCK_NAME(lock, text) PERF_IF_(lock_name(lock, text))
#else
#define PERF_STEP(text, number) ((void)0)
#define PERF_BEGIN(text) ((void)0)
#define PERF_END(text) ((void)0)
#define PERF_FRAME(text) ((void)0)
#define PERF_EVENT(text) ((void)0)
#define PERF_VALUE(text, number) ((void)0)
#define PERF_BEGIN_KEY(text, key) ((void)0)
#define PERF_END_KEY(text, key) ((void)0)
#define PERF_LOCK_NAME(lock, text) ((void)0)
#endif
#define PERF_SCOPE(text) PERF_STEP(text, PERF_NONE)
#ifdef __cplusplus
}
#endif
#endif
