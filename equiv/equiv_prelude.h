/* equiv_prelude.h
 *
 * A small stand-in for the C standard library headers.
 *
 * CBMC 6.11 on Windows cannot parse the MinGW system headers (stdio.h,
 * stdlib.h, ...), so before an uploaded C file is given to CBMC (or to
 * pycparser) its #include lines are blanked out and this file is included
 * instead. It declares the common types and macros, and gives simple bodies
 * ("models") to library functions so CBMC can reason about them.
 *
 * Input and output are modelled too. Standard input is a list of whole
 * numbers laid out on lines (made up by the harness, the same for both
 * programs). Everything a program prints is recorded as a list of "items"
 * (characters, numbers with their format) so the harness can compare what the
 * two programs print. EQUIV_SIDE says which program (0 = A, 1 = B) this file
 * belongs to; the harness defines the equiv_* functions declared below.
 */
#ifndef EQUIV_PRELUDE_H
#define EQUIV_PRELUDE_H

typedef unsigned long long size_t;
typedef long long ptrdiff_t;
typedef long long intptr_t;
typedef unsigned long long uintptr_t;
typedef signed char int8_t;
typedef short int16_t;
typedef int int32_t;
typedef long long int64_t;
typedef unsigned char uint8_t;
typedef unsigned short uint16_t;
typedef unsigned int uint32_t;
typedef unsigned long long uint64_t;
typedef long long intmax_t;
typedef unsigned long long uintmax_t;

#define bool _Bool
#define true 1
#define false 0

#define NULL ((void *)0)

/* Products in programs with matrices. Normally EQUIV_PRODUCT(x, y) is just x * y.
 *
 * With EQUIV_SHARED_PRODUCTS (an extra, faster CBMC run) the product is some unknown number P(x, y), the same in
 * both programs, about which only a few true facts are known. What holds for every such P also holds for the real
 * product, so a proof is a proof; a failure in that run means nothing and is ignored. */
#ifdef EQUIV_SHARED_PRODUCTS
long long __CPROVER_uninterpreted_product(long long, long long);
static long long equiv_product(long long x, long long y)
{
    __CPROVER_assert(x > -2000000000LL && x < 2000000000LL && y > -2000000000LL && y < 2000000000LL,
                     "equivalence: products stay inside 64 bits");
    long long p = __CPROVER_uninterpreted_product(x, y);
    __CPROVER_assume(!(x >= -1000 && x <= 1000 && y >= -1000 && y <= 1000) || (p >= -1000000LL && p <= 1000000LL));
    return p;
}
#define EQUIV_PRODUCT(x, y) ((__typeof__((x) * (y)))equiv_product((x), (y)))
#else
#define EQUIV_PRODUCT(x, y) ((x) * (y))
#endif
#define EXIT_SUCCESS 0
#define EXIT_FAILURE 1

#define CHAR_BIT 8
#define SCHAR_MIN (-128)
#define SCHAR_MAX 127
#define UCHAR_MAX 255
#define CHAR_MIN (-128)
#define CHAR_MAX 127
#define SHRT_MIN (-32768)
#define SHRT_MAX 32767
#define USHRT_MAX 65535
#define INT_MAX 2147483647
#define INT_MIN (-INT_MAX - 1)
#define UINT_MAX 4294967295U
#define LONG_MAX 2147483647L
#define LONG_MIN (-LONG_MAX - 1L)
#define ULONG_MAX 4294967295UL
#define LLONG_MAX 9223372036854775807LL
#define LLONG_MIN (-LLONG_MAX - 1LL)
#define ULLONG_MAX 18446744073709551615ULL
#define INT32_MAX INT_MAX
#define INT32_MIN INT_MIN
#define INT64_MAX LLONG_MAX
#define INT64_MIN LLONG_MIN
#define UINT32_MAX UINT_MAX
#define UINT64_MAX ULLONG_MAX
#define SIZE_MAX ULLONG_MAX

#define assert(c) __CPROVER_assert((c), "user assert in uploaded program")

typedef struct equiv_file { int unused; } FILE;
extern FILE equiv_files[3];        /* defined in the harness */
#define stdin (&equiv_files[0])
#define stdout (&equiv_files[1])
#define stderr (&equiv_files[2])
#define EOF (-1)

/* ---- stdarg.h ---- */
#ifdef EQUIV_PARSE_ONLY            /* only for pycparser, which does not know the gcc builtins */
typedef char *va_list;
#define va_start(v, l) ((void)0)
#define va_arg(v, T) (*(T *)0)
#define va_end(v) ((void)0)
#else
typedef __builtin_va_list va_list;
#define va_start(v, l) __builtin_va_start(v, l)
#define va_arg(v, T) __builtin_va_arg(v, T)
#define va_end(v) __builtin_va_end(v)
#endif

/* ---- input / output model (bodies are in the harness) ---- */
#ifndef EQUIV_SIDE
#define EQUIV_SIDE 0
#endif
void equiv_put_char(int side, int c);
void equiv_put_int(int side, long long v, int fmt);
void equiv_put_float(int side, double v, int fmt);
void equiv_unsupported_io(int side);           /* marks a print/read format the model does not know */
int equiv_read_tok(int side, long long *v, int must);   /* 1, or -1 at the end of the input */
int equiv_read_flt(int side, double *v, int must);       /* scanf %f */
int equiv_read_word(int side, char *buf, int must);      /* scanf %s */
int equiv_read_char(int side, int must);                 /* scanf %c */
int equiv_match_char(int side, int c, int must);         /* a literal character in a scanf format */
void equiv_skip_ws(int side);                            /* white space in a scanf format */
int equiv_getc(int side);                                /* getchar */
int equiv_read_cline(int side, char *buf, int cap, int keep_nl);   /* fgets / gets */
int equiv_read_text_line(int side, long long *buf, int cap);       /* Python input() as text */
int equiv_read_text_rest(int side, long long *buf, int cap);       /* Python sys.stdin.read() as text */
int equiv_read_float_line(int side, double *v);                    /* Python float(input()) */
extern int equiv_cap_hit;          /* a model limit was hit (checked by the harness), defined there */
int equiv_read_line(int side, long long *buf, int cap); /* Python input(): numbers on the next line */
void equiv_line_check(int side, _Bool ok);             /* Python: the line has the expected numbers */
int equiv_read_rest(int side, long long *buf, int cap); /* Python sys.stdin.read(): all numbers left */

/* format codes: equal (value, code) pairs always print the same text */
#define EQUIV_IFMT(conv, flags, width, prec) ((((conv) * 16 + (flags)) * 64 + ((width) > 63 ? 63 : (width))) * 64 + ((prec) + 1 > 63 ? 63 : (prec) + 1))
#define EQUIV_FFMT(conv, flags, width, prec) EQUIV_IFMT(conv, flags, width, prec)

static inline void equiv_put_str(int side, const char *s, int width, int left)
{
    int n = 0;
    while (s[n]) n++;
    if (!left) for (int k = n; k < width; k++) equiv_put_char(side, ' ');
    for (int k = 0; k < n; k++) equiv_put_char(side, s[k]);
    if (left) for (int k = n; k < width; k++) equiv_put_char(side, ' ');
}

/* printf: reads the (constant) format string and records one item per piece */
static inline int equiv_vprintf(int side, const char *f, va_list ap)
{
    for (int i = 0; f[i]; i++) {
        if (f[i] != '%') { equiv_put_char(side, f[i]); continue; }
        i++;
        if (f[i] == '%') { equiv_put_char(side, '%'); continue; }
        int flags = 0, width = 0, prec = -1, len = 0;
        for (;;) {
            if (f[i] == '-') flags |= 1;
            else if (f[i] == '0') flags |= 2;
            else if (f[i] == '+') flags |= 4;
            else if (f[i] == ' ') flags |= 8;
            else break;
            i++;
        }
        if (f[i] == '*') { width = va_arg(ap, int); i++; }
        else while (f[i] >= '0' && f[i] <= '9') { width = width * 10 + (f[i] - '0'); i++; }
        if (f[i] == '.') {
            i++;
            prec = 0;
            if (f[i] == '*') { prec = va_arg(ap, int); i++; }
            else while (f[i] >= '0' && f[i] <= '9') { prec = prec * 10 + (f[i] - '0'); i++; }
        }
        while (f[i] == 'l' || f[i] == 'h' || f[i] == 'z' || f[i] == 'j' || f[i] == 'L' || f[i] == 't') {
            if (f[i] == 'l') len++;
            else if (f[i] == 'h') len--;
            else len = 2;
            i++;
        }
        char c = f[i];
        if (c == 'd' || c == 'i') {
            long long v = len >= 2 ? va_arg(ap, long long) : len == 1 ? (long long)va_arg(ap, long) : (long long)va_arg(ap, int);
            if (len == -1) v = (short)v;
            if (len <= -2) v = (signed char)v;
            equiv_put_int(side, v, EQUIV_IFMT(0, flags, width, prec));
        } else if (c == 'u') {
            if (len >= 2) {
                unsigned long long v = va_arg(ap, unsigned long long);
                equiv_put_int(side, (long long)v, EQUIV_IFMT((long long)v < 0 ? 1 : 0, flags, width, prec));
            } else {
                unsigned long long v = len == 1 ? (unsigned long long)va_arg(ap, unsigned long) : (unsigned long long)va_arg(ap, unsigned int);
                if (len == -1) v = (unsigned short)v;
                if (len <= -2) v = (unsigned char)v;
                equiv_put_int(side, (long long)v, EQUIV_IFMT(0, flags, width, prec));
            }
        } else if (c == 'x' || c == 'X' || c == 'o') {
            unsigned long long v = len >= 2 ? va_arg(ap, unsigned long long) : len == 1 ? (unsigned long long)va_arg(ap, unsigned long) : (unsigned long long)va_arg(ap, unsigned int);
            equiv_put_int(side, (long long)v, EQUIV_IFMT(c == 'x' ? 2 : c == 'X' ? 3 : 4, flags, width, prec));
        } else if (c == 'c') {
            int ch = va_arg(ap, int);
            if (!(flags & 1)) for (int k = 1; k < width; k++) equiv_put_char(side, ' ');
            equiv_put_char(side, (char)ch);
            if (flags & 1) for (int k = 1; k < width; k++) equiv_put_char(side, ' ');
        } else if (c == 's') {
            const char *s = va_arg(ap, const char *);
            if (prec >= 0) { equiv_unsupported_io(side); return 0; }
            equiv_put_str(side, s, width, flags & 1);
        } else if (c == 'f' || c == 'F' || c == 'e' || c == 'E' || c == 'g' || c == 'G') {
            double v = va_arg(ap, double);
            int conv = (c == 'f' || c == 'F') ? 8 : c == 'e' ? 9 : c == 'E' ? 10 : c == 'g' ? 11 : 12;
            equiv_put_float(side, v, EQUIV_FFMT(conv, flags, width, prec < 0 ? 6 : prec));
        } else {
            equiv_unsupported_io(side);
            return 0;
        }
    }
    return 0;
}
static inline int printf(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    equiv_vprintf(EQUIV_SIDE, fmt, ap);
    va_end(ap);
    return 0;
}
static inline int fprintf(FILE *f, const char *fmt, ...)
{
    if (f != stdout) return 0;          /* only standard output is compared */
    va_list ap;
    va_start(ap, fmt);
    equiv_vprintf(EQUIV_SIDE, fmt, ap);
    va_end(ap);
    return 0;
}
static inline int puts(const char *s) { equiv_put_str(EQUIV_SIDE, s, 0, 0); equiv_put_char(EQUIV_SIDE, '\n'); return 0; }
static inline int putchar(int c) { equiv_put_char(EQUIV_SIDE, c); return c; }
static inline int putc(int c, FILE *f) { if (f == stdout) equiv_put_char(EQUIV_SIDE, c); return c; }
static inline int fputc(int c, FILE *f) { return putc(c, f); }
static inline int fputs(const char *s, FILE *f) { if (f == stdout) equiv_put_str(EQUIV_SIDE, s, 0, 0); return 0; }
static inline int fflush(FILE *f) { (void)f; return 0; }

/* scanf: the input is whole numbers, so only number conversions are modelled.
 * must = 1 when the program ignores scanf's result: then the input is assumed
 * to contain the number (a program that ignores a failed read is not tested
 * on such input). */
static inline int equiv_vscanf(int side, int must, const char *f, va_list ap)
{
    int got = 0;
    for (int i = 0; f[i]; i++) {
        if (f[i] == ' ' || f[i] == '\n' || f[i] == '\t') { equiv_skip_ws(side); continue; }
        if (f[i] != '%' || f[i + 1] == '%') {
            if (f[i] == '%') i++;
            int m = equiv_match_char(side, f[i], must);
            if (m <= 0) return (m < 0 && !got) ? -1 : got;
            continue;
        }
        i++;
        int skip = 0;
        if (f[i] == '*') { skip = 1; i++; }
        while (f[i] >= '0' && f[i] <= '9') i++;          /* a field width (e.g. %99s) */
        int len = 0;
        while (f[i] == 'l' || f[i] == 'h' || f[i] == 'L' || f[i] == 'z' || f[i] == 'j') {
            if (f[i] == 'l') len++;
            else if (f[i] == 'h') len--;
            else len = 2;
            i++;
        }
        char c = f[i];
        if (c == 's') {
            char tmp[2];
            int r = equiv_read_word(side, skip ? tmp : va_arg(ap, char *), must);
            if (r < 0) return got ? got : -1;
            if (!skip) got++;
            continue;
        }
        if (c == 'c') {
            int r = equiv_read_char(side, must);
            if (r < 0) return got ? got : -1;
            if (!skip) { *va_arg(ap, char *) = (char)r; got++; }
            continue;
        }
        if (c == 'f' || c == 'e' || c == 'g' || c == 'F' || c == 'E' || c == 'G') {
            double d;
            int r = equiv_read_flt(side, &d, must);
            if (r < 0) return got ? got : -1;
            if (r == 0) return got;
            if (skip) continue;
            if (len >= 1) *va_arg(ap, double *) = d;
            else *va_arg(ap, float *) = (float)d;
            got++;
            continue;
        }
        if (!(c == 'd' || c == 'i' || c == 'u')) {
            equiv_unsupported_io(side);
            return got;
        }
        long long v;
        int r = equiv_read_tok(side, &v, must);
        if (r < 0) return got ? got : -1;
        if (r == 0) return got;
        if (skip) continue;
        if (len >= 2) {
            *va_arg(ap, long long *) = v;
        } else if (len == 1) {
            *va_arg(ap, long *) = (long)v;
        } else if (len == -1) {
            *va_arg(ap, short *) = (short)v;
        } else if (len <= -2) {
            *va_arg(ap, signed char *) = (signed char)v;
        } else {
            *va_arg(ap, int *) = (int)v;
        }
        got++;
    }
    return got;
}
static inline int getchar(void) { return equiv_getc(EQUIV_SIDE); }
static inline int getc(FILE *f) { if (f != stdin) { equiv_unsupported_io(EQUIV_SIDE); return -1; } return equiv_getc(EQUIV_SIDE); }
static inline int fgetc(FILE *f) { return getc(f); }
static inline char *fgets(char *buf, int n, FILE *f)
{
    if (f != stdin) { equiv_unsupported_io(EQUIV_SIDE); return 0; }
    return equiv_read_cline(EQUIV_SIDE, buf, n, 1) < 0 ? 0 : buf;
}
static inline char *gets(char *buf) { return equiv_read_cline(EQUIV_SIDE, buf, 1 << 20, 0) < 0 ? 0 : buf; }
static inline int scanf(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    int r = equiv_vscanf(EQUIV_SIDE, 0, fmt, ap);
    va_end(ap);
    return r;
}
static inline int equiv_scanf_need(const char *fmt, ...)     /* a scanf whose result is ignored */
{
    va_list ap;
    va_start(ap, fmt);
    int r = equiv_vscanf(EQUIV_SIDE, 1, fmt, ap);
    va_end(ap);
    return r;
}

/* ---- integer / float helpers ---- */
static inline int abs(int x) { return x < 0 ? -x : x; }
static inline long labs(long x) { return x < 0 ? -x : x; }
static inline long long llabs(long long x) { return x < 0 ? -x : x; }
static inline double fabs(double x) { return x < 0 ? -x : (x == 0 ? 0.0 : x); }
static inline float fabsf(float x) { return x < 0 ? -x : (x == 0 ? 0.0f : x); }
static inline double fmax(double a, double b) { return a > b ? a : b; }
static inline double fmin(double a, double b) { return a < b ? a : b; }

/* ---- memory ---- */
static inline void *malloc(size_t n) { return __CPROVER_allocate(n, 0); }
static inline void *calloc(size_t n, size_t s) { return __CPROVER_allocate(n * s, 1); }
static inline void free(void *p) { (void)p; }
static inline void *memset(void *d, int c, size_t n)
{
    unsigned char *p = (unsigned char *)d;
    for (size_t i = 0; i < n; i++) p[i] = (unsigned char)c;
    return d;
}
static inline void *memcpy(void *d, const void *s, size_t n)
{
    unsigned char *p = (unsigned char *)d;
    const unsigned char *q = (const unsigned char *)s;
    for (size_t i = 0; i < n; i++) p[i] = q[i];
    return d;
}
static inline size_t strlen(const char *s)
{
    size_t n = 0;
    while (s[n]) n++;
    return n;
}

/* ---- math.h: exact models ---- */
static inline double floor(double x)
{
    if (!(x > -4.0e18 && x < 4.0e18)) return x;     /* huge, inf or NaN: already integral */
    double d = (double)(long long)x;
    if (d == x) return x;
    return d > x ? d - 1.0 : d;
}
static inline double ceil(double x)
{
    if (!(x > -4.0e18 && x < 4.0e18)) return x;
    double d = (double)(long long)x;
    if (d == x) return x;
    return d < x ? d + 1.0 : d;
}
static inline double trunc(double x)
{
    if (!(x > -4.0e18 && x < 4.0e18)) return x;
    double d = (double)(long long)x;
    return d == x ? x : d;
}
static inline double round(double x)     /* C: halfway cases away from zero */
{
    double f = floor(x);
    double diff = x - f;
    if (diff > 0.5) return f + 1.0;
    if (diff < 0.5) return f;
    return x < 0 ? f : f + 1.0;
}
static inline float floorf(float x) { return (float)floor(x); }
static inline float ceilf(float x) { return (float)ceil(x); }

/* ---- math.h: functions without a closed form ----
 * Defined in equiv_models.c as *uninterpreted functions*: CBMC may pick any
 * result that satisfies true facts about the function (e.g. sqrt(x) >= 0,
 * sqrt(x)*sqrt(x) ~ x, monotone), and the same argument always gives the same
 * result in both programs. A YES is therefore a real proof; a NO found this way
 * is confirmed by running the real programs before it is reported. */
double sqrt(double x);
double pow(double x, double y);
double exp(double x);
double log(double x);
double log10(double x);
double log2(double x);
double sin(double x);
double cos(double x);
double tan(double x);
double atan(double x);
double atan2(double y, double x);
double fmod(double x, double y);
double hypot(double x, double y);
double cbrt(double x);

/* ---- ctype.h ---- */
static inline int isdigit(int c) { return c >= '0' && c <= '9'; }
static inline int isupper(int c) { return c >= 'A' && c <= 'Z'; }
static inline int islower(int c) { return c >= 'a' && c <= 'z'; }
static inline int isalpha(int c) { return isupper(c) || islower(c); }
static inline int isalnum(int c) { return isalpha(c) || isdigit(c); }
static inline int isspace(int c) { return c == ' ' || (c >= 9 && c <= 13); }
static inline int ispunct(int c) { return c > 32 && c < 127 && !isalnum(c); }
static inline int isxdigit(int c) { return isdigit(c) || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F'); }
static inline int toupper(int c) { return islower(c) ? c - 32 : c; }
static inline int tolower(int c) { return isupper(c) ? c + 32 : c; }

/* ---- string.h ---- */
static inline int strcmp(const char *a, const char *b)
{
    size_t i = 0;
    while (a[i] && a[i] == b[i]) i++;
    return (unsigned char)a[i] - (unsigned char)b[i];
}
static inline int strncmp(const char *a, const char *b, size_t n)
{
    for (size_t i = 0; i < n; i++) {
        if (a[i] != b[i] || !a[i]) return (unsigned char)a[i] - (unsigned char)b[i];
    }
    return 0;
}
static inline char *strcpy(char *d, const char *s)
{
    size_t i = 0;
    while ((d[i] = s[i]) != 0) i++;
    return d;
}
static inline char *strncpy(char *d, const char *s, size_t n)
{
    size_t i = 0;
    for (; i < n && s[i]; i++) d[i] = s[i];
    for (; i < n; i++) d[i] = 0;
    return d;
}
static inline char *strcat(char *d, const char *s)
{
    strcpy(d + strlen(d), s);
    return d;
}
static inline char *strchr(const char *s, int c)
{
    for (size_t i = 0;; i++) {
        if (s[i] == (char)c) return (char *)s + i;
        if (!s[i]) return 0;
    }
}
static inline int memcmp(const void *a, const void *b, size_t n)
{
    const unsigned char *p = (const unsigned char *)a, *q = (const unsigned char *)b;
    for (size_t i = 0; i < n; i++) if (p[i] != q[i]) return p[i] - q[i];
    return 0;
}

/* ---- declared without a model: CBMC reports "no body" and the answer
 *      becomes UNKNOWN if a compared function depends on them ---- */
int rand(void);
void exit(int code);

#endif /* EQUIV_PRELUDE_H */
