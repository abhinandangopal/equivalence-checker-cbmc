/* prototypes */
long long safe_ratio(long long a, long long b);

long long safe_ratio(long long a, long long b) {
    /* try: */
    { long long py_r2 = py_floordiv(a, b);
      if (py_exc) goto py_except1;
      return py_r2; }  /* return a // b */
    goto py_endtry1;
    py_except1: ;
    {
        int py_caught1 = py_exc;
        if ((py_caught1 == 1)) {  /* except ZeroDivisionError */
            py_exc = 0;
            return 0LL;  /* return 0 */
        }
    }
    if (py_exc) return 0;   /* an exception was raised: stop here */
    py_endtry1: ;
    PY_RAISE(9);   /* the function can end without a return: Python returns None */
    return 0;
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
