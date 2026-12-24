/* What the adapter that callplan.py writes calls. No header is included, because this comes after the person's own source. */
typedef unsigned long long em_u64;
#ifdef __cplusplus
#define EM_C extern "C"
extern "C" {
#else
#define EM_C
#endif
long long em_arg(int);                                              /* a number from in.bin */
float em_real32(int);
double em_real64(int);
void *em_alloc(int site, __SIZE_TYPE__ count, __SIZE_TYPE__ size);  /* a buffer, and a fresh row of made-up numbers for it */
void *em_again(void);                                               /* the same buffers once more, in the same order */
em_u64 em_save(void);
void em_load(em_u64);
int em_int(void), em_text(int last), em_one(int of);
void em_float(void *, int size);
void em_part(int site), em_put(char kind, long long), em_bits(char kind, const void *, int size), em_where(const void *);
#ifdef __cplusplus
}
#endif
