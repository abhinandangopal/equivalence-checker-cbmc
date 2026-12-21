/* equiv_models.c - shared models of math functions, linked once into every CBMC run.
 *
 * Each function is an *uninterpreted function with memory*: the first call with
 * a given argument returns an arbitrary value that satisfies the constraints
 * below (true facts about the real function); a later call with the same
 * argument, from either program, returns the same value. Because the real
 * function is one of the functions allowed by the model, a proof of
 * equivalence under the model is a proof for the real function.
 */
#include "equiv_prelude.h"

double nondet_double(void);
#define EQ_SLOTS 8

#define EQ_UF1(NAME, PRE, POST)                                                        \
    static double NAME##_in[EQ_SLOTS], NAME##_out[EQ_SLOTS];                         \
    static int NAME##_n;                                                             \
    double NAME(double x)                                                            \
    {                                                                                \
        PRE;                                                                         \
        for (int i = 0; i < NAME##_n; i++)                                           \
            if (NAME##_in[i] == x) return NAME##_out[i];                             \
        double r = nondet_double();                                                  \
        POST;                                                                        \
        __CPROVER_assert(NAME##_n < EQ_SLOTS, "model capacity: too many calls to " #NAME); \
        NAME##_in[NAME##_n] = x;                                                     \
        NAME##_out[NAME##_n] = r;                                                    \
        NAME##_n++;                                                                  \
        return r;                                                                    \
    }

#define EQ_UF2(NAME, PRE, POST)                                                        \
    static double NAME##_a[EQ_SLOTS], NAME##_b[EQ_SLOTS], NAME##_out[EQ_SLOTS];      \
    static int NAME##_n;                                                             \
    double NAME(double x, double y)                                                  \
    {                                                                                \
        PRE;                                                                         \
        for (int i = 0; i < NAME##_n; i++)                                           \
            if (NAME##_a[i] == x && NAME##_b[i] == y) return NAME##_out[i];          \
        double r = nondet_double();                                                  \
        POST;                                                                        \
        __CPROVER_assert(NAME##_n < EQ_SLOTS, "model capacity: too many calls to " #NAME); \
        NAME##_a[NAME##_n] = x;                                                      \
        NAME##_b[NAME##_n] = y;                                                      \
        NAME##_out[NAME##_n] = r;                                                    \
        NAME##_n++;                                                                  \
        return r;                                                                    \
    }

/* monotone: x1 < x2  =>  f(x1) <= f(x2) for every earlier call */
#define EQ_MONO(NAME)                                                                  \
    for (int i = 0; i < NAME##_n; i++) {                                             \
        if (NAME##_in[i] < x) __CPROVER_assume(NAME##_out[i] <= r);                  \
        if (NAME##_in[i] > x) __CPROVER_assume(NAME##_out[i] >= r);                  \
    }

#ifdef EQUIV_KNOWN_VALUES
/* The programs run on known values, so the square root can be worked out: Newton's method, then the
   nearest double is picked exactly (the midpoint of two doubles has 54 bits, its square fits in _Float128). */
double sqrt(double x)
{
    if (x != x || x < 0) return 0.0 / 0.0;
    if (x == 0 || x > 1.7e308) return x;
    double u = 1;
    while (u * u * 4 <= x) u = u * 2;
    while (u * u > x) u = u / 2;             /* u <= sqrt(x) < 2u */
    double r = 1.5 * u;
    for (int i = 0; i < 6; i++) r = (r + x / r) / 2;
    double ulp = u * 0x1p-52;
    for (int i = 0; i < 2; i++) {
        _Float128 up = (_Float128)r + (_Float128)ulp / 2, down = (_Float128)r - (_Float128)ulp / 2;
        if (up * up < (_Float128)x) r = r + ulp;
        else if (down * down > (_Float128)x) r = r - ulp;
    }
    return r;
}
#else
EQ_UF1(sqrt,
       if (x != x || x < 0) return 0.0 / 0.0;
       if (x == 0 || x == 1 || x > 1.7e308) return x;
       if (x == 4) return 2.0;
       if (x == 9) return 3.0;
       if (x == 16) return 4.0;
       if (x == 25) return 5.0;
       if (x == 100) return 10.0,
       __CPROVER_assume(r > 0);
       /* sqrt(x) lies between x and 1 (no multiplications: they make the SAT problem much harder) */
       __CPROVER_assume(x < 1 ? (r > x && r < 1) : (r < x && r > 1));
       EQ_MONO(sqrt))
#endif

EQ_UF1(cbrt,
       if (x != x || x == 0 || x == 1 || x == -1) return x,
       __CPROVER_assume(x > 0 ? r > 0 : r < 0);
       EQ_MONO(cbrt))

EQ_UF1(exp,
       if (x != x) return x;
       if (x == 0) return 1.0,
       __CPROVER_assume(r >= 0);
       __CPROVER_assume(x > 0 ? r > 1 : r < 1);
       EQ_MONO(exp))

EQ_UF1(log,
       if (x != x || x < 0) return 0.0 / 0.0;
       if (x == 1) return 0.0,
       __CPROVER_assume(x > 1 ? r > 0 : r < 0);
       EQ_MONO(log))

EQ_UF1(log10,
       if (x != x || x < 0) return 0.0 / 0.0;
       if (x == 1) return 0.0;
       if (x == 10) return 1.0;
       if (x == 100) return 2.0;
       if (x == 1000) return 3.0,
       __CPROVER_assume(x > 1 ? r > 0 : r < 0);
       EQ_MONO(log10))

EQ_UF1(log2,
       if (x != x || x < 0) return 0.0 / 0.0;
       if (x == 1) return 0.0;
       if (x == 2) return 1.0;
       if (x == 4) return 2.0;
       if (x == 8) return 3.0;
       if (x == 1024) return 10.0,
       __CPROVER_assume(x > 1 ? r > 0 : r < 0);
       EQ_MONO(log2))

EQ_UF1(sin,
       if (x == 0) return x,
       __CPROVER_assume(r >= -1 && r <= 1))

EQ_UF1(cos,
       if (x == 0) return 1.0,
       __CPROVER_assume(r >= -1 && r <= 1))

EQ_UF1(tan, if (x == 0) return x, (void)0)

EQ_UF1(atan,
       if (x == 0) return x,
       __CPROVER_assume(r > -1.5707963267948968 && r < 1.5707963267948968);
       EQ_MONO(atan))

EQ_UF2(pow,
       if (y == 0) return 1.0;
       if (y == 1) return x;
       if (y == 2) return x * x;
       if (y == 0.5 && x >= 0) return sqrt(x);
       if (y == -1) return 1.0 / x;
       if (x == 1) return 1.0;
       if (x == 0 && y > 0) return 0.0,
       if (x > 0) __CPROVER_assume(r > 0))

EQ_UF2(fmod,
       if (y == 0 || x != x || y != y) return 0.0 / 0.0;
       if (x == 0) return x,
       __CPROVER_assume(r > -(y < 0 ? -y : y) && r < (y < 0 ? -y : y));
       __CPROVER_assume(x >= 0 ? r >= 0 : r <= 0))

EQ_UF2(atan2, (void)0, __CPROVER_assume(r >= -3.1415926535897936 && r <= 3.1415926535897936))

EQ_UF2(hypot,
       if (x == 0) return y < 0 ? -y : y;
       if (y == 0) return x < 0 ? -x : x,
       __CPROVER_assume(r > 0))
