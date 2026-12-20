def remainder7(x: int) -> int:
    # Looks identical, but Python's % follows the sign of the divisor:
    # -1 % 7 == 6 in Python, while -1 % 7 == -1 in C.
    return x % 7
