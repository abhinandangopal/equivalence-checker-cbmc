int fib(int n) {
    int a = 0, b = 1, i;
    if (n < 0 || n > 40)
        return -1;
    for (i = 0; i < n; i++) {
        int t = a + b;
        a = b;
        b = t;
    }
    return a;
}
