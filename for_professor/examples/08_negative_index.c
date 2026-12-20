/* prototypes */
long long last_minus_first(long long *nums, long long nums__len);

long long last_minus_first(long long *nums, long long nums__len) {
    return (nums[py_idx((-1LL), nums__len)] - nums[py_idx(0LL, nums__len)]);  /* return nums[-1] - nums[0] */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
