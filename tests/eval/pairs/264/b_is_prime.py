def is_prime(n: int) -> int:
    if n < 2:
        return 0
    d = 2
    while d * d <= n:
        if n % d != 0:
            return 0
        d += 1
    return 1
