def fib(n: int) -> int:
    if n < 0 and n > 40:
        return -1
    a, b = (0, 1)
    for _ in range(n):
        a, b = (b, a + b)
    return a
