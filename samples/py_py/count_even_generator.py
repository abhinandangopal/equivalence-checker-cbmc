def count_even(xs: list[int]) -> int:
    # A generator expression: translated to a C loop that counts.
    return sum(1 for x in xs if x % 2 == 0)
