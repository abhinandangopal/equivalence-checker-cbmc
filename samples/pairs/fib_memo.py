def fib(n: int, cache: dict[int, int] = {}) -> int:
    if n <= 1:
        return n
    if n in cache:
        return cache[n]
    cache[n] = fib(n - 1, cache) + fib(n - 2, cache)
    return cache[n]
