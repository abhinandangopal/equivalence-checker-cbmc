/* prototypes */
double average(long long a, long long b, long long c);

double average(long long a, long long b, long long c) {
    return py_truediv((double)(((a + b) + c)), (double)(3LL));  /* return (a + b + c) / 3 */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
