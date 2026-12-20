/* prototypes */
void doubled_evens(long long *nums, long long nums__len, long long *__out, long long *__out__len);

void doubled_evens(long long *nums, long long nums__len, long long *__out, long long *__out__len) {
    long long __retv[PY_MAXLIST];
    long long __retv__len = 0;
    long long py_cmp1[PY_MAXLIST];
    long long py_cmp1__len = 0;
    for (long long py_k2 = 0; py_k2 < nums__len; py_k2++) {
        long long x = nums[py_k2];
        if ((py_mod(x, 2LL) == 0LL)) {
            __CPROVER_assert(py_cmp1__len + 1 <= PY_MAXLIST, "python list grew past PY_MAXLIST");
            py_cmp1[py_cmp1__len++] = (2LL * x);
        }
    }
    for (long long py_k3 = 0; py_k3 < py_cmp1__len; py_k3++) __retv[py_k3] = py_cmp1[py_k3];
    __retv__len = py_cmp1__len;
    for (long long py_k4 = 0; py_k4 < __retv__len; py_k4++) __out[py_k4] = __retv[py_k4];
    *__out__len = __retv__len;
    return;  /* return [2 * x for x in nums if x % 2 == 0] */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
