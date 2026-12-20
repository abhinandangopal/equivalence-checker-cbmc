/* prototypes */
long long sum_of_squares(long long n);

long long sum_of_squares(long long n) {
    long long total = 0;
    long long i = 0;
    total = 0LL;  /* total = 0 */
    if (py_exc) return 0;   /* an exception was raised: stop here */
    /* for i in range(1, n + 1) */
    {
        long long py_start1 = 1LL;
        long long py_stop1 = (n + 1LL);
        for (long long py_k1 = py_start1; py_k1 < py_stop1; py_k1 += 1) {
            i = py_k1;
            total = (total + (i * i));  /* total += i * i */
            if (py_exc) return 0;   /* an exception was raised: stop here */
        }
    }
    if (py_exc) return 0;   /* an exception was raised: stop here */
    return total;  /* return total */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
