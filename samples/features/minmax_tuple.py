def spread(xs: list[int]) -> int:
    lo, hi = min_max(xs)
    return hi - lo

def min_max(xs: list[int]) -> tuple[int, int]:
    return min(xs), max(xs)
