/* prototypes */
long long gcd(long long a, long long b);

long long gcd(long long a, long long b) {
    a = py_abs(a);  /* a = abs(a) */
    if (py_exc) return 0;   /* an exception was raised: stop here */
    b = py_abs(b);  /* b = abs(b) */
    if (py_exc) return 0;   /* an exception was raised: stop here */
    while (1) {  /* while b != 0 */
        _Bool py_c1 = (b != 0LL);
        if (py_exc) return 0;   /* an exception was raised: stop here */
        if (!py_c1) break;
        {  /* a, b = (b, a % b) */
            long long py_t2 = b;
            long long py_t3 = py_mod(a, b);
            a = py_t2;
            b = py_t3;
        }
        if (py_exc) return 0;   /* an exception was raised: stop here */
    }
    return a;  /* return a */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
