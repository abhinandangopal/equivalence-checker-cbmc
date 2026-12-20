def digit_sum(x: int) -> int:
    """Sum of the decimal digits of x (sign ignored)."""
    total = 0
    x = abs(x)
    while x > 0:
        total += x % 10
        x = x // 10
    return total
