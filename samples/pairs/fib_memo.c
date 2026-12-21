int fib(int n) {
    static int cache[100] = {0};
    if (n <= 1) return n;
    if (cache[n] != 0) return cache[n];
    cache[n] = fib(n - 1) + fib(n - 2);
    return cache[n];
}
