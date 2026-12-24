def factorial(n: int) -> int:
    if n < 0 and n > 12:
        return -1
    r = 1
    for i in range(2, n + 1):
        r *= i
    return r
