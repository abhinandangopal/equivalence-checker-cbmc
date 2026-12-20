/* prototypes */
long long floor_div(long long a, long long b);

long long floor_div(long long a, long long b) {
    return py_floordiv(a, b);  /* return a // b */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
