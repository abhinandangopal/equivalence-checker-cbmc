/* prototypes */
long long count_vowels(long long *s, long long s__len);

long long count_vowels(long long *s, long long s__len) {
    long long count = 0;
    long long ch = 0;
    count = 0LL;  /* count = 0 */
    if (py_exc) return 0;   /* an exception was raised: stop here */
    /* for ch in s */
    for (long long py_k1 = 0; py_k1 < s__len; py_k1++) {
        ch = s[py_k1];
        _Bool py_c2 = ((ch == 97LL) || (ch == 101LL) || (ch == 105LL) || (ch == 111LL) || (ch == 117LL));
        if (py_exc) return 0;   /* an exception was raised: stop here */
        if (py_c2) {  /* if ch in 'aeiou' */
            count = (count + 1LL);  /* count += 1 */
            if (py_exc) return 0;   /* an exception was raised: stop here */
        }
    }
    if (py_exc) return 0;   /* an exception was raised: stop here */
    return count;  /* return count */
}

/* the exception (if any) the last call raised; read by the harness */
int py_exc_get(void) { return py_exc; }
