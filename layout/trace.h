/* trace.h: what watch.c writes and replay.c reads. */
#include <stdint.h>
typedef uint64_t u64; typedef uint32_t u32; typedef uint16_t u16; typedef uint8_t u8;
#define STRETCH (1u << 20)                      /* accesses of one thread kept or left out together */
#define FRAMES 8
/* One access. place: the address in 48 bits, its bytes less one in 7, then written, atomic. from: the code's place in the program, then ticks since the start */
typedef struct { u64 place; u32 from, when; } Rec;
#define PLACE(a, n, w, at) (((u64)(a) & 0xffffffffffffull) | (u64)((n) - 1) << 48 | (u64)(w) << 55 | (u64)(at) << 56)
#define ADDR(p) ((p) & 0xffffffffffffull)
#define BYTES(p) (((p) >> 48 & 127) + 1)
#define WRITES(p) ((p) >> 55 & 1)
#define ATOMIC(p) ((p) >> 56 & 1)
enum { ALLOC = 1, FREE, FRAME, MAPPED, MARK };
typedef struct { u64 addr, size, more; u32 when; u16 thread, kind; } Event;     /* more: which stack (ALLOC, MAPPED); the function's place and, 32 bits up, how far its frame pointer is (FRAME) */
typedef struct { u32 thread, count; u64 index; } Head;                          /* before each stretch: index, which of the thread's own it is */
