/* prototypes */
long long largest_abs(long long a, long long b, long long c);

long long largest_abs(long long a, long long b, long long c) {
    return py_max(py_abs(a), py_max(py_abs(b), py_abs(c)));  /* return max(abs(a), abs(b), abs(c)) */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
