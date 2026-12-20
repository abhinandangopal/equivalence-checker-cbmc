/* prototypes */
long long count_distinct(long long *nums, long long nums__len);

long long count_distinct(long long *nums, long long nums__len) {
    long long seen[PY_MAXLIST];
    long long seen__len = 0;
    long long x = 0;
    /* seen = set() */
    seen__len = 0;
    py_dedup(seen, &seen__len);   /* a set keeps one copy of each value */  /* seen = set() */
    if (py_exc) return 0;   /* an exception was raised: stop here */
    /* for x in nums */
    for (long long py_k2 = 0; py_k2 < nums__len; py_k2++) {
        x = nums[py_k2];
        { long long py_x3 = x;
          if (!py_contains(seen, seen__len, py_x3)) {
          __CPROVER_assert(seen__len < PY_MAXLIST, "python list grew past PY_MAXLIST");
            seen[seen__len++] = py_x3; } }  /* seen.add(x) */
        if (py_exc) return 0;   /* an exception was raised: stop here */
    }
    if (py_exc) return 0;   /* an exception was raised: stop here */
    return seen__len;  /* return len(seen) */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
