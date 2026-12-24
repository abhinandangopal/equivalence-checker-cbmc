def digit_sum(n: int) -> int:
    n = abs(n)
    s = 0
    while n > 1:
        s += n % 10
        n //= 10
    return s
