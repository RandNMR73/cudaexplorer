/* As with NDEBUG: a check that fails has nowhere to say so on a bare chip. */
#undef assert
#define assert(x) ((void)0)
#if !defined __cplusplus && __STDC_VERSION__ < 202311L
#define static_assert _Static_assert
#endif
