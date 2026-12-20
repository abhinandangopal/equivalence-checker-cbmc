/* Two ways to write the maximum of three numbers, in one file. */
int max3_nested(int a, int b, int c) {
    if (a > b) {
        if (a > c) return a;
        return c;
    }
    if (b > c) return b;
    return c;
}

int max3_buggy(int a, int b, int c) {
    int m = a;
    if (b > a) m = b;
    if (c > b) m = c;     /* should compare with m, not b */
    return m;
}

int max3_ternary(int a, int b, int c) {
    int m = a > b ? a : b;
    return m > c ? m : c;
}
