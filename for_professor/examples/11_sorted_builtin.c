/* prototypes */
long long second_smallest(long long *nums, long long nums__len);

long long second_smallest(long long *nums, long long nums__len) {
    long long s[PY_MAXLIST];
    long long s__len = 0;
    /* s = sorted(nums) */
    __CPROVER_assert(nums__len <= PY_MAXLIST, "python list grew past PY_MAXLIST");
    for (long long py_k1 = 0; py_k1 < nums__len; py_k1++) s[py_k1] = nums[py_k1];
    s__len = nums__len;
    py_sort(s, s__len, 0);  /* s = sorted(nums) */
    if (py_exc) return 0;   /* an exception was raised: stop here */
    return s[py_idx(1LL, s__len)];  /* return s[1] */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
