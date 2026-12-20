/* prototypes */
void reverse_list(long long *nums, long long nums__len, long long *__out, long long *__out__len);

void reverse_list(long long *nums, long long nums__len, long long *__out, long long *__out__len) {
    long long __retv[PY_MAXLIST];
    long long __retv__len = 0;
    long long py_rv1[PY_MAXLIST];
    for (long long py_k1 = 0; py_k1 < nums__len; py_k1++) py_rv1[py_k1] = nums[nums__len - 1 - py_k1];
    for (long long py_k1 = 0; py_k1 < nums__len; py_k1++) __retv[py_k1] = py_rv1[py_k1];
    __retv__len = nums__len;
    for (long long py_k2 = 0; py_k2 < __retv__len; py_k2++) __out[py_k2] = __retv[py_k2];
    *__out__len = __retv__len;
    return;  /* return nums[::-1] */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
