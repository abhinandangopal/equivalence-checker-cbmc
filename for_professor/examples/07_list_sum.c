/* prototypes */
long long sum_positive(long long *nums, long long nums__len);

long long sum_positive(long long *nums, long long nums__len) {
    long long s = 0;
    long long x = 0;
    s = 0LL;  /* s = 0 */
    if (py_exc) return 0;   /* an exception was raised: stop here */
    /* for x in nums */
    for (long long py_k1 = 0; py_k1 < nums__len; py_k1++) {
        x = nums[py_k1];
        _Bool py_c2 = (x > 0LL);
        if (py_exc) return 0;   /* an exception was raised: stop here */
        if (py_c2) {  /* if x > 0 */
            s = (s + x);  /* s += x */
            if (py_exc) return 0;   /* an exception was raised: stop here */
        }
    }
    if (py_exc) return 0;   /* an exception was raised: stop here */
    return s;  /* return s */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
