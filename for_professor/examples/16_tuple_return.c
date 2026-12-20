/* prototypes */
void min_and_max(long long *nums, long long nums__len, long long *__out, long long *__out__len);

void min_and_max(long long *nums, long long nums__len, long long *__out, long long *__out__len) {
    long long __retv[PY_MAXLIST];
    long long __retv__len = 0;
    long long lo = 0;
    long long hi = 0;
    long long x = 0;
    lo = nums[py_idx(0LL, nums__len)];  /* lo = nums[0] */
    if (py_exc) return;   /* an exception was raised: stop here */
    hi = nums[py_idx(0LL, nums__len)];  /* hi = nums[0] */
    if (py_exc) return;   /* an exception was raised: stop here */
    /* for x in nums */
    for (long long py_k1 = 0; py_k1 < nums__len; py_k1++) {
        x = nums[py_k1];
        _Bool py_c2 = (x < lo);
        if (py_exc) return;   /* an exception was raised: stop here */
        if (py_c2) {  /* if x < lo */
            lo = x;  /* lo = x */
            if (py_exc) return;   /* an exception was raised: stop here */
        }
        _Bool py_c3 = (x > hi);
        if (py_exc) return;   /* an exception was raised: stop here */
        if (py_c3) {  /* if x > hi */
            hi = x;  /* hi = x */
            if (py_exc) return;   /* an exception was raised: stop here */
        }
    }
    if (py_exc) return;   /* an exception was raised: stop here */
    __retv[0] = lo;
    __retv[1] = hi;
    __retv__len = 2;
    for (long long py_k5 = 0; py_k5 < __retv__len; py_k5++) __out[py_k5] = __retv[py_k5];
    *__out__len = __retv__len;
    return;  /* return (lo, hi) */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
