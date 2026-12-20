/* prototypes */
long long most_common(long long *nums, long long nums__len);

long long most_common(long long *nums, long long nums__len) {
    long long counts__k[PY_MAXLIST];
    long long counts__v[PY_MAXLIST];
    long long counts__len = 0;
    long long x = 0;
    long long best = 0;
    long long k = 0;
    /* counts = {} */
    counts__len = 0;  /* counts = {} */
    if (py_exc) return 0;   /* an exception was raised: stop here */
    /* for x in nums */
    for (long long py_k1 = 0; py_k1 < nums__len; py_k1++) {
        x = nums[py_k1];
        { long long py_key2 = x; long long py_val2 = (py_dgetd(counts__k, counts__v, counts__len, x, 0LL) + 1LL);
          long long py_i2 = py_find(counts__k, counts__len, py_key2);
          if (py_i2 < 0) {
            __CPROVER_assert(counts__len < PY_MAXLIST, "python list grew past PY_MAXLIST");
            py_i2 = counts__len; counts__len = counts__len + 1; counts__k[py_i2] = py_key2;
          }
          counts__v[py_i2] = py_val2; }  /* counts[x] = counts.get(x, 0) + 1 */
        if (py_exc) return 0;   /* an exception was raised: stop here */
    }
    if (py_exc) return 0;   /* an exception was raised: stop here */
    best = nums[py_idx(0LL, nums__len)];  /* best = nums[0] */
    if (py_exc) return 0;   /* an exception was raised: stop here */
    /* for k in counts */
    for (long long py_k3 = 0; py_k3 < counts__len; py_k3++) {
        k = counts__k[py_k3];
        _Bool py_c4 = (py_dget(counts__k, counts__v, counts__len, k) > py_dget(counts__k, counts__v, counts__len, best));
        if (py_exc) return 0;   /* an exception was raised: stop here */
        if (py_c4) {  /* if counts[k] > counts[best] */
            best = k;  /* best = k */
            if (py_exc) return 0;   /* an exception was raised: stop here */
        }
    }
    if (py_exc) return 0;   /* an exception was raised: stop here */
    return best;  /* return best */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
