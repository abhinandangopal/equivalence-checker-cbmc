/* prototypes */
long long grade(long long score);

long long grade(long long score) {
    _Bool py_c1 = (score >= 90LL);
    if (py_exc) return 0;   /* an exception was raised: stop here */
    if (py_c1) {  /* if score >= 90 */
        return 4LL;  /* return 4 */
    } else {
        _Bool py_c2 = (score >= 75LL);
        if (py_exc) return 0;   /* an exception was raised: stop here */
        if (py_c2) {  /* if score >= 75 */
            return 3LL;  /* return 3 */
        } else {
            _Bool py_c3 = (score >= 50LL);
            if (py_exc) return 0;   /* an exception was raised: stop here */
            if (py_c3) {  /* if score >= 50 */
                return 2LL;  /* return 2 */
            } else {
                return 0LL;  /* return 0 */
            }
        }
    }
    PY_RAISE(9);   /* the function can end without a return: Python returns None */
    return 0;
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
