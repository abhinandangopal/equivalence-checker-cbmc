/* prototypes */
long long factorial(long long n);

long long factorial(long long n) {
    _Bool py_c1 = (n <= 1LL);
    if (py_exc) return 0;   /* an exception was raised: stop here */
    if (py_c1) {  /* if n <= 1 */
        return 1LL;  /* return 1 */
    }
    return (n * factorial((n - 1LL)));  /* return n * factorial(n - 1) */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
