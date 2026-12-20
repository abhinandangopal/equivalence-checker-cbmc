/* prototypes */
long long sum_two_squares(long long a, long long b);
long long square(long long x);

long long sum_two_squares(long long a, long long b) {
    return (square(a) + square(b));  /* return square(a) + square(b) */
}

long long square(long long x) {
    return (x * x);  /* return x * x */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
